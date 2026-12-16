"""Names tool-call rows with Codex's own cheap model: one thread in a long-lived `codex app-server`, so it remembers
the rows it named (see viewers/terminal.py)."""
import json, os, tempfile

MODEL = os.environ.get("CANVAS_CODEX_MODEL", "gpt-6-luna")
EFFORT = "medium"  # replayed 78 batches at low, medium, high: none missed; low named most calls "Local shell"
PROMPT = ""


def command(prompt):
    global PROMPT
    PROMPT = prompt
    # without the user's plugins and hooks: this process must not show up as a session of its own
    return ["codex", "app-server", "--disable", "plugins", "--disable", "hooks", "--disable", "apps"]


def rpc(p, state, method, params):
    state["n"] = state.get("n", 0) + 1
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": state["n"], "method": method, "params": params}) + "\n")
    p.stdin.flush()
    for line in p.stdout:
        o = json.loads(line)
        if o.get("id") == state["n"] and "method" not in o:
            return o.get("result") or {}
    return {}


def ask(p, text, state):
    if not state.get("thread"):
        rpc(p, state, "initialize", {"clientInfo": {"name": "sidecanvas", "version": "0"}})
        made = rpc(p, state, "thread/start", {"model": MODEL, "baseInstructions": PROMPT, "ephemeral": True, "cwd": tempfile.gettempdir(), "sandbox": "read-only", "approvalPolicy": "never"})
        state["thread"] = made["thread"]["id"]
    rpc(p, state, "turn/start", {"threadId": state["thread"], "input": [{"type": "text", "text": text}], "effort": EFFORT})
    said = ""
    for line in p.stdout:
        o = json.loads(line)
        item = (o.get("params") or {}).get("item") or {}
        if o.get("method") == "item/completed" and item.get("type") == "agentMessage":
            said = item.get("text") or ""
        elif o.get("method") == "turn/completed":
            return said
    return ""
