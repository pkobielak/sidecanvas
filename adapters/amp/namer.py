"""Names tool-call rows with a cheap model through Amp's own command, as Claude Code's namer does through `claude -p`:
one long-lived `amp --execute` process that takes and gives stream JSON (see viewers/rows.py). Measured in an orb: about
1.5s per answer once the process is warm (2 to 3s without the low effort), against 4 to 12s for a call through the
plugin API (amp.ai.generate); the model hardly matters, the time is Amp's own per turn. Amp shows the process as a
thread of its own. It runs on its own settings file, which switches every tool off: what it reads comes from the
session, and it must not be able to act on it."""
import json, os

MODEL = os.environ.get("CANVAS_AMP_MODEL", "anthropic/claude-haiku-5-5")
SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "namer-settings.json")
BRIEF = []  # amp takes no system prompt, so the prompt goes ahead of the first events


def command(prompt):
    BRIEF[:] = [prompt]
    # a thread of its own, not the one this process was started from
    return ["env", "-u", "AMP_THREAD_ID", "amp", "--execute", "--stream-json", "--stream-json-input", "--title", "sidecanvas: names the canvas rows",
            "--settings-file", SETTINGS, "--effort", "low", "--model", MODEL]


def ask(p, text, state):
    if not state.get("briefed"):
        state["briefed"], text = True, BRIEF[0] + "\n\nThe first events:\n" + text
    p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n")
    p.stdin.flush()
    for line in p.stdout:
        try:
            o = json.loads(line)
            message = o.get("message") or {}
        except (ValueError, AttributeError):
            continue
        if o.get("type") == "assistant" and message.get("stop_reason") != "tool_use":  # amp sends its "result" line only when it exits
            return "".join(b.get("text", "") for b in message.get("content") or [] if isinstance(b, dict) and b.get("type") == "text")
    return ""
