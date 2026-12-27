"""Names tool-call rows with a small model of opencode's own, through a hidden archived session's "generate text" (see core/rows.py).

A generation remembers nothing, so this process sends the last exchanges along: a system keeps its name and colour.
opencode's free models are for sessions only: the stateless endpoint refuses them, a session accepts them. Each request
uses its own archived helper session, removed once answered: a free model cannot serve a second long request in one
session. A model that still refuses falls back to plain(), which names the rows by rule.

  namer.py selftest
"""
import atexit, json, os, re, signal, subprocess, sys, time

MODEL = os.environ.get("CANVAS_OPENCODE_MODEL", "")  # as provider/model; adapters/opencode/tui.ts picks one
CWD = os.environ.get("CANVAS_OPENCODE_CWD", "")  # the session's folder; the helper session lives in its project
KEPT = 6
NO_TOOLS = "\n\nDo not call tools. Answer with the JSON lines only."

# the first word of a shell command that says which system it reaches
SHELL = (
    (r"(\w+ )?\S*(pytest|jest|vitest|playwright)|\S+ (run |-m )*(test|unittest|pytest)\b|\S+ (\S*/)?tests?[/_.]\S*", "🧪 Tests", "green"),
    (r"gh", "🐙 GitHub", "purple"), (r"git", "🐙 Git", "purple"),
    (r"npm|npx|pnpm|yarn|bun|pip3?|uv|cargo|brew|make|go|tsc", "📦 Build", "green"),
    (r"curl|wget|ssh|scp", "🌐 Web", "cyan"), (r"psql|sqlite3|mysql|redis-cli", "💾 Database", "yellow"),
    (r"docker|kubectl|aws|gcloud|az|terraform|vercel|wrangler|fly", "📡 Cloud", "orange"),
)


def command(prompt):
    return [sys.executable, os.path.abspath(__file__), prompt]


def ask(p, text, state):
    p.stdin.write(json.dumps(text) + "\n")
    p.stdin.flush()
    return json.loads(p.stdout.readline())


def api(method, path, data=None, tries=1):
    cmd = [os.environ.get("CANVAS_OPENCODE", "opencode"), "api", method, path]
    if data is not None:
        cmd += ["--data", json.dumps(data)]
    for _ in range(tries):
        # shortcut: asks opencode's background service, also from a TUI started with --standalone or --server
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, cwd=CWD or None)
        except (OSError, subprocess.SubprocessError):
            return {}
        if "ModelNotFoundError" not in r.stdout:
            break
        time.sleep(1)  # a server that has just started does not know its models yet
    try:
        out = json.loads(r.stdout)
        return out if isinstance(out, dict) else {}
    except ValueError:
        return {}


SESSION = None  # the helper session in flight, removed after each request and when this process ends


def helper():
    global SESSION
    provider, _, model = MODEL.partition("/")
    body = {"title": "sidecanvas namer"}
    if model:
        body["model"] = {"providerID": provider, "id": model}
    if CWD:
        body["location"] = {"directory": CWD}
    made = api("POST", "/api/session", body, tries=5)
    data = made.get("data")
    sid = data.get("id") if isinstance(data, dict) else None
    if not isinstance(sid, str) or not sid:
        return None
    api("PATCH", f"/api/session/{sid}", {"archived": True})
    SESSION = sid
    return sid


def remove():
    global SESSION
    sid, SESSION = SESSION, None
    if sid:
        api("DELETE", f"/api/session/{sid}")


def generate(prompt):
    for _ in range(2):  # a helper session the server forgot is made once more
        sid = helper()
        if not sid:
            return ""
        try:
            reply = api("POST", f"/api/session/{sid}/generate", {"prompt": prompt + NO_TOOLS}, tries=5)
            data = reply.get("data")
            text = data.get("text") if isinstance(data, dict) else ""
            if isinstance(text, str) and text:
                return text
            if reply.get("_tag") != "SessionNotFoundError":
                return ""
        finally:
            remove()
    return ""


def words(text, most, room=999):
    # the first words of a text, whole ones only
    text = " ".join(re.sub(r"[`*#]+", "", str(text)).split())
    out = " ".join(text.split(" ")[:most])
    if len(out) > room:
        out = out[:room].rsplit(" ", 1)[0] if " " in out[:room] else out[:room]
    return out if out == text else out[:max(1, room - 1)].rstrip(" ,.;:") + "…"


def row(tool, given):
    # what a call reaches and what it does there
    given = given if isinstance(given, dict) else {}
    of = lambda *keys: next((str(given[k]) for k in keys if given.get(k)), "")
    path = of("path", "filePath", "file")
    folder = "📄 " + (words(os.path.basename(os.path.dirname(path)), 3, 24) if os.path.dirname(path) else "Files")
    if tool in ("shell", "bash"):
        line = re.sub(r"^(cd \S+ *(&&|;) *|\w+=\S* +)+", "", " ".join(of("command").split()))
        parts = re.split(r" *(?:&&|\|\||;|\|) *", line.split("<<")[0])  # what follows << is text, not commands
        to, color = next(((to, color) for found, to, color in SHELL if any(re.match(rf"(?:{found})(?!\S)", part) for part in parts)), ("💻 Shell", "grey"))
        return to, color, of("description") or line
    verb = {"read": "reads", "edit": "edits", "write": "writes", "patch": "edits", "apply_patch": "edits"}.get(tool)
    if verb:
        return folder, "blue", f"{verb} {os.path.basename(path) or 'files'}"
    if tool in ("grep", "glob"):
        return "🔎 Search", "blue", f"looks for {of('pattern')}"
    if tool in ("webfetch", "websearch"):
        return "🌐 Web", "cyan", of("url", "query")
    if tool == "subagent":
        return "🤖 Subagent", "pink", of("description", "prompt")
    return "🔧 " + words(tool.replace("_", " "), 3, 24), "white", next((str(v) for v in given.values() if isinstance(v, str)), tool)


def outcome(ok, result):
    # how a call ended, in its own words: a short single line, or the line with the error
    cut = result.endswith("…")  # core/rows.py sends the start of a long result only
    try:
        result = str(json.loads(result) or "")
    except ValueError:
        result = result.strip('"…').replace("\\n", "\n")
    lines = [line.strip() for line in result.splitlines() if line.strip()]
    if ok:
        return lines[0] if len(lines) == 1 and len(lines[0]) <= 40 and not cut and not lines[0].startswith("(no output") else ""
    wrong = [line for line in lines if re.search(r"error|fail|not found|no such|denied|exception", line, re.I)]
    return wrong[-1] if wrong else "failed" if cut or not lines else lines[-1]


def plain(text):
    # the answers the prompt in core/rows.py asks for, by rule
    out = []
    for line in text.splitlines():
        e = json.loads(line)
        i, room = e["i"], e.get("max", 60)
        if "prompt" in e:
            out.append({"i": i, "title": words(e["prompt"], 6)})
        elif "stop" in e:
            first = next((part for part in re.split(r"(?<=[.!?])\s|\n", e["stop"]) if part.strip(" #-")), "")
            out.append({"i": i, "summary": words(first, 8)})
        elif "tool" in e:
            to, color, label = row(str(e["tool"]), e.get("input"))
            out.append({"i": i, "to": to, "color": color, "label": words(label, 99, room)})
        elif "too_long" in e:
            out.append({"i": i, "short": words(e["too_long"], 99, room)})
        else:
            out.append({"i": i, "note": words(outcome(e.get("ok"), str(e.get("result") or "")), 9, room)})
    return "\n".join(json.dumps(o, ensure_ascii=False) for o in out)


def serve(prompt, generate=generate):
    past = []
    atexit.register(remove)

    def stop(*_):
        remove()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    for line in sys.stdin:
        text = json.loads(line)
        said = generate("\n\n".join([prompt, *(f"EVENTS\n{a}\nANSWER\n{b}" for a, b in past), f"EVENTS\n{text}\nANSWER"]))
        if said:
            past = (past + [(text, said)])[-KEPT:]
        print(json.dumps(said or plain(text)), flush=True)


def selftest():
    import io
    global SESSION, api
    asked, stdin, stdout = [], sys.stdin, sys.stdout
    def session(lines, generate):
        sys.stdin, sys.stdout = io.StringIO("".join(json.dumps(line) + "\n" for line in lines)), io.StringIO()
        try:
            serve("RULES", generate)
            return [json.loads(line) for line in sys.stdout.getvalue().splitlines()]
        finally:
            sys.stdin, sys.stdout = stdin, stdout
    assert session(["one", "two"], lambda prompt: asked.append(prompt) or "named") == ["named", "named"]
    assert asked[0] == "RULES\n\nEVENTS\none\nANSWER" and "one\nANSWER\nnamed\n\nEVENTS\ntwo" in asked[1], asked
    asked.clear()
    answers = iter(["", '{"i":2,"summary":"Done"}'])
    got = session(['{"i":1,"prompt":"Fix the bug in calc.py and run it again"}', '{"i":2,"stop":"## Done\\nFixed."}'], lambda prompt: asked.append(prompt) or next(answers))
    assert [json.loads(g) for g in got] == [{"i": 1, "title": "Fix the bug in calc.py and…"}, {"i": 2, "summary": "Done"}] and len(asked) == 2, got  # a refusal is only for that batch
    of = row
    assert of("shell", {"command": "cd /x && CI=1 python3 test_calc.py; echo $?"}) == ("🧪 Tests", "green", "python3 test_calc.py; echo $?")
    assert of("shell", {"command": "npm test"})[0] == of("shell", {"command": "npx jest a"})[0] == of("shell", {"command": "python3 -m pytest"})[0] == "🧪 Tests"
    assert [of("shell", {"command": c})[0] for c in ("git status", "gh pr list", "github-x", "npm install", "ls tests", "go build", "ls -la && python3 test_a.py; echo", "cat <<E; git x")] == ["🐙 Git", "🐙 GitHub", "💻 Shell", "📦 Build", "💻 Shell", "📦 Build", "🧪 Tests", "💻 Shell"]
    assert of("read", {"path": "/a/proj/calc.py"}) == ("📄 proj", "blue", "reads calc.py") and of("edit", {"path": "calc.py"})[0] == "📄 Files"
    assert of("mcp_do", {"n": 1, "q": "hi"}) == ("🔧 mcp do", "white", "hi") and of("odd", None) == ("🔧 odd", "white", "odd")
    trace = json.dumps("Traceback:\n  File x\nAssertionError\nExit code: 1")
    assert outcome(False, trace) == "AssertionError" and outcome(False, trace[:12] + "…") == "failed" and outcome(False, '""') == "failed"
    assert outcome(True, '"exit=0"') == "exit=0" and outcome(True, '"a\\nb"') == "" and outcome(True, "null") == ""
    assert json.loads(plain('{"i":3,"too_long":"a long label that does not fit","max":14}'))["short"] == "a long label…"
    assert len(json.loads(plain(json.dumps({"i": 1, "tool": "shell", "input": {"command": "x" * 200}, "max": 20})))["label"]) <= 20
    real_api, real_session, calls, made = api, SESSION, [], [0]

    def fake(method, path, data=None, tries=1):
        calls.append((method, path, data))
        if method == "POST" and path == "/api/session":
            made[0] += 1
            return {"data": {"id": f"ses_n{made[0]}"}}
        if method == "POST" and path.endswith("/generate"):
            if "forgotten" in data["prompt"] and path.startswith("/api/session/ses_n3/"):
                return {"_tag": "SessionNotFoundError"}
            return {"data": {"text": "named"}}
        return {}

    try:
        SESSION, api = None, fake
        assert generate("batch") == "named" and SESSION is None
        assert calls[0][:2] == ("POST", "/api/session") and calls[0][2]["title"] == "sidecanvas namer", calls
        assert calls[1] == ("PATCH", "/api/session/ses_n1", {"archived": True}) and calls[2][2]["prompt"].endswith(NO_TOOLS), calls
        assert calls[3] == ("DELETE", "/api/session/ses_n1", None), calls  # each request gets its own helper session
        calls.clear()
        assert generate("batch") == "named" and [c[:2] for c in calls] == [
            ("POST", "/api/session"), ("PATCH", "/api/session/ses_n2"), ("POST", "/api/session/ses_n2/generate"),
            ("DELETE", "/api/session/ses_n2")], calls
        calls.clear()
        assert generate("forgotten") == "named" and [c[:2] for c in calls] == [
            ("POST", "/api/session"), ("PATCH", "/api/session/ses_n3"), ("POST", "/api/session/ses_n3/generate"),
            ("DELETE", "/api/session/ses_n3"), ("POST", "/api/session"), ("PATCH", "/api/session/ses_n4"),
            ("POST", "/api/session/ses_n4/generate"), ("DELETE", "/api/session/ses_n4")], calls
        calls.clear()
        SESSION = "ses_left"
        remove()
        assert SESSION is None and calls == [("DELETE", "/api/session/ses_left", None)], calls
    finally:
        SESSION, api = real_session, real_api
    print("ok")


if __name__ == "__main__":
    selftest() if sys.argv[1:] == ["selftest"] else serve(sys.argv[1])
