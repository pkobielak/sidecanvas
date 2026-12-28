#!/usr/bin/env python3
"""The scrolling view of a session's canvas: every turn below the last one, with its tool calls named as rows.

viewers/pages.py is the view a pane opens with; the m key goes from one to the other. This file also holds what both share.

  terminal.py live <canvas_file> [adapter]     the pane command: row namer + viewer
  terminal.py view <canvas_file>               viewer only (look at an old session)
  terminal.py replay <events_file> <adapter>   dev tool: push recorded events through that adapter's namer again
  terminal.py selftest

It reads the session's files (core/store.py) and nothing else of the session. While it runs as `live` it is the
session's screen and says so in the screen record: up, its width, its process.

What it paints beside the drawings (turns, named rows) comes from core/rows.py, with the adapter's namer,
adapters/<adapter>/namer.py. Without a namer the canvas shows drawings only.
"""
import contextlib, io, json, math, os, re, select, shutil, signal, subprocess, sys, tempfile, termios, threading, time, tty

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core.checks import ROWS, TAG, clean, wid
from core.store import append, load, set_screen
from core import rows
from core.rows import Worker, fold, namer_of, render_loop
from viewers.herdr import on_screen

E = "\x1b["
COLORS = {"orange": 214, "blue": 75, "green": 114, "purple": 141, "cyan": 80, "yellow": 221, "pink": 211, "grey": 250, "white": 255, "red": 203}
SPIN = "◐◓◑◒"


def c(fg, s, bg=None, bold=False):
    return f"{E}{'1;' if bold else ''}38;5;{fg}{f';48;5;{bg}' if bg is not None else ''}m{s}{E}0m"


def fit(s, n):
    # like clean, but n counts columns: wide characters (CJK, emoji) take two
    s = clean(s, n)
    while wid(s) > n:
        s = s[:-2] + "…"
    return s


PR_INFO = {}  # url -> what GitHub last said; filled by pr_loop, never stored in the canvas file
RUNNING = {"", "PENDING", "QUEUED", "IN_PROGRESS", "EXPECTED", "WAITING"}  # a check that has not ended


def checks_of(info):
    return [str(r.get("conclusion") or r.get("state") or r.get("status") or "").upper() for r in info.get("statusCheckRollup") or [] if isinstance(r, dict)]


def pr_loop(canvas):
    while True:
        urls = fold(load(canvas))[4]
        for url in urls:
            info = PR_INFO.get(url, {})
            if info.get("state") == "MERGED" and RUNNING.isdisjoint(checks_of(info)):
                continue  # nothing about it changes any more
            try:
                out = subprocess.run(["gh", "pr", "view", url, "--json", "number,title,state,isDraft,statusCheckRollup"], capture_output=True, text=True, timeout=20)
                PR_INFO[url] = json.loads(out.stdout)
            except (OSError, ValueError, subprocess.SubprocessError):
                PR_INFO.setdefault(url, {"title": "could not ask GitHub (is gh logged in?)"})
        time.sleep(60 if all(u in PR_INFO for u in urls) else 5)


def pr_rows(prs, cols):
    # fixed columns: status 8, checks 8, name up to 40 (padded to the longest shown), then the full link
    shown = prs[-4:]
    if not shown:
        return []
    cells = []
    for url in shown:
        info = PR_INFO.get(url)
        if info is None:
            cells.append(("…", 245, "", 250, "asking GitHub…", url))
            continue
        word = "draft" if info.get("isDraft") and info.get("state") == "OPEN" else str(info.get("state", "?")).lower()
        runs = checks_of(info)
        if any(r in ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED") for r in runs):
            check, ccol = "✖ checks", 203
        elif not RUNNING.isdisjoint(runs):
            check, ccol = "◐ checks", 221
        else:
            check, ccol = ("✔ checks" if runs else ""), 78
        name = (f"#{info['number']} " if info.get("number") else "") + str(info.get("title", ""))
        cells.append((word, {"open": 78, "draft": 245, "merged": 141, "closed": 203}.get(word, 250), check, ccol, name, url))
    # always one line: status 8, checks 8, the full link, and the name gets what is left (at most 40)
    limit = min(40, cols - 24 - max(len(u) for u in shown))
    names = [fit(name, limit) if limit >= 4 else "" for *_, name, _ in cells]
    width = max(wid(n) for n in names)
    rows = [" " + c(col, clean("● " + word, 8).ljust(8)) + "  " + c(ccol, check.ljust(8)) + "  " + c(255, n + " " * (width - wid(n))) + "  " + c(75, url)
            for (word, col, check, ccol, _, url), n in zip(cells, names)]
    return [c(103, "━━ pull requests " + "━" * max(0, cols - 17))] + rows




def with_raw(turns):
    # a call the namer has not named yet shows what it reaches and a bar in the place of its words, never the raw input
    for turn in turns:
        for k, call in enumerate(turn["calls"]):
            if call["draw"] is None and call["tool"]:
                call["draw"] = {"to": call["kind"][0], "color": call["kind"][1], "label": "▒" * (16 + k * 7 % 11), "raw": True}
    return turns


def bone(call, now, tone):
    # the colour of a call's words, or of the bar in their place: it breathes while they can still come, then stands still
    if not call["draw"].get("raw"):
        return tone
    return 238 + round(2.5 + 2.5 * math.sin(now * 5)) if now - call["t"] < 30 else 238


def state_of(call, turn, is_last):
    if call["end"] is not None:
        return "ok" if call["ok"] else "fail"
    return "active" if is_last and turn["end"] is None else "gone"  # no result and the turn moved on: interrupted


def flow(n, frame, accent):
    return "".join(c(accent if (i - frame) % 6 < 2 else 238, "━") for i in range(n))  # bright dashes marching right


def edge_rows(call, state, k, total, frame, now, arrow, cols):
    d = call["draw"]
    col = COLORS.get(str(d.get("color")), 250)
    to, label = clean(d.get("to", "?"), 28), clean(d.get("label", ""), max(20, cols - 7))
    note = clean(call["note"], max(12, cols - arrow - wid(to) - 14)) if call["note"] else None  # whatever the row has left
    if state == "active":
        line, head, label = flow(arrow, frame, col), c(col, "▶", bold=True), c(bone(call, now, 255), label, bold=True)
        # nothing tells us when the human answered, so this says what is known: they were asked
        status = c(221, (f"◐ asked for your approval " if call.get("wait") else f"{SPIN[frame // 2 % 4]} ") + f"{now - call['t']:.1f}s", bold=bool(call.get("wait")))
    elif state == "ok":
        line, head, label = c(71, "━" * arrow), c(71, "▶"), c(bone(call, now, 250), label)
        status = c(78, "✔ " + (note or f"{call['end'] - call['t']:.1f}s"))
    elif state == "fail":
        line, head, label = c(167, "━" * arrow), c(167, "✖"), c(bone(call, now, 174), label)
        status = c(203, "✖ " + (note or "failed"), bold=True)
    else:
        line, head, label = c(240, "╌" * arrow), c(240, "▶"), c(bone(call, now, 240), label)
        status = c(240, "⊘ no result")
    target = c(16, f" {to} ", bg=col, bold=state == "active")
    joint = "━" if total == 1 else "┏" if k == 0 else "┗" if k == total - 1 else "┣"
    return ["  " + c(240, "┃" if k else " ") + "  " + label, "  " + c(240, joint) + f"{line}{head} {target}  {status}"]


def chain_rows(chain, frame, cols):
    nodes = chain.get("nodes")
    nodes = [clean(x, 26) for x in (nodes if isinstance(nodes, list) else []) if isinstance(x, str)][:8]
    at = chain.get("at") if isinstance(chain.get("at"), int) else 0
    rows, top, mid, bot, used = [], "", "", "", 3
    for i, name in enumerate(nodes):
        w = wid(name) + 2
        if top and used + w + 5 > cols:  # wrap long plans onto another row of boxes
            rows += ["   " + top, "   " + mid, "   " + bot]
            top, mid, bot, used = "", "", "", 3
        col = 78 if i < at else 221 if i == at else 240  # done / in progress / waiting
        link = "" if i == len(nodes) - 1 else (flow(2, frame, 221) if i + 1 == at else c(71 if i + 1 < at else 240, "━━")) + c(245, "▶")
        top += c(col, "╭" + "─" * w + "╮") + "   "
        mid += c(col, "│ ") + c(255 if i == at else col, name, bold=i == at) + c(col, " │") + link
        bot += c(col, "╰" + "─" * w + "╯") + "   "
        used += w + 5
    return rows + ["   " + top, "   " + mid, "   " + bot] if nodes else []


HEAVY = set("━┃┏┓┗┛┣┫┳┻╋▶◀▼▲")


def tint(name):
    # a named colour, or any colour as #rrggbb
    # shortcut: #rrggbb lands on the nearest of the terminal's 216 fixed colours, upgrade to true colour once herdr is known to pass it
    if re.fullmatch(r"#[0-9a-f]{6}", name):
        return 16 + sum(min(range(6), key=lambda k: abs((0, 95, 135, 175, 215, 255)[k] - int(name[i:i + 2], 16))) * m for i, m in ((1, 36), (3, 6), (5, 1)))
    return COLORS.get(name)


def art_rows(lines, frame, moving, age=99):
    # age: seconds since the drawing was sent; <grow> and <new> play out over it
    out = []
    for y, line in enumerate([x for x in lines if isinstance(x, str)][:ROWS]):
        row, tags, x = "", [], 0
        for part in re.split(f"({TAG})", clean(line, 3000)):  # room for a tag on every character
            if re.fullmatch(TAG, part):
                if part[1] != "/":
                    tags.append(part[1:-1])
                elif tags:
                    tags.pop()
                continue
            color = next((tint(t) for t in reversed(tags) if tint(t) is not None), 240 if "dim" in tags else 250)
            back = next((tint(t[3:]) for t in reversed(tags) if t[:3] == "on-" and tint(t[3:]) is not None), None)
            shown = len(part) if "grow" not in tags else int(len(part) * min(1, age / 1.2) + 0.999)
            flash = "new" in tags and age < 8 and frame // 3 % 2 == 0
            for k, ch in enumerate(part):
                lit = moving and ch in HEAVY and (x + y - frame) % 6 < 2  # connections shimmer along their length
                if k >= shown:
                    row += " " * wid(ch)  # the rest of a growing bar
                elif "working" in tags or "pulse" in tags:  # the part in progress pulses, moving or not
                    row += c((214, 221, 229, 221)[frame // 2 % 4], ch, bold=True)
                elif back is not None:
                    row += c(231 if flash else 16, ch, bg=back, bold=True)
                else:
                    row += c(231 if lit or flash else color, ch, bold=lit or flash or "b" in tags)
                x += wid(ch)
        out.append("   " + row)
    return out


def picture_rows(pic, frame, cols, moving):
    age = time.time() - pic["t"] if isinstance(pic.get("t"), (int, float)) else 99
    by = c(240, "  " + clean(pic["form"], 20)) if isinstance(pic.get("form"), str) else ""
    num = f"{pic['num']} · " if isinstance(pic.get("num"), int) else ""
    head = "   " + c(255, "◆ " + num + clean(pic.get("title") or "picture", 60), bold=True) + by
    return [head] + (art_rows(pic["art"], frame, moving, age) if isinstance(pic.get("art"), list) else [])


def turn_rows(turn, is_last, frame, now, cols):
    title = clean(turn["title"], 60) if turn["title"] else "…"
    head = f"━━ turn {turn['n']} · "
    lines = [c(103, head) + c(189, title, bold=True) + " " + c(103, "━" * max(0, cols - len(head) - wid(title) - 2))]
    edges = [call for call in turn["calls"] if call["draw"]]
    states = [state_of(call, turn, is_last) for call in edges]
    widest = max([wid(clean(call["draw"].get("to", "?"), 28)) for call in edges] + [0])
    arrow = max(3, min(8, cols - widest - 40))  # short on purpose: the room goes to the explanation line
    for k, call in enumerate(edges):
        lines += edge_rows(call, states[k], k, len(edges), frame, now, arrow, cols)
    if turn["chain"]:
        lines += [""] + chain_rows(turn["chain"], frame, cols)
    for pic in turn["pictures"]:
        lines += [""] + picture_rows(pic, frame, cols, is_last)
    if turn["end"]:
        failed = states.count("fail")
        took = f" · {turn['end'] - turn['t']:.0f}s" if turn["t"] else ""
        stats = f"   ╰─ {len(edges)} calls{took}" + (f" · {failed} failed" if failed else "") + " · "
        if turn["summary"]:
            said = c(250, clean(turn["summary"], max(8, cols - len(stats) - 1)))
        elif is_last and now - turn["end"] < 30:
            said = c(221, f"{SPIN[frame // 2 % 4]} drawing the answer…")
        else:
            said = c(250, "turn done")
        lines.append(c(240, stats) + said)
    return lines + [""]


def draw(turns, lat, model, miss, prs, frame, scroll=0):
    cols, rows = shutil.get_terminal_size((90, 40))
    # tell the core our real width: 3 columns are our indent, 1 is kept free
    draw.screen and draw.seen != cols and set_screen(draw.screen, True, max(30, cols - 4), os.getpid())
    draw.seen = cols
    bar = pr_rows(prs, cols)
    room = max(3, rows - 2 - len(bar))
    lines, now = [], time.time()
    for turn in reversed(turns):  # from the newest turn up, as far as the pane shows: a long session has hundreds
        if len(lines) >= room + scroll:
            break
        lines = turn_rows(turn, turn is turns[-1], frame, now, cols) + lines
    pending = sum(bool(call["draw"] and call["draw"].get("raw")) for call in turns[-1]["calls"]) if turns else 0
    if not turns:
        lines.append(c(240, "  waiting for the first prompt…"))
    speed = f"last {lat[-1]:.1f}s · avg {sum(lat) / len(lat):.1f}s · max {max(lat):.1f}s" if lat else "no drawings yet"
    top = max(0, len(lines) - room)
    scroll = max(0, min(scroll, top))
    where = c(221, f" · ↑ {scroll} lines up (G = newest) · m: pages") if scroll else c(240, " · m: pages · scroll: wheel, ↑↓, PgUp/PgDn")
    footer = c(240, " canvas") + where + c(240, f" · {clean(model, 30)} · {speed}") + (c(221, f" · drawing {pending}…") if pending else "") + (c(203, f" · {miss} missed") if miss else "")
    body = lines[top - scroll: top - scroll + room]
    pinned = "".join(f"{E}{rows - len(bar) + k};1H" + line + E + "K" for k, line in enumerate(bar))
    sys.stdout.write(E + "H" + "".join(line + E + "K\n" for line in body) + E + "J" + pinned + f"{E}{rows};1H" + footer + E + "K")
    sys.stdout.flush()
    return scroll


draw.screen, draw.seen = None, None


def scrolled(fd, scroll, page):
    # the new scroll position, and whether m was pressed
    other = False
    while select.select([fd], [], [], 0)[0]:
        data = os.read(fd, 256)
        if not data:
            break
        up = data.count(b"\x1b[A") + data.count(b"k") + data.count(b"\x1b[<64;")  # arrow, k, wheel
        down = data.count(b"\x1b[B") + data.count(b"j") + data.count(b"\x1b[<65;")
        other = other or b"m" in re.sub(rb"\x1b\[[<\d;]*[A-Za-z~]", b"", data)  # without the mouse: a click ends with an m too
        scroll += 3 * (up - down) + page * (data.count(b"\x1b[5~") - data.count(b"\x1b[6~"))
        if b"G" in data or b"\x1b[F" in data or b"\x1b[4~" in data:
            scroll = 0  # End: follow the newest again
        if b"g" in data or b"\x1b[H" in data or b"\x1b[1~" in data:
            scroll = 10 ** 6  # Home: draw() clamps it to the oldest line
    return max(0, scroll), other


def newer_code(canvas, born, me=os.path.abspath(__file__)):
    # the file to restart the viewer into: the same view in the copy the session's adapter runs from now (a plugin update
    # installs into a new folder; viewers/herdr.py records it), or this file after it changed. Only code that at least parses.
    try:
        folder = os.path.dirname(open(canvas + ".viewer").read().strip())
    except OSError:
        folder = ""
    # a copy without pages.py is an older one: the hooks of a session from before the update still point there
    moved = folder and folder != os.path.dirname(me) and os.path.exists(os.path.join(folder, "pages.py"))
    for path in ([os.path.join(folder, os.path.basename(me))] if moved else []) + [me]:
        try:
            if path == me and os.path.getmtime(me) == born:
                continue
            compile(open(path, encoding="utf-8").read(), path, "exec")
            return path
        except (OSError, SyntaxError):
            pass


def paint_loop(canvas, screen=False):
    draw.screen = canvas if screen else None  # only the live viewer is the session's screen
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))  # so the hook can stop us and the terminal is restored
    sys.stdout.write(E + "?1049h" + E + "?25l" + E + "?7l" + E + "?1000h" + E + "?1006h")  # alt screen, hide cursor, no line wrap, wheel events
    size, state, frame, scroll = -1, ([], [], rows.MODEL, 0, []), 0, 0
    born, reload, awake, looked = os.path.getmtime(__file__), False, True, 0
    fd, saved = sys.stdin.fileno(), None
    if sys.stdin.isatty():
        saved = termios.tcgetattr(fd)
        tty.setcbreak(fd)  # keys arrive at once and are not echoed; Ctrl-C still works
    try:
        while True:
            if time.time() - looked > 0.2:
                awake, looked = on_screen(), time.time()
            if frame and not awake and draw.seen == shutil.get_terminal_size((90, 40)).columns:  # nobody sees it: stand still
                time.sleep(0.25)
                continue
            try:
                now_size = os.path.getsize(canvas)
            except OSError:
                now_size = 0
            if now_size != size:
                size, state = now_size, fold(load(canvas))
                with_raw(state[0])
            if saved:
                scroll, other = scrolled(fd, scroll, max(1, shutil.get_terminal_size((90, 40)).lines - 4))
                if other:
                    reload = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pages.py")
                    break
            scroll = draw(*state, frame, scroll)
            frame += 1
            if frame % 10 == 0:
                reload = newer_code(canvas, born)
                if reload:
                    break
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        if saved:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write(E + "?1006l" + E + "?1000l" + E + "?7h" + E + "?25h" + E + "?1049l")
        sys.stdout.flush()
    if reload:
        os.execv(sys.executable, [sys.executable, reload] + sys.argv[1:])


def live(canvas, adapter=None, paint=paint_loop):
    namer = namer_of(adapter)
    rows.MODEL = getattr(namer, "MODEL", rows.MODEL)
    set_screen(canvas, True, None, os.getpid())
    threading.Thread(target=render_loop, args=(canvas, canvas + "-events", Worker(namer) if namer else None), daemon=True).start()
    threading.Thread(target=pr_loop, args=(canvas,), daemon=True).start()
    try:
        paint(canvas, screen=True)
    finally:
        set_screen(canvas, False)


def view(canvas, paint=paint_loop):
    threading.Thread(target=pr_loop, args=(canvas,), daemon=True).start()
    paint(canvas)


# ---------- dev tools ----------

def replay(src, adapter):
    model = getattr(namer_of(adapter), "MODEL", "no-namer")
    out = f"{src}.{model}.canvas"
    events = [ev for ev in load(src) if "t" in ev]
    for path in (out, out + "-events"):
        open(path, "w").close()

    def feed():
        time.sleep(2)  # let the worker warm up, as it does in a real session
        prev = events[0]["t"] if events else 0
        for ev in events:
            time.sleep(max(0, min(ev["t"] - prev, 3)))  # keep the real rhythm, cap long pauses
            prev = ev["t"]
            append(out + "-events", {**ev, "t": time.time()})

    threading.Thread(target=feed, daemon=True).start()
    live(out, adapter)
    lat = fold(load(out))[1]
    if lat:
        print(f"{model}: {len(lat)} answers · avg {sum(lat) / len(lat):.2f}s · max {max(lat):.2f}s · {fold(load(out))[3]} missed · canvas: {out}")


def selftest():
    from core import checks
    assert set(COLORS) == set(checks.COLORS)  # every colour a drawing may name has a terminal colour
    ops = [{"op": "turn", "n": 1, "t": 0}, {"op": "call", "id": 1, "t": 1}, {"op": "done", "id": 1, "t": 2, "ok": False},
           {"op": "draw", "id": 1, "to": "x", "label": "\x1b[2Jboom"}, {"op": "call", "id": 2, "t": 3}, {"op": "junk"},
           {"op": "draw", "id": 99}, "not a dict", {"op": "turn", "n": 2, "t": 4}, {"op": "title", "n": 2, "text": "hi"},
           {"op": "call", "id": 3, "t": 5}, {"op": "chain", "id": 3, "nodes": ["a", "b"], "at": 1}, {"op": "pos", "off": 10, "s": 0.5}]
    turns, lat, _, miss, _ = fold(ops + [{"op": "pos", "off": 11, "s": 0.5, "miss": 2}])
    assert miss == 2 and lat.pop() == 0.5
    assert [len(t["calls"]) for t in turns] == [2, 1] and turns[1]["title"] == "hi" and lat == [0.5]
    failed, cut_off = turns[0]["calls"]
    assert state_of(failed, turns[0], False) == "fail" and state_of(cut_off, turns[0], False) == "gone"
    assert state_of(turns[1]["calls"][0], turns[1], True) == "active" and turns[1]["chain"]["at"] == 1
    assert "\x1b" not in clean(failed["draw"]["label"], 60)
    pic = {"op": "picture", "n": 2, "id": 3, "title": "t", "art": ["x"]}
    assert fold(ops + [pic])[0][1]["pictures"] == [pic]
    assert len(picture_rows({"art": ["<blue>╭─╮</blue>━▶ \x1b[2J", 5, "x"]}, 0, 80, True)) == 3 and "\x1b[2J" not in art_rows(["a\x1b[2J"], 0, False)[0]
    assert len(chain_rows(turns[1]["chain"], 0, 80)) == 3 and "Claude" not in "".join(edge_rows(failed, "fail", 0, 1, 0, 9, 10, 80))
    grown = lambda age: re.sub(r"\x1b\[[0-9;]*m", "", art_rows(["<blue><grow>████</grow></blue>|"], 0, False, age)[0])
    assert grown(0) == "       |" and grown(0.6) == "   ██  |" and grown(5) == "   ████|"
    filled = art_rows(["<on-green> A </on-green> <b>x</b> <dim>y</dim> <new>z</new>"], 0, False, 1)[0]
    assert "48;5;114m" in filled and "1;38;5;250mx" in filled and "38;5;240my" in filled and "1;38;5;231mz" in filled
    assert "1;38;5;231mz" not in art_rows(["<new>z</new>"], 0, False, 9)[0]  # the flash ends
    assert tint("#ff0000") == 196 and tint("#000000") == 16 and tint("#ffffff") == 231 and tint("blue") == 75 and tint("b") is None
    assert "38;5;196mx" in art_rows(["<#ff0000>x</#ff0000>"], 0, False)[0] and "48;5;21m" in art_rows(["<on-#0000ff> </on-#0000ff>"], 0, False)[0]
    assert re.sub(r"\x1b\[[0-9;]*m", "", art_rows(["<pulse>x</pulse> 3 < 5 > 2"], 0, False)[0]) == "   x 3 < 5 > 2"  # only real tags vanish
    assert "38;5;75mb" in art_rows(["<blue>a<b>b</b>b</blue>"], 0, False)[0].replace("1;38;5;75mb", "", 1)  # a closed inner tag gives the colour back
    assert "◆ 7 · t" in picture_rows({"num": 7, "title": "t", "art": []}, 0, 80, False)[0] and "bars" in picture_rows({"form": "bars", "art": []}, 0, 80, False)[0]
    first, again = {"op": "picture", "n": 1, "num": 3, "art": ["a"]}, {"op": "picture", "n": 2, "num": 3, "art": ["b"]}
    redrawn = fold(ops + [first, again])[0]
    assert redrawn[0]["pictures"] == [] and redrawn[1]["pictures"] == [again]  # moves down to the turn that redrew it
    with tempfile.TemporaryDirectory() as d:
        me, cv, other = os.path.abspath(__file__), os.path.join(d, "x.canvas"), os.path.join(d, "terminal.py")
        assert newer_code(cv, os.path.getmtime(me)) is None and newer_code(cv, 0) == me  # unchanged; changed
        open(cv + ".viewer", "w").write(os.path.join(d, "pages.py"))
        open(other, "w").write("x = 1")
        assert newer_code(cv, os.path.getmtime(me)) is None  # a version from before there were pages: stay
        os.remove(other), open(os.path.join(d, "pages.py"), "w").close()
        assert newer_code(cv, os.path.getmtime(me)) is None  # the named copy does not exist: stay
        open(other, "w").write("x = (")
        assert newer_code(cv, os.path.getmtime(me)) is None  # it does not parse: stay
        open(other, "w").write("x = 1")
        assert newer_code(cv, os.path.getmtime(me)) == other
    assert fold([{"op": "pr", "url": "https://github.com/a/b/pull/7"}, {"op": "pr", "url": "https://github.com/a/b/pull/7"}, {"op": "pr", "url": "javascript:x"}])[4] == ["https://github.com/a/b/pull/7"]
    PR_INFO["https://github.com/a/b/pull/7"] = {"number": 7, "title": "T", "state": "OPEN", "isDraft": False, "statusCheckRollup": [{"conclusion": "FAILURE"}]}
    bar = pr_rows(["https://github.com/a/b/pull/7"], 80)
    assert len(bar) == 2 and "#7 T" in bar[1] and "✖ checks" in bar[1] and "open" in bar[1] and pr_rows([], 80) == []
    # merged with its checks done: nothing changes any more, so GitHub is not asked again
    me, asked, rounds, kept = sys.modules[__name__], [], [], (subprocess.run, time.sleep, load)
    says = {"1": {"state": "MERGED", "statusCheckRollup": [{"conclusion": "SUCCESS"}]}, "2": {"state": "MERGED", "statusCheckRollup": [{"status": "IN_PROGRESS"}]}, "3": {"state": "CLOSED"}, "4": {"state": "OPEN"}}
    me.load = lambda path: [{"op": "pr", "url": f"https://github.com/x/y/pull/{n}"} for n in says]
    subprocess.run = lambda cmd, **kw: asked.append(cmd[3][-1]) or type("Out", (), {"stdout": json.dumps(says[cmd[3][-1]])})

    def nap(seconds):
        rounds.append(seconds)
        if len(rounds) == 2:
            raise InterruptedError
    time.sleep = nap
    try:
        pr_loop("x.canvas")
    except InterruptedError:
        assert asked == ["1", "2", "3", "4", "2", "3", "4"] and rounds == [60, 60], (asked, rounds)
    finally:
        subprocess.run, time.sleep, me.load = kept
    me, seen, loop = sys.modules[__name__], [], pr_loop
    me.pr_loop = seen.append
    try:
        view("old.canvas", lambda canvas: time.sleep(0.05))
        assert seen == ["old.canvas"]  # an old session's pull requests are asked for too
    finally:
        me.pr_loop = loop
    long = "https://github.com/some-owner/a-long-repository-name/pull/1234"
    PR_INFO[long] = {"number": 1234, "title": "A much longer pull request title that will not fit in forty columns", "state": "MERGED"}
    plain = [re.sub(r"\x1b\[[0-9;]*m", "", r) for r in pr_rows(["https://github.com/a/b/pull/7", long], 140)[1:]]
    assert [r.index("https://") for r in plain] == [63, 63] and plain[1].endswith(long) and plain[0][1:9] == "● open  " and "… " in plain[1]
    plain = lambda rows: [re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r) for r in rows]
    assert plain(art_rows(["List<str> <html> <blue>x</blue>"], 0, False)) == ["   List<str> <html> x"]  # only the rules' tags are tags
    wide = "https://github.com/a/b/pull/42"
    PR_INFO[wide] = {"number": 42, "title": "ログイン画面のリダイレクトを修正する変更とテストの追加", "state": "OPEN"}
    assert wid(plain(pr_rows([wide], 90))[1]) <= 90 and wid(fit("ログイン画面", 7)) <= 7  # wide characters are cut by columns
    with contextlib.redirect_stdout(io.StringIO()):  # an entry from a model that went wrong must not stop the viewer
        draw(*fold([{"op": "turn", "n": 1, "t": 0}, {"op": "call", "id": 1, "t": 1}, {"op": "draw", "id": 1, "to": "x", "color": ["blue"]},
                    {"op": "call", "id": 2, "t": 1}, {"op": "chain", "id": 2, "nodes": None}]), 0)
    # a long session: only the turns that show are painted, and what shows is the same as with all of them
    me, high = sys.modules[__name__], 13  # rows a turn takes here
    long, painted, real = fold([o for n in range(1, 201) for o in ({"op": "turn", "n": n, "t": 0}, {"op": "picture", "n": n, "num": n, "title": f"pic{n}", "art": ["x"] * 9})])[0], [], picture_rows
    me.picture_rows = lambda pic, *a: painted.append(pic["num"]) or real(pic, *a)

    def shows(scroll):
        painted.clear()
        with contextlib.redirect_stdout(io.StringIO()) as said:
            at = draw(long, [], "m", 0, [], 0, scroll)
        return at, [int(n) for n in re.findall(r"pic(\d+)", said.getvalue())]
    try:
        room = shutil.get_terminal_size((90, 40)).lines - 2
        assert shows(0)[1][-1] == 200 and len(painted) <= room // high + 2, len(painted)
        assert shows(high * 50)[1][-1] == 150 and len(painted) < 70
        assert shows(10 ** 6)[1][0] == 1 and shows(10 ** 6)[0] == 200 * high - room  # g: the oldest line on top
    finally:
        me.picture_rows = real
    raw = with_raw(fold([{"op": "turn", "n": 1, "t": 0}, {"op": "call", "id": 1, "t": 1, "tool": "Bash", "to": "🧪 Tests", "color": "green", "hint": "npm test"}, {"op": "call", "id": 2, "t": 1, "tool": "Read"}])[0])
    said = "\n".join(plain(turn_rows(raw[0], True, 0, 3, 80)))
    assert "npm test" not in said and " 🧪 Tests " in said and " 📄 Files " in said and said.count("▒" * 16) == 2, said  # not named yet: what it reaches, and a bar for its words
    waits = raw[0]["calls"][0]
    assert len({bone(waits, 1 + k / 10, 255) for k in range(20)}) > 3 and {bone(waits, 40 + k / 10, 255) for k in range(20)} == {238}  # the bar breathes, not for ever
    late = fold([{"op": "picture", "n": 1, "num": 1, "art": []}, {"op": "turn", "n": 1, "t": 0}, {"op": "call", "id": 1, "t": 5}, {"op": "done", "id": 1, "t": 4, "ok": True}])[0][0]
    assert len(late["pictures"]) == 1 and late["calls"][0]["end"] == 5  # a drawing waits for its turn; a result recorded first does not end before its call
    print("ok")


if __name__ == "__main__":
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if cmd == "live" and args:
        live(*args[:2])
    elif cmd == "view" and args:
        view(args[0])
    elif cmd == "replay" and len(args) > 1:
        replay(args[0], args[1])
    elif cmd == "selftest":
        selftest()
    else:
        sys.exit(__doc__)
