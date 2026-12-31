"""Hook events in Claude Code's JSON shape, translated into the canvas's messages and the answers back.

Shared by the adapters whose harness speaks that shape and whose screen is a herdr pane (claude-code, codex). No
adapter imports another; what two of them have in common lives here, and each passes what is its own as a Harness.

The events, as an adapter's hooks.json names them:
  session-start   open the pane (in the background: herdr takes its time)
  rules           brief the model
  prompt          the CANVAS line; also where "canvas on" and "canvas off" are heard
  tool-start, tool-end, tool-fail
  ask             a tool call waits for the human's approval
  stop            the turn ended with an answer; may send the model back
  stop-fail       the turn ended on an API error
  idle            the turn ended with no answer: the human interrupted it, the agent sits idle, or the session is gone
"""
import json, os, re, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core import protocol, store
from viewers import herdr

SWITCH = r"\s*(?:/(?:sidecanvas:)?canvas(?!\S)\s*(\w*)|canvas\s+(on|off)\s*$)"  # the slash command, or the plain message where a harness refuses unknown slash commands
LONG = ("ExitPlanMode", "AskUserQuestion")  # their input is content to draw


class Harness:
    """What an adapter says about itself. The defaults are a harness whose hooks run inside the agent's own pane."""
    name = ""             # its folder name
    extra = None          # its own lines in the rules, see core/rules.py
    draw_command = None   # how its shell draw command looks in a command line (a regex), if it has one
    queues = False        # its prompt hook runs when a prompt is sent, also while a turn still runs, and not again when it starts
    opens_at_prompt = False  # the pane can only be found once a prompt was sent

    def pane(self, ev):   # the herdr pane this session runs in, or None
        return herdr.own_pane()

    def briefable(self, ev):  # may the model be given the rules now
        return bool(self.pane(ev))

    def failed(self, ev):  # a finished tool call that in truth failed
        return False

    def own(self, ev):  # the canvas's own draw call: it shows up as a picture, not as a row
        tool, command = str(ev.get("tool_name")), str((ev.get("tool_input") or {}).get("command"))
        return tool.endswith(("canvas__draw", "canvas__progress")) or bool(self.draw_command and re.search(self.draw_command, command))


def session(h, ev):
    path = re.sub(r"\.jsonl$", "", str(ev["transcript_path"]))  # the session's files live beside its transcript
    return {"session": os.path.basename(path), "dir": os.path.dirname(path), "adapter": h.name}


def session_at(h, canvas):
    # the session a canvas file belongs to, for a draw call that only knows its pane
    return {"session": os.path.basename(canvas)[:-len(".canvas")], "dir": os.path.dirname(canvas), "adapter": h.name} if canvas else None


def run(h, event, ev, core=protocol.handle):
    # one hook event in, the hook's answer out (None: nothing to say)
    if os.environ.get("CANVAS_RENDERER") or ev.get("agent_id") or not ev.get("transcript_path"):
        return None  # the namer's own model process, a subagent, or nothing to tell the session by
    s = session(h, ev)
    canvas = store.canvas_of(s)
    context = lambda name, text: {"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}} if text else None
    call = lambda: {**s, "id": ev.get("tool_use_id"), "name": ev.get("tool_name")}
    if event == "rules":
        return context("SessionStart", core("rules", {"extra": h.extra}).get("text")) if h.briefable(ev) else None
    if event == "session-start":
        herdr.point(canvas)
        pane = h.pane(ev)
        pane and herdr.open_pane(pane, canvas, ev.get("cwd") or os.getcwd(), h.name)
    elif event == "prompt":
        herdr.point(canvas)
        pane = h.pane(ev)
        if pane and h.opens_at_prompt and herdr.canvas_of(pane) != canvas:
            herdr.open_pane(pane, canvas, ev.get("cwd") or os.getcwd(), h.name)
            for _ in range(60):  # the CANVAS line below must wait for the pane to be up
                scr = store.screen(canvas) or {}
                if herdr.read_state(pane).get("off") or (scr.get("up") and scr.get("cols")):
                    break
                time.sleep(0.1)
        said = core("prompt", {**s, "text": ev.get("prompt"), "queues": h.queues})
        asked = re.match(SWITCH, str(ev.get("prompt", "")), re.I)
        if asked:
            word = (asked.group(1) or asked.group(2) or "").lower()
            return context("UserPromptSubmit", herdr.switch(pane, word) if pane else "CANVAS is not available: this session does not run inside herdr, so there is no canvas pane to switch.")
        return context("UserPromptSubmit", said.get("context")) if pane else None
    elif event == "tool-start":
        h.own(ev) or core("tool", {**call(), "phase": "start", "input": ev.get("tool_input"), "long": ev.get("tool_name") in LONG})
    elif event == "ask":
        h.own(ev) or core("tool", {**call(), "phase": "ask"})
    elif event == "tool-end":
        failed = h.failed(ev)
        said = core("tool", {**call(), "phase": "end", "ok": not failed, "output": ev.get("tool_response"), "command": (ev.get("tool_input") or {}).get("command"), "own": h.own(ev)})
        return context("PostToolUse", said.get("context"))
    elif event == "tool-fail":
        core("tool", {**call(), "phase": "end", "ok": False, "output": ev.get("error"), "own": h.own(ev)})
    elif event == "stop":
        reason = core("turn-end", {**s, "text": str(ev.get("last_assistant_message") or ""), "again": bool(ev.get("stop_hook_active"))}).get("go_back")
        return {"decision": "block", "reason": reason} if reason else None
    elif event == "stop-fail":
        core("turn-end", {**s, "text": str(ev.get("last_assistant_message") or ev.get("error") or ""), "aborted": True})
    elif event == "idle":
        core("turn-end", {**s, "aborted": True})
    return None


def main(h, argv):
    event = argv[1] if len(argv) > 1 else ""
    try:
        if event == "mcp":
            return protocol.serve_mcp(h.session_of)
        try:
            ev = json.load(sys.stdin)
        except ValueError:
            ev = {}
        answer = run(h, event, ev if isinstance(ev, dict) else {})
        answer and print(json.dumps(answer))
    except Exception:  # a hook must never disturb the session; leave a trace instead
        store.log_error()


def replay(h, fixture, script, pane="w1:p1"):
    """The shared scripted session (tests/session.json) through this adapter: `fixture` is that session in the
    harness's own events, as a list of [event, hook JSON]. Checks that the adapter said exactly the scripted messages
    and returns its answers to the harness, for the adapter to check their shape."""
    said, answers, real = [], [], (herdr.point, herdr.open_pane, h.pane)
    canned = {}
    for step in script:
        canned.setdefault(step["message"], []).append(step["out"])

    def core(name, msg):
        said.append({"message": name, "in": {k: v for k, v in msg.items() if k not in ("session", "dir", "adapter") and v not in (None, False)}})
        return canned[name].pop(0) if canned.get(name) else {}

    herdr.point, herdr.open_pane, h.pane = (lambda *a: None), (lambda *a: None), (lambda ev: pane)
    try:
        for event, ev in fixture:
            if event == "mcp":  # a draw call, as the harness's MCP client sends it
                import contextlib, io
                stdin, sys.stdin, out = sys.stdin, io.StringIO(json.dumps(ev) + "\n"), io.StringIO()
                try:
                    with contextlib.redirect_stdout(out):
                        protocol.serve_mcp(lambda meta: {"session": "s", "dir": "d", "adapter": h.name}, core)
                finally:
                    sys.stdin = stdin
                answers.append(json.loads(out.getvalue()))
            else:
                answers.append(run(h, event, {"transcript_path": "/d/s.jsonl", "cwd": "/d", **ev}, core))
    finally:
        herdr.point, herdr.open_pane, h.pane = real
    wanted = [{"message": step["message"], "in": step["in"]} for step in script]
    mine = [m for m in said if m["message"] in {w["message"] for w in wanted}]
    for m, w in zip(mine, wanted):  # an adapter may add fields of its own (ids, its rules extra); the scripted ones must match
        assert m["message"] == w["message"] and all(m["in"].get(k) == v for k, v in w["in"].items()), (m, w)
    assert len(mine) == len(wanted), [m["message"] for m in mine]
    return answers
