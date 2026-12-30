#!/usr/bin/env python3
"""The Codex adapter: Codex with a herdr pane beside it.

  adapter.py <event>     a hook, with Codex's hook JSON on stdin (see hooks.json and adapters/hookshape.py)
  adapter.py mcp         the draw tool, served to Codex over stdio
  adapter.py selftest

Codex's hook JSON has Claude Code's shape. What is Codex's own:
- It runs hooks and tools from a background daemon, whose herdr variables are missing or name the pane the daemon
  happened to start in. So a session finds its pane by asking herdr which Codex pane in its folder shows the prompt
  just sent, and the pane can only open with the session's first prompt.
- It has no event for a failed command; its session file records how each command ended. Nor has it one for a turn
  that ends on an API error (its event for a failed model request also fires for each retry), or for an idle agent.
- It refuses slash commands it does not know, so the plain message "canvas on" or "canvas off" switches the canvas.
- It has no shell draw command: a shell command runs in the daemon and could not tell its session.
"""
import os, re, sys, tempfile

ME = os.path.abspath(__file__)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(ME))))
from adapters import hookshape
from core import store
from viewers import herdr


def exit_code(transcript, call):
    # the session file records how each command ended before the hook for its result runs
    try:
        with open(transcript, "rb") as f:
            f.seek(max(0, os.path.getsize(transcript) - 300000))
            for line in reversed(f.read().decode("utf-8", "ignore").splitlines()):
                if f'"id":"{call}"' in line and '"exit_code":' in line:
                    return int(re.search(r'"exit_code":(-?\d+)', line).group(1))
    except (OSError, ValueError, AttributeError):
        pass
    return 0


class Codex(hookshape.Harness):
    name = "codex"
    opens_at_prompt = True
    extra = {"long_calls": True, "tool_hint": ' (its name ends in __draw; if it is not among your tools, load it with a tool search for "sidecanvas draw")'}

    def pane(self, ev):
        # ev: a hook event, or the _meta of a draw call; both carry the session's id
        sid = re.sub(r"[^\w-]", "", str(ev.get("session_id") or ev.get("sessionId") or ""))
        if not sid:
            return None
        note = store.private("sidecanvas-sid-" + sid)
        try:
            pane = open(note).read().strip() or None
        except OSError:
            pane = None
        said = (str(ev.get("prompt") or "").strip().splitlines() or [""])[0][:40]
        if said:
            # herdr's Codex integration, if installed, knows the pane, also after the session was resumed in another one
            found = herdr.session_panes("codex", sid)
            if len(found) != 1 and not pane:
                found = [p for p in herdr.agent_panes("codex", ev.get("cwd")) if herdr.pane_shows(p, said)]
            if len(found) == 1:  # shortcut: without that integration the same prompt sent in two Codex panes of one folder binds neither
                pane = found[0]
                with open(note, "w") as f:
                    f.write(pane)
        return pane

    def briefable(self, ev):
        # a session has no pane yet when it starts: a Codex pane in its folder is enough to hand over the rules
        return bool(herdr.agent_panes("codex", ev.get("cwd")))

    def failed(self, ev):
        return exit_code(str(ev.get("transcript_path")), ev.get("tool_use_id")) != 0

    def session_of(self, meta):
        return hookshape.session_at(self, herdr.canvas_of(self.pane(meta)))


H = Codex()


def selftest():
    import json
    from core import rules
    script = json.load(open(os.path.join(hookshape.ROOT, "tests", "session.json")))
    mcp = lambda a: ["mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "draw", "arguments": a, "_meta": {"sessionId": "abc"}}}]
    native = {"rules": lambda i: ["rules", {"hook_event_name": "SessionStart", "session_id": "abc"}],
              "prompt": lambda i: ["prompt", {"hook_event_name": "UserPromptSubmit", "session_id": "abc", "prompt": i["text"]}],
              "draw": mcp,
              "tool": lambda i: ["tool-end" if i["phase"] == "end" else "tool-start", {"tool_name": i["name"], "tool_use_id": i["id"], "tool_input": i.get("input"), "tool_response": i.get("output"), "session_id": "abc"}],
              "turn-end": lambda i: ["stop", {"hook_event_name": "Stop", "session_id": "abc", "last_assistant_message": i["text"], "stop_hook_active": i.get("again", False)}]}
    real, herdr.agent_panes = herdr.agent_panes, lambda agent, cwd: ["w9:p1"]
    try:
        rules_, prompt, refused, drawn, redrawn, started, ended, back, done = hookshape.replay(H, [native[s["message"]](s["in"]) for s in script], script)
    finally:
        herdr.agent_panes = real
    out = lambda k: script[k]["out"]
    assert rules_ == {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": out(0)["text"]}}
    assert prompt == {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": out(1)["context"]}}
    assert refused["result"]["isError"] is True and drawn["result"]["isError"] is False and redrawn["result"]["content"][0]["text"] == out(4)["text"]
    assert started is None and ended == {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": out(6)["context"]}}
    assert back == {"decision": "block", "reason": out(7)["go_back"]} and done is None
    # what only this adapter does
    with tempfile.TemporaryDirectory() as d:
        old, tempfile.tempdir = tempfile.tempdir, d
        reals = herdr.agent_panes, herdr.pane_shows, herdr.session_panes
        keep = {k: os.environ.pop(k, None) for k in ("HERDR_ENV", "HERDR_PANE_ID")}
        os.environ.update(HERDR_ENV="1", HERDR_PANE_ID="wK:p3")  # a daemon started inside some other herdr pane must not bind its sessions there
        try:
            assert H.pane({"session_id": "abc"}) is None and H.pane({}) is None  # no prompt to find the pane by yet
            open(os.path.join(d, "sidecanvas-sid-abc"), "w").write("w9:p1")
            assert H.pane({"session_id": "abc", "transcript_path": "/u/.codex/sessions/r.jsonl"}) == "w9:p1" and H.pane({"sessionId": "abc"}) == "w9:p1"
            json.dump({"canvas": "/u/s.canvas"}, open(herdr.state_path("w9:p1"), "w"))
            assert H.session_of({"sessionId": "abc"}) == {"session": "s", "dir": "/u", "adapter": "codex"} and H.session_of({"sessionId": "nobody"}) is None
            herdr.session_panes = lambda agent, sid: {"abc": ["w3:p1"], "both": ["w3:p1", "w4:p1"]}.get(sid, [])
            herdr.agent_panes, herdr.pane_shows = (lambda agent, cwd: ["w2:p1", "w2:p2"]), (lambda pane, text: pane == "w2:p2" and text == "find me")
            assert H.pane({"session_id": "new", "prompt": "find me\nsecond line", "cwd": d}) == "w2:p2" and open(os.path.join(d, "sidecanvas-sid-new")).read() == "w2:p2"
            # herdr's own Codex integration knows where a session is, also after it was resumed in another pane
            open(os.path.join(d, "sidecanvas-sid-both"), "w").write("w9:p1")
            assert H.pane({"session_id": "abc", "prompt": "go on", "cwd": d}) == "w3:p1" == H.pane({"sessionId": "abc"})
            assert H.pane({"session_id": "both", "prompt": "go on", "cwd": d}) == "w9:p1"  # it cannot tell: as before
            herdr.pane_shows = lambda pane, text: True
            assert H.pane({"session_id": "twins", "prompt": "same prompt", "cwd": d}) is None  # two panes show it: bind neither
        finally:
            tempfile.tempdir, (herdr.agent_panes, herdr.pane_shows, herdr.session_panes) = old, reals
            for k, v in keep.items():
                os.environ.pop(k, None) if v is None else os.environ.update({k: v})
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:  # a session file: how each command ended
        f.write('{"payload":{"item":{"type":"CommandExecution","id":"exec-1","status":"failed","exit_code":1}}}\n{"payload":{"item":{"id":"exec-2","exit_code":0}}}\n'), f.flush()
        assert exit_code(f.name, "exec-1") == 1 and exit_code(f.name, "exec-2") == 0 and exit_code(f.name, "exec-3") == 0 and exit_code("/nope", "x") == 0
        said = []
        core = lambda name, msg: said.append(msg) or {}
        real_pane, H.pane = H.pane, lambda ev: "w9:p1"
        try:
            hookshape.run(H, "tool-end", {"transcript_path": f.name, "tool_use_id": "exec-1", "tool_name": "shell", "tool_response": "boom"}, core)
            hookshape.run(H, "tool-end", {"transcript_path": f.name, "tool_use_id": "exec-2", "tool_name": "shell", "tool_response": "fine"}, core)
        finally:
            H.pane = real_pane
        assert [m["ok"] for m in said] == [False, True]  # a command that exited with an error is a failed call
    events = set(json.load(open(os.path.join(os.path.dirname(ME), "hooks.json")))["hooks"])  # Codex ignores an event it does not know, without a word
    assert events == {"SessionStart", "UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse", "Stop", "Interrupt", "SessionEnd"}, events
    assert "shell command" not in rules.instruct(H.extra) and re.match(hookshape.SWITCH, "canvas off") and not re.match(hookshape.SWITCH, "canvas off please")
    print("ok")


if __name__ == "__main__":
    selftest() if sys.argv[1:] == ["selftest"] else hookshape.main(H, sys.argv)
