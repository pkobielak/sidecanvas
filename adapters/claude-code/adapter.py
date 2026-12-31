#!/usr/bin/env python3
"""The Claude Code adapter: Claude Code with a herdr pane beside it.

  adapter.py <event>     a hook, with Claude Code's hook JSON on stdin (see hooks.json and adapters/hookshape.py)
  adapter.py mcp         the draw tool, served to Claude Code over stdio
  adapter.py draw [--redraw N] --form <form> [--as-is] "<title>"    the same from a shell, drawing on stdin,
                         for a model whose draw tool did not load
  adapter.py selftest

Claude Code runs hooks, the draw server and shell commands inside the agent's own herdr pane, so herdr's variables
name the pane, and the pane names the session.
"""
import os, re, sys

ME = os.path.abspath(__file__)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(ME))))
from adapters import hookshape
from core import protocol, rules
from viewers import herdr

OFF = "NOT drawn: the canvas is off. Put this content in your text answer instead."


class ClaudeCode(hookshape.Harness):
    name = "claude-code"
    queues = True
    draw_command = r'adapter\.py"? draw'
    extra = {
        "long_calls": True,
        "tool_hint": ' (its name ends in __draw; if it is not among your tools, load it with a tool search for "sidecanvas draw")',
        "fallback": "Only if you have no such tool, this shell command does the same, with the drawing on stdin:\n"
                    f"python3 \"{ME}\" draw [--redraw <number>] --form <form> \"<title>\" <<'ART'\n<your drawing>\nART\n",
    }

    def pane(self, ev):
        pane = herdr.own_pane()
        if pane and os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk"):
            # a headless run (claude -p), maybe started by the agent of this pane: then the canvas stays that agent's
            state = herdr.read_state(pane)
            mine = hookshape.session(self, ev)["session"] if ev.get("transcript_path") else os.environ.get("CLAUDE_CODE_SESSION_ID")
            canvas = state.get("canvas")
            if canvas and os.path.basename(canvas) != f"{mine}.canvas" and (state.get("off") or herdr.up(canvas)):
                return None
        return pane

    def session_of(self, meta):
        return hookshape.session_at(self, herdr.canvas_of(self.pane(meta)))


H = ClaudeCode()


def shell_draw(args, art=None, core=protocol.handle):
    args, opt = list(args), {}
    for flag in ("--redraw", "--form"):  # wherever they stand: a flag after the title must not become the title
        if flag in args[:-1]:
            k = args.index(flag)
            opt[flag] = args.pop(k + 1)
            args.pop(k)
    msg = {"form": opt.get("--form", ""), "title": next((a for a in reversed(args) if a != "--as-is"), ""), "as_is": "--as-is" in args,
           "art": sys.stdin.read() if art is None else art}
    if opt.get("--redraw", "").isdigit():
        msg["redraw"] = int(opt["--redraw"])
    where = H.session_of({})
    return core("draw", {**msg, **where}).get("text", OFF) if where else OFF


def selftest():
    import json
    script = json.load(open(os.path.join(hookshape.ROOT, "tests", "session.json")))
    mcp = lambda a: ["mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "draw", "arguments": a}}]
    native = {"rules": lambda i: ["rules", {"hook_event_name": "SessionStart", "source": "startup"}],
              "prompt": lambda i: ["prompt", {"hook_event_name": "UserPromptSubmit", "prompt": i["text"]}],
              "draw": mcp,
              "tool": lambda i: ["tool-end" if i["phase"] == "end" else "tool-start", {"tool_name": i["name"], "tool_use_id": i["id"], "tool_input": i.get("input"), "tool_response": i.get("output")}],
              "turn-end": lambda i: ["stop", {"hook_event_name": "Stop", "last_assistant_message": i["text"], "stop_hook_active": i.get("again", False)}]}
    rules_, prompt, refused, drawn, redrawn, started, ended, back, done = hookshape.replay(H, [native[s["message"]](s["in"]) for s in script], script)
    out = lambda k: script[k]["out"]
    assert rules_ == {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": out(0)["text"]}}
    assert prompt == {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": out(1)["context"]}}
    assert refused["result"] == {"content": [{"type": "text", "text": out(2)["text"]}], "isError": True}
    assert drawn["result"]["isError"] is False and redrawn["result"]["content"][0]["text"] == out(4)["text"]
    assert started is None and ended == {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": out(6)["context"]}}
    assert back == {"decision": "block", "reason": out(7)["go_back"]} and done is None
    # what only this adapter does
    said = []
    core = lambda name, msg: said.append((name, msg)) or {"text": "drawn"}
    run = lambda event, ev: hookshape.run(H, event, {"transcript_path": "/d/s.jsonl", **ev}, core)
    assert run("tool-start", {"tool_name": "mcp__plugin_sidecanvas_canvas__draw"}) is None and said == []  # its own draw call leaves no row
    assert run("tool-start", {"tool_name": "mcp__plugin_sidecanvas_canvas__progress"}) is None and said == []  # nor does a command's picture
    run("tool-start", {"tool_name": "Bash", "tool_input": {"command": f'python3 "{ME}" draw --form bars "t"'}})
    assert said == []  # nor does the shell draw command
    run("tool-start", {"tool_name": "AskUserQuestion", "tool_use_id": "t1", "tool_input": {"q": 1}})
    assert said.pop() == ("tool", {"session": "s", "dir": "/d", "adapter": "claude-code", "id": "t1", "name": "AskUserQuestion", "phase": "start", "input": {"q": 1}, "long": True})
    run("ask", {"tool_name": "Bash", "tool_use_id": "t2"})
    assert said.pop() == ("tool", {"session": "s", "dir": "/d", "adapter": "claude-code", "id": "t2", "name": "Bash", "phase": "ask"})  # a call waits for approval
    assert run("prompt", {"prompt": "x", "agent_id": "a1"}) is None and said == []  # a subagent's events are not the session's
    heard = lambda said: bool(re.match(hookshape.SWITCH, said, re.I))
    assert heard("/sidecanvas:canvas off") and heard("/canvas") and not any(map(heard, ("/canvas-design make a poster", "/canvas/foo.py is broken", "/canvas:new x")))
    # claude -p started by the agent of a pane leaves that pane's canvas alone; started by hand it gets one, and so does a new session
    env, reals = dict(os.environ), (herdr.read_state, herdr.up)
    try:
        for entry, state, up, mine in (("sdk-cli", {"canvas": "/d/other.canvas"}, True, False), ("sdk-cli", {"canvas": "/d/other.canvas", "off": True}, False, False),
                                       ("sdk-cli", {"canvas": "/d/other.canvas"}, False, True), ("sdk-cli", {"canvas": "/d/s.canvas"}, True, True), ("sdk-cli", {}, False, True),
                                       ("cli", {"canvas": "/d/other.canvas"}, True, True)):
            os.environ.update(HERDR_ENV="1", HERDR_PANE_ID="w1:p1", CLAUDE_CODE_ENTRYPOINT=entry)
            herdr.read_state, herdr.up = lambda pane: state, lambda canvas: up
            os.environ["CLAUDE_CODE_SESSION_ID"] = "s"
            assert H.pane({"transcript_path": "/d/s.jsonl"}) == ("w1:p1" if mine else None), (entry, state, up)
            assert bool(H.session_of({})) == bool(mine and state), (entry, state, up)  # nor does its draw tool draw there
    finally:
        herdr.read_state, herdr.up = reals
        os.environ.clear(), os.environ.update(env)
    real, herdr.canvas_of = herdr.canvas_of, lambda pane: "/d/s.canvas"
    try:
        assert shell_draw(["Release plan", "--form", "bars", "--as-is"], "█", core) == "drawn" and said.pop()[1]["title"] == "Release plan"
        assert shell_draw(["--form", "bars", "Again", "--redraw", "1"], "█", core) == "drawn" and said.pop()[1] == {
            "form": "bars", "title": "Again", "as_is": False, "art": "█", "redraw": 1, "session": "s", "dir": "/d", "adapter": "claude-code"}
        herdr.canvas_of = lambda pane: None
        assert shell_draw(["--form", "bars", "t"], "█", core) == OFF
    finally:
        herdr.canvas_of = real
    assert ME in rules.instruct(H.extra) and "tool search" in rules.instruct(H.extra)
    assert "Long commands:" in rules.instruct(H.extra) and "Long commands:" not in rules.instruct()  # only where the viewer can show a command's picture
    print("ok")


if __name__ == "__main__":
    if sys.argv[1:2] == ["draw"] and len(sys.argv) > 2:
        print(shell_draw(sys.argv[2:]))
    elif sys.argv[1:] == ["selftest"]:
        selftest()
    else:
        hookshape.main(H, sys.argv)
