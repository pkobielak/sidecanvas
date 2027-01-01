"""The contract between the canvas and a harness adapter: six messages.

An adapter is one harness together with its screen (Claude Code with a herdr pane, Amp with a page in its Portal tab).
It translates what its harness tells it into these messages and the answers back. Nothing else passes between an
adapter and the core.

Each message is one JSON object in and one JSON object out. A Python adapter calls handle(name, msg); any other adapter
runs `python3 canvas.py <name>` with the object on stdin and reads the answer from stdout. An empty answer means there
is nothing to do. Unknown fields are ignored. A message never raises: a failure is logged and answered with {}.

Every message except `rules` names its session:
  session   the adapter's own id for the session, stable for its life
  dir       the folder for this session's files
  adapter   the adapter's folder name (the terminal viewer finds its namer by it)

  rules      when the adapter is ready to brief the model (its call: at session start, after compaction, with a first prompt)
             in:  extra, optional: the adapter's own lines, see core/rules.py
             out: text (the drawing rules), tool (the draw tool: name, description, inputSchema), and progress (the tool for a command's progress, where extra.long_calls)
  screen     when the adapter's screen comes up, goes down or changes width
             in:  up, cols (the room a drawing has), pid (optional: the screen counts as up only while that process lives)
  prompt     the human sent a prompt
             in:  text, optional queues (this harness reports a prompt when it is sent, also while a turn still runs; the
                  prompt's own turn then starts when that one is over, unless the running turn takes it in)
             out: context: the CANVAS line for this prompt
  draw       the model called the draw tool
             in:  form, title, art, optional redraw (a drawing's number) and as_is
             out: ok, text (the drawing's number, or why it was not drawn)
  tool       optional: a tool call started or ended
             in:  id, phase ("start" or "end"), name, input; on end ok and output; optional command (a shell call's
                  command line), own (the canvas's own draw call: no row for it), long (its input is content to read in full).
                  Also phase "ask": the human is being asked to approve a started call (name; id if the harness gives one)
             out: optional context: a reminder to update a drawing that went stale
  turn-end   the turn ended
             in:  text (the model's last message), again (this turn was itself a go-back), aborted (it ended without an
                  answer: an API error with its message as text, or an interrupt with no text)
             out: optional go_back: the reason to send the model back with; never for an aborted turn

The screen is the adapter's: it opens, finds and closes it, and `screen` only reports. A session nobody ever reported a
screen for gets empty answers. A session whose canvas is switched off has a screen that is down, and `prompt` answers
with the "CANVAS off" line. The terminal viewer measures itself, so it writes the screen record directly
(core/store.py); an adapter with a herdr pane opens the pane and leaves the reporting to the viewer.

The adapter filters what the core should not see: subagent events, and events from its namer's own model process.

The canvas file (core/store.py) is public to viewers: append-only, one JSON object per line. A {"op": "picture"}
object has num, title, form, art (a list of rows) and t. A viewer shows the newest object for each num, ordered by t.

Beside the messages an adapter may bring: a namer (see core/rows.py), a way to tell which
session a draw call belongs to (serve_mcp below), and a shell draw command for a model whose draw tool did not load.
"""
import json, os, re, sys, time

from core import checks, rules, store


def rules_(msg):
    extra = msg.get("extra") if isinstance(msg.get("extra"), dict) else {}
    return {"text": rules.instruct(extra), "tool": rules.DRAW_TOOL, **({"progress": rules.PROGRESS_TOOL} if extra.get("long_calls") else {})}


def screen(msg):
    store.set_screen(store.canvas_of(msg), msg.get("up"), msg.get("cols"), msg.get("pid"))
    return {}


def running(canvas):
    # the events of the turn that runs now, from its prompt on; empty when none does
    turn = []
    for ev in store.load(canvas + "-events"):
        turn = [ev] if ev.get("kind") == "prompt" else [] if ev.get("kind") == "turn-end" and not ev.get("back") else turn and turn + [ev]
    return [] if len(turn) == 1 and turn[0].get("queued") else turn  # it did nothing yet: the human may have taken it back to edit it


def waiting(canvas):
    # takes the prompts that wait for the running turn to end
    texts = [o.get("text", "") for o in store.load(canvas + ".queued")]
    if texts:
        os.remove(canvas + ".queued")
    return "\n".join(texts)


def prompt(msg):
    canvas = store.canvas_of(msg)
    scr = store.screen(canvas)
    table = bool(scr and scr.get("up")) and checks.had_table(canvas)
    text = store.clip(str(msg.get("text") or ""), 2000)
    if msg.get("queues") and running(canvas):
        store.append(canvas + ".queued", {"text": text})
    else:
        waiting(canvas)
        store.append(canvas + "-events", {"t": time.time(), "kind": "prompt", "text": text})
    if scr is None:
        return {}
    return {"context": rules.canvas_line(scr.get("cols")) + (rules.TABLE if table else "") if scr.get("up") else rules.OFF}


def draw(msg):
    canvas = store.canvas_of(msg)
    scr = store.screen(canvas)
    said = lambda text: {"ok": not text.startswith("NOT drawn"), "text": text}
    if not scr or not scr.get("up"):
        return said("NOT drawn: the canvas is off. Put this content in your text answer instead.")
    redo = msg.get("redraw") if isinstance(msg.get("redraw"), int) and not isinstance(msg.get("redraw"), bool) else None
    form, title = str(msg.get("form") or "").lower() or None, checks.clean(msg.get("title") or "", 80)
    # a tab or no-break space counts as one column but is not printed: make it the space it was meant to be
    art = [re.sub("[\t\xa0]", " ", line) for line in str(msg.get("art") or "").splitlines()]
    art = [re.sub("</?(?:on-)?#[0-9a-fA-F]{6}>", lambda tag: tag[0].lower(), line) for line in art]  # the one spelling the viewers know
    seen = [checks.filled(a, {}) for a in art]  # a command's picture is checked as it first shows: a list to pick from takes one character's room
    if len(art) > checks.ROWS:
        return said(f"NOT drawn: your drawing is {len(art)} rows tall but the canvas shows at most {checks.ROWS}. Make it shorter or split it into two drawings.")
    widest, room = max([checks.wid(re.sub(checks.TAG, "", a)) for a in seen] + [0]), scr.get("cols")
    if room and widest > room:  # a cut-off drawing is worse than a second try
        return said(f"NOT drawn: your drawing is {widest} columns wide but the canvas pane has {room} now. Redraw within {room} columns.")
    if redo is None and not re.fullmatch(r"[a-z][a-z-]{1,19}", form or ""):  # the choice of form has to be a conscious one
        return said("NOT drawn: say which form fits this content (the tool's form field). Choose by what the content is about:\n\n" + rules.FORMS)
    mine = seen != art  # a picture of a command's progress: a row for each part is its natural shape, and it must not cost a second try
    if form == "progress" and not mine:  # the how, said at the moment it is needed
        return said("NOT drawn: a progress picture needs parts that the command changes while it runs, so do not run the command yet. Mark each with a name the command sets, for example:\n"
                    "  <fill done/of>████████████</fill> <show now>starting</show>\n  <step 1>● install</step> ━▶ <step 2>● build</step> ━▶ <step 3>● test</step>\n"
                    "Send it again now with such marks (also tint, pick, trend), before the command. The answer then names the file your command appends its values to, like: done=3 of=17 now=build step=2")
    if not mine and checks.only_list(seen):  # as_is does not get past this one
        return said("NOT drawn: this is a list of text lines, not a picture. Ask what the content is about and draw that form (they are listed in the CANVAS rules): parts and their states as a flow, timeline or map with the state marked on each part; amounts as bars. Place things by how they relate.")
    loose = checks.loose_ends(seen)
    if msg.get("as_is") or mine:  # for a line that stands free on purpose, not for a box whose side misses its corner
        loose = [end for end in loose if "should meet" in end]
    if loose:
        return said("NOT drawn: some rows look miscounted, so lines do not meet.\n- " + "\n- ".join(loose[:4]) + "\nFix the spacing in those rows and draw again." + ("" if msg.get("as_is") else " If a free-standing line is intended, draw again with as_is set."))
    if mine:  # it belongs to that call, not to the answer
        live = store.live_of(canvas)
        os.makedirs(os.path.dirname(live), 0o700, exist_ok=True)
        store.append(canvas, {"op": "stage", "art": art, "t": time.time()})
        return said(f"kept for your command: it shows on that command while it runs, and has no drawing number. The command sets the values by appending lines to {live}, only on a change, like this: echo \"done=3 of=17 now=tests\" >> {live} || true (a write that fails must not stop the command). The file is the canvas's own, outside the project: writing it changes nothing you were asked to leave alone.")
    ops = store.load(canvas)
    # the terminal viewer numbers turns by counting prompts; count them here too, it may not have recorded this turn yet
    turn = max([o.get("n", 0) for o in ops if o.get("op") == "turn"] + [sum(e.get("kind") == "prompt" and "t" in e for e in store.load(canvas + "-events"))])
    nums = [o.get("num") for o in ops if o.get("op") == "picture"]
    if redo is not None and redo not in nums:
        return said(f"NOT drawn: there is no drawing {redo} to redraw. Leave out redraw to make a new one.")
    form = form or next((o.get("form") for o in reversed(ops) if o.get("op") == "picture" and o.get("num") == redo), None)
    num = redo or max([x for x in nums if isinstance(x, int)] + [sum(x is None for x in nums)]) + 1  # next free number
    t = time.time()
    store.append(canvas, {"op": "picture", "n": turn, "id": f"main-{t}", "num": num, "title": title, "form": form, "art": art, "t": t})
    return said(f"{'redrawn:' if redo else 'drawn as'} drawing {num} ({len(art)} lines, {widest} of {room or '?'} columns). Point at it as \"drawing {num}\" and do not repeat its content in the text.")


def tool(msg):
    canvas = store.canvas_of(msg)
    if msg.get("phase") == "ask":
        store.append(canvas + "-events", {"t": time.time(), "kind": "tool-ask", "id": msg.get("id"), "name": msg.get("name")})
        return {}
    end = msg.get("phase") == "end"
    if not msg.get("own"):  # the drawing itself shows up as a picture, not as a row
        rec = {"ok": bool(msg.get("ok")), "output": msg.get("output")} if end else {"name": msg.get("name"), "input": msg.get("input"), "long": bool(msg.get("long"))}
        store.append(canvas + "-events", {"t": time.time(), "kind": "tool-end" if end else "tool-start", "id": msg.get("id"), **store.clip(rec, 2000)})
    if not end:
        return {}
    if os.path.exists(canvas + ".queued"):
        turn = running(canvas)
        if {e.get("id") for e in turn if e.get("kind") == "tool-start"} <= {e.get("id") for e in turn if e.get("kind") == "tool-end"}:
            waiting(canvas)  # between two calls the running turn takes them in
    if msg.get("ok"):
        for url in checks.opened_prs(msg.get("command"), msg.get("name"), msg.get("output")):
            store.append(canvas, {"op": "pr", "url": url, "t": time.time()})
    scr = store.screen(canvas)
    note = checks.nudge(canvas) if msg.get("ok") and scr and scr.get("up") else None
    return {"context": note} if note else {}


def turn_end(msg):
    canvas = store.canvas_of(msg)
    text, aborted = msg.get("text"), bool(msg.get("aborted"))
    scr = store.screen(canvas)
    reason = None if aborted or msg.get("again") or not scr or not scr.get("up") else checks.go_back(canvas, str(text or ""))
    store.append(canvas + "-events", {"t": time.time(), "kind": "turn-end", "aborted": aborted, "back": bool(reason), **({} if text is None else {"text": store.clip(str(text), 12000)})})
    if reason:
        return {"go_back": reason}
    queued = waiting(canvas)
    if queued:
        store.append(canvas + "-events", {"t": time.time(), "kind": "prompt", "text": queued, "queued": True})
    return {}


def progress(msg):
    # a command's picture has a tool of its own, so that its name says what is asked; it is the draw tool with the form fixed
    return draw({**msg, "form": "progress", "title": "", "redraw": None})


MESSAGES = {"rules": rules_, "screen": screen, "prompt": prompt, "draw": draw, "progress": progress, "tool": tool, "turn-end": turn_end}


def handle(name, msg):
    try:
        return MESSAGES[name](msg if isinstance(msg, dict) else {})
    except Exception as e:
        store.log_error()
        return {"ok": False, "text": f"NOT drawn: {type(e).__name__}: {e}"} if name in ("draw", "progress") else {}  # the model must hear that nothing was drawn


def serve_mcp(session_of, core=handle):
    # the draw tool over stdio (MCP: one JSON-RPC message per line), for harnesses that take MCP servers.
    # session_of(meta) is the adapter's: the {"session", "dir", "adapter"} a call belongs to, or None when it cannot tell.
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or msg.get("id") is None:
            continue  # notifications get no answer
        method, params, error = msg.get("method"), msg.get("params"), None
        params = params if isinstance(params, dict) else {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}}, "serverInfo": {"name": "sidecanvas", "version": "0"}}
        elif method == "tools/list":
            result = {"tools": [rules.DRAW_TOOL, rules.PROGRESS_TOOL]}
        elif method == "tools/call" and params.get("name") in ("draw", "progress"):
            a = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            try:
                where = session_of(params.get("_meta") or {})
            except Exception:
                store.log_error()
                where = None
            said = core(params["name"], {**a, **where}) if where else {"text": "NOT drawn: the canvas is off. Put this content in your text answer instead."}
            result = {"content": [{"type": "text", "text": said.get("text", "")}], "isError": not said.get("ok")}
        elif method == "tools/call":
            result, error = None, {"code": -32602, "message": f"unknown tool {params.get('name')}"}
        elif method == "ping":
            result = {}
        else:
            result, error = None, {"code": -32601, "message": f"unknown method {method}"}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], **({"error": error} if error else {"result": result})}) + "\n")
        sys.stdout.flush()


def selftest():
    import contextlib, io, tempfile
    from core.checks import clean, has_shape, loose_ends, only_list, opened_prs, stale, unfinished, wid
    from core.rules import FORMS, INSTRUCT, PRESENT
    from core.store import append, clip, load
    assert clip({"a": "x" * 999})["a"].endswith("…") and wid("☁️ AWS") == 6 and wid("🐙x") == 3
    assert [wid(x) for x in ("⚙️", "🖥️", "1️⃣", "📄", "✻", "☁")] == [2, 2, 2, 2, 1, 1]  # as measured in a herdr pane
    assert "\x1b" not in clean("\x1b[2Jboom", 60) and clean("abcdef", 4) == "abc…"
    assert all(len(re.sub(checks.TAG, "", r)) <= 60 for r in FORMS.split("What you can draw with")[0].splitlines()[3:] if r.startswith("  "))
    assert loose_ends([r for r in FORMS.splitlines() if r.startswith("  ")]) == []  # the book's own examples pass the check
    assert has_shape("## A\ntext\n## B\nmore") and has_shape("- a\n- b\n- c\n- d") and not has_shape("Plain prose.\n\nMore prose - with a dash.")
    good = ["╭───┬───╮", "│ a │ b │", "╰───┴───╯", "  ┃", "  ▼"]
    assert loose_ends(good) == [] and loose_ends(["<blue>╭──╮</blue>", "│📄│", "╰──╯"]) == []
    bad = loose_ends(["╭───┬───╮", "│ a  │ b│", "╰───┴───╯"])
    assert len(bad) == 2 and "column 6" in bad[0] and "should meet is at column 5" in bad[0], bad
    assert only_list(["<working>… 1  Search</working>", "<grey>○ 2  Listing</grey>", "<grey>○ 3  Tests</grey>"])
    assert only_list(["Parts", "─────", "✔ search", "… listing", "○ tests"])  # a rule under a title does not make it a picture
    assert not only_list(["   TOOL    CALLS", "────────────────", "1  search  797", "2  listing 415"])  # a table
    assert not only_list(good) and not only_list(["╭────────╮", "│✔ search│", "╰───┳────╯", "    ▼", "╭────────╮", "│○ tests │", "╰────────╯"])
    assert loose_ends(["╭───╮", "╰───╯", "  ┃", "╭───╮", "╰───╯"]) == []  # a connection may run from box edge to box edge
    assert loose_ends(["the api", "  ┃ asks", "  ▼", "the store"]) == [] and len(loose_ends(["api ┳", "     ┃", "     ▼"])) == 1  # or start at plain text, but not beside its junction
    assert loose_ends(["my project", "  │", "  ├─ core", "  │", "  └─ tests"]) == [] and len(loose_ends(["title", "│ ab │", "╰────╯"])) == 2  # a tree hangs under its title; a box needs its top
    grid = [r[2:] for r in FORMS.split("grid:")[1].split("plot:")[0].splitlines()[1:4]]
    assert not only_list(grid) and only_list(["- one", "- two", "- three"])  # the book's own grid is a picture; a list is not
    assert not only_list(["<dim>before</dim>          <white>after</white>", "retry 3 times   retry <new>once</new>", "timeout 30 s    timeout <new>5 s</new>"])
    assert not has_shape("Put this in ci.yml.\n```yaml\nsteps:\n  - a\n  - b\n  - c\n  - d\n```\nDone.")  # code is not shape
    assert opened_prs("gh pr create --fill", "Bash", {"stdout": "https://github.com/a/b/pull/7\n"}) == ["https://github.com/a/b/pull/7"]
    assert opened_prs("cd x && gh pr create", "Bash", "https://github.com/a/b/pull/7") and not opened_prs("gh pr view 7", "Bash", "https://github.com/a/b/pull/7")
    assert not opened_prs("echo 'gh pr create'", "Bash", "https://github.com/a/b/pull/7")
    assert "sidecanvas draw tool{tool_hint}." in INSTRUCT and "{" not in rules.instruct().split("FORMS:")[0] and "draw --" not in PRESENT
    assert "use the tool x" in rules.instruct({"tool_hint": " (use the tool x)", "fallback": "a shell line\n"}) and "a shell line\nThe drawing is free-form" in rules.instruct({"fallback": "a shell line\n"})
    with tempfile.NamedTemporaryFile("w", suffix=".canvas") as f:
        pic = lambda num, t, art: f.write(json.dumps({"op": "picture", "num": num, "id": f"main-{t}", "title": "x", "art": [art], "t": t}) + "\n")
        pic(1, 1, "<working>a</working>"), pic(2, 2, "<working>b</working>"), pic(2, 3, "<green>✔ b</green>"), f.flush()
        assert unfinished(f.name)["num"] == 1  # 2 was redrawn as finished, 1 is still open
        pic(1, 4, "<green>✔ a</green>"), f.flush()
        assert unfinished(f.name) is None
        pic(3, 5, "<yellow>◐ hooks</yellow>"), f.flush()
        assert stale(f.name, "Row 3 of drawing 3 is green as well.", 9)["num"] == 3  # said in text, not on the canvas
        assert stale(f.name, "See drawing 3.", 4) is None and stale(f.name, "See drawing 1.", 9) is None  # sent this turn; nothing open
    cwd, stdin, temp = os.getcwd(), sys.stdin, tempfile.tempdir
    with tempfile.TemporaryDirectory() as d:
        try:
            tempfile.tempdir = d
            append(os.path.join(d, "new-folder", "x.canvas"), {"a": 1})  # a folder that does not exist yet
            assert load(os.path.join(d, "new-folder", "x.canvas")) == [{"a": 1}]
            s = {"session": "s", "dir": d, "adapter": "test"}
            cv = store.canvas_of(s)
            assert cv == os.path.join(d, "s.canvas") and store.canvas_of({**s, "session": "../x"}) == os.path.join(d, "..x.canvas")  # a session id cannot leave its folder
            long = "## Plan\n" + "- a step that is long enough to count as a list item here\n" * 12 + "## More\n" + "word " * 60
            # a session nobody opened a screen for: recorded, answered with nothing
            assert handle("prompt", {**s, "text": "hello"}) == {} and handle("turn-end", {**s, "text": long}) == {}
            assert handle("draw", {**s, "form": "bars", "title": "t", "art": "█"})["text"].startswith("NOT drawn: the canvas is off")
            assert [e["kind"] for e in load(cv + "-events")] == ["prompt", "turn-end"]
            assert handle("screen", {**s, "up": False}) == {} and handle("prompt", {**s, "text": "x"}) == {"context": rules.OFF}  # switched off
            handle("screen", {**s, "up": True, "cols": 100, "pid": os.getpid()})
            assert handle("prompt", {**s, "text": "x"})["context"].startswith("CANVAS on, 100 columns, 45 rows. Anything with shape")
            handle("turn-end", {**s, "text": "| a | b |\n|---|---|\n| 1 | 2 |", "again": True})
            assert handle("prompt", {**s, "text": "x"})["context"].endswith(rules.TABLE)  # the last answer had a table in its text
            os.remove(cv + "-events")
            handle("prompt", {**s, "text": "x"})  # the prompt is recorded, its turn not yet
            drawn = lambda art, **more: handle("draw", {**s, "form": "flow", "title": "t", "art": art, **more})["text"]
            assert handle("turn-end", {**s, "text": long})["go_back"].startswith("You answered without drawing") and handle("turn-end", {**s, "text": long, "again": True}) == {}
            assert handle("turn-end", {**s, "text": "boom", "aborted": True}) == {} and load(cv + "-events")[-1] == {**load(cv + "-events")[-1], "aborted": True, "text": "boom"}
            assert handle("turn-end", {**s, "aborted": True}) == {} and "text" not in load(cv + "-events")[-1]  # an interrupt: no answer at all
            assert drawn("\n".join(["█"] * 46)).startswith("NOT drawn: your drawing is 46 rows") and drawn("\n".join(["█"] * 45)).startswith("drawn as drawing 1")
            assert drawn("╭──────╮\n│☁️ AWS│\n╰──────╯").startswith("drawn") and drawn("┌────┐\n│ ok │\n└────┘").startswith("drawn")
            assert drawn("╭─────────╮\n│ Vec<u8> │\n╰─────────╯").startswith("drawn") and drawn("╭───╮\n│a\tb│\n╰───╯").startswith("drawn")
            assert load(cv)[-1]["art"][1] == "│a b│" and load(cv)[-1]["n"] == 1  # a tab is the space it stood for; the turn is counted from the prompts
            assert drawn("<#FF8800>█</#FF8800><on-#00FF00> </on-#00FF00>" * 50).startswith("drawn") and "<#ff8800>█</#ff8800><on-#00ff00> " in load(cv)[-1]["art"][0]  # a colour may come in capitals
            assert drawn("█" * 101).startswith("NOT drawn: your drawing is 101 columns wide") and drawn("- one\n- two\n- three").startswith("NOT drawn: this is a list")
            assert drawn("█", form="").startswith("NOT drawn: say which form") and drawn("│", as_is=True).startswith("drawn") and drawn("│").startswith("NOT drawn: some rows")
            assert drawn("╭──╮\n│ ab │\n╰──╯", as_is=True).startswith("NOT drawn: some rows")  # a broken box is never meant
            assert drawn("█", title="Again", redraw=1).startswith("redrawn: drawing 1") and drawn("█", redraw=99).startswith("NOT drawn: there is no drawing 99")
            assert load(cv)[-1]["title"] == "Again" and load(cv)[-1]["form"] == "flow" and handle("turn-end", {**s, "text": long}) == {}  # an answer with a drawing passes
            assert drawn("<fill done/of>████</fill> <show now>…</show>").startswith("kept for your command") and load(cv)[-1]["op"] == "stage"  # a call's picture is no drawing
            assert drawn("… building\n████", form="progress").startswith("NOT drawn: a progress picture needs parts") and drawn("<step 1>● build</step>", form="progress").startswith("kept")  # the how, said at the moment it is needed
            kept = lambda art: handle("progress", {**s, "art": art})["text"]  # the tool of its own for a command's picture
            assert kept("<fill a/b>██</fill> <show now>…</show>").startswith("kept for your command") and load(cv)[-1]["op"] == "stage" and kept("… building").startswith("NOT drawn: a progress picture needs parts")
            rows = "\n".join(f"<tint s{k}>● site {k}</tint> ┃ <fill m{k}/top>████</fill>" for k in range(4))
            assert drawn(rows).startswith("kept") and drawn("\n".join(f"● site {k} ████" for k in range(4))).startswith("NOT drawn: this is a list")  # rows with a dot each are fine for progress, not for an answer
            assert drawn("╭──╮\n│ <show a>ab</show> │\n╰──╯").startswith("NOT drawn: some rows")  # a broken box is still refused
            assert drawn("<pick load>" + "▁▂▃▄▅▆▇█" * 20 + "</pick>").startswith("kept")  # 160 characters to pick from take the room of one
            drawn("<working>… a</working> ━▶ b", title="Build")
            assert "still shows a part in progress" in handle("turn-end", {**s, "text": "ok"})["go_back"]
            calls = [handle("tool", {**s, "id": str(k), "phase": "end", "name": "Read", "ok": True, "output": "x"}) for k in range(5)]
            assert calls[:4] == [{}] * 4 and "has shown the same states for 5 tool calls" in calls[4]["context"]  # a reminder every fifth call
            handle("tool", {**s, "id": "a", "phase": "start", "name": "Bash", "input": {"command": "gh pr create"}})
            handle("tool", {**s, "id": "a", "phase": "end", "name": "Bash", "command": "gh pr create", "ok": True, "output": "https://github.com/a/b/pull/7"})
            handle("tool", {**s, "id": "d", "phase": "start", "name": "draw", "own": True})
            assert load(cv)[-1]["op"] == "pr" and [e.get("id") for e in load(cv + "-events")[-2:]] == ["a", "a"]  # the draw call itself leaves no row
            handle("screen", {**s, "up": True, "cols": 100, "pid": 2 ** 22 + 12345})  # a screen whose process is gone
            assert store.screen(cv)["up"] is False and drawn("█").startswith("NOT drawn: the canvas is off")
            assert handle("draw", None)["text"].startswith("NOT drawn: KeyError") and handle("prompt", None) == {}  # a broken message is answered, never raised
            assert os.path.exists(os.path.join(d, "sidecanvas.log"))  # and logged; here not in the log a real failure is looked for in
            handle("screen", {**s, "up": True, "cols": 100})
            # a prompt sent while a turn runs waits: the turn goes on, and the prompt's own turn starts when this one is over
            def turns(name, *steps):
                q = {"session": name, "dir": d, "adapter": "x"}
                for step, more in steps:
                    handle(step, {**q, "queues": True, **more})
                return [e.get("text") if e["kind"] == "prompt" else "." for e in load(os.path.join(d, name + ".canvas-events")) if e["kind"] in ("prompt", "turn-end")]
            one, two, three = [("prompt", {"text": x}) for x in ("one", "two", "three")]
            start, stop = lambda i: ("tool", {"id": i, "phase": "start", "name": "Bash"}), lambda i, **m: ("tool", {"id": i, "phase": "end", "name": "Bash", "ok": True, **m})
            done, cut = ("turn-end", {"text": "x"}), ("turn-end", {"aborted": True})
            assert turns("q1", one, start("a"), two) == ["one"]
            assert turns("q2", one, two, done) == ["one", ".", "two"]
            assert turns("q3", one, start("a"), two, cut) == ["one", ".", "two"]  # forced: the running turn is cut off
            assert turns("q4", one, start("a"), two, stop("a"), done, three) == ["one", ".", "three"]  # the running turn took it in between two calls
            assert turns("q5", one, start("a"), start("b"), two, stop("a"), cut) == ["one", ".", "two"]  # not while another call runs
            assert turns("q6", one, two, done, three) == ["one", ".", "two", "three"]  # taken back and sent again before it did anything
            assert turns("q7", one, cut, two) == ["one", ".", "two"] and turns("q8", one, ("prompt", {"text": "two", "queues": False})) == ["one", "two"]
            up, back = ("screen", {"up": True, "cols": 100}), ("turn-end", {"text": long})  # an answer with shape and no drawing is sent back
            assert turns("q9", up, one, back, two, ("turn-end", {"text": "x", "again": True})) == ["one", ".", ".", "two"]  # sent back: the turn goes on
            assert turns("q10", up, one, back, two, cut) == ["one", ".", ".", "two"] and turns("q11", up, one, back, cut, two) == ["one", ".", ".", "two"]
            half = os.path.join(d, "half.canvas")
            append(half, {"a": "ok 🎉 \ud83d"})  # half an emoji, from a text cut inside it: only that half is lost
            assert load(half) == [{"a": "ok 🎉 ?"}]
            with open(half, "ab") as f:
                f.write('{"b": "é'.encode()[:-1] + b"\n")  # a line cut inside a character: the lines around it still count
            append(half, {"c": 1})
            assert load(half) == [{"a": "ok 🎉 ?"}, {"c": 1}]
            uid, home = os.getuid, os.environ.get("HOME", "")
            try:  # a temp folder of somebody else, as on Linux: our files are not left where others can put theirs first
                assert store.private("x") == os.path.join(d, "x")
                os.getuid, os.environ["HOME"] = lambda: uid() + 1, d
                assert store.private("x") == os.path.join(d, ".cache", "sidecanvas", "x") and os.stat(os.path.join(d, ".cache", "sidecanvas")).st_mode & 0o77 == 0
            finally:
                os.getuid, os.environ["HOME"] = uid, home
            os.chdir(d)
            append("bare.canvas", {"a": 1})  # a path with no folder in it
            asked = [{"id": 1, "method": "tools/call", "params": ["draw"]}, {"id": 2, "method": "tools/call", "params": {"name": "paint"}},
                     {"id": 3, "method": "tools/call", "params": {"name": "draw", "arguments": {"form": "bars", "art": "█"}}}, {"id": 4, "method": "tools/list"}]
            sys.stdin, said = io.StringIO("".join(json.dumps(m) + "\n" for m in asked)), io.StringIO()
            with contextlib.redirect_stdout(said):
                serve_mcp(lambda meta: s)
            said = [json.loads(x) for x in said.getvalue().splitlines()]
            assert [x.get("error", {}).get("code") for x in said] == [-32602, -32602, None, None] and load(cv)[-1]["title"] == ""
            assert handle("rules", {"extra": {"long_calls": True}})["progress"]["name"] == "progress" and "progress" not in handle("rules", {})
            assert said[2]["result"]["isError"] is False and [t["name"] for t in said[3]["result"]["tools"]] == ["draw", "progress"]
            sys.stdin, said = io.StringIO(json.dumps(asked[2]) + "\n"), io.StringIO()
            with contextlib.redirect_stdout(said):
                serve_mcp(lambda meta: None)  # the adapter cannot tell whose call it is
            assert json.loads(said.getvalue())["result"]["isError"] is True
        finally:
            os.chdir(cwd)
            sys.stdin, tempfile.tempdir = stdin, temp
    print("ok")
