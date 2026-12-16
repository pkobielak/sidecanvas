"""Names tool-call rows with Claude Code's own cheap model: one long-lived `claude -p` process (see viewers/terminal.py)."""
import json, os

MODEL = os.environ.get("CANVAS_MODEL", "haiku")


def command(prompt):
    # without the user's plugins and hooks: this process must not show up as a session of its own
    return ["claude", "-p", "--safe-mode", "--model", MODEL, "--tools", "", "--strict-mcp-config", "--no-session-persistence",
            "--disable-slash-commands", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--system-prompt", prompt]


def ask(p, text, state):
    p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
    p.stdin.flush()
    for line in p.stdout:
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get("type") == "result":
            return o.get("result") or ""
    return ""
