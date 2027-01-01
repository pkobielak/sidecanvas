"""What a drawing must be to be drawn, and when the model is sent back or reminded. No harness, no screen."""
import json, re, unicodedata

from core.store import PR_URL, load

COLORS = ("orange", "blue", "green", "purple", "cyan", "yellow", "pink", "grey", "white", "red")  # the names a drawing may use
TAG = "</?(?:(?:on-)?(?:%s|#[0-9a-f]{6})|b|dim|grow|new|working|pulse|(?:fill|pick) [\\w/]+|(?:show|tint|trend) \\w+|step \\d+|fill|pick|show|tint|trend|step)>" % "|".join(COLORS)  # anything else in angle brackets is text: List<str>, <html>
ROWS = 45  # the tallest drawing a viewer shows


def clean(s, n):
    # model output is untrusted: nothing unprintable (escape codes) may reach the terminal
    s = "".join(ch for ch in str(s) if ch.isprintable())
    return s if len(s) <= n else s[: n - 1] + "…"


def wid(s):
    n = last = 0
    for ch in s:
        if ord(ch) == 0xFE0F:  # emoji-presentation mark: herdr widens the character before it to 2 cells (measured)
            n, last = n + (2 - last if last else 0), 2 if last else 0
        elif unicodedata.category(ch) not in ("Mn", "Me", "Cf"):
            last = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
            n += last
    return n


UP_OK, DOWN_OK = set("┴┼├┤╰╯└┘┻╋┣┫┗┛▼│┃"), set("┬┼├┤╭╮┌┐┳╋┣┫┏┓▲│┃")


def filled(row, vals, past={}):
    # a row of a command's picture with the values the command printed; past: the earlier values of each name, for <trend>
    bare = lambda text: re.sub(TAG, "", text)

    def num(key):
        try:
            return float(vals[key])
        except (KeyError, ValueError):
            return 0

    def share(key):  # "done/of", or one value from 0 to 1
        a, _, b = key.partition("/")
        return min(1, max(0, num(a) / (num(b) or 1)))

    def fill(m):  # as much of the bar as is done, the rest as its track
        bar = bare(m.group(2))
        n = round(share(m.group(1)) * len(bar))
        return bar[:n] + "<#444444>" + bar[n:] + "</#444444>"

    def show(m):  # the value where the agent left room for it, in a colour of its own if it brings one; until there is one, what the agent drew
        value = vals.get(m.group(1))
        return m.group(2) if value is None else value + " " * (wid(bare(m.group(2))) - wid(bare(value)))

    def pick(m):  # one of the characters the agent listed
        return bare(m.group(2))[round(share(m.group(1)) * (len(bare(m.group(2))) - 1)):][:1]

    def trend(m):  # the newest values as a curve, as many as it has room for
        seen = past.get(m.group(1), [])[-len(bare(m.group(2))):]
        return "".join("▁▂▃▄▅▆▇█"[round(max(0, v) / (max(seen) or 1) * 7)] for v in seen) + bare(m.group(2))[len(seen):] if seen else m.group(2)

    def tint(m):  # the look the value names: a colour, working, pulse, dim
        look = vals.get(m.group(1), "")
        return f"<{look}>{bare(m.group(2))}</{look}>" if re.fullmatch(r"[\w#-]+", look) and re.fullmatch(TAG, f"<{look}>") else m.group(2)

    def step(m):  # waiting grey, running pulsing, done as the agent drew it
        n = int(m.group(1))
        at = num("step") if "step" in vals else num("done") + 1  # the step that runs now: said outright, or the one after the last done
        return m.group(2) if at > n else f"<working>{bare(m.group(2))}</working>" if at == n else f"<grey>{bare(m.group(2))}</grey>"

    for name, key, change in (("fill", r"[\w/]+", fill), ("show", r"\w+", show), ("pick", r"[\w/]+", pick), ("trend", r"\w+", trend), ("tint", r"\w+", tint), ("step", r"\d+", step)):
        row = re.sub(rf"<{name} ({key})>(.*?)</{name}>", change, row)
    return row


def only_list(art):
    # a column of text lines is prose, whatever marks stand in front of them
    rows = [re.sub(TAG, "", a) for a in art if a.strip()]
    drawn = [r for r in rows if any("\u2500" <= ch <= "\u259f" for ch in r)]  # box, line and block characters
    placed = any("<on-" in a for a in art) or sum(bool(re.search(r"\S {3,}\S", r)) for r in rows) >= 2  # filled cells, or text set in columns: a grid, a versus
    marked = sum(bool(re.match(r"\s*[○●◐…✔✖☐☑•·*-]\s", r)) for r in rows)
    boxed = any(ch in "╭╰┏┗┃━▶◀▼▲" for r in rows for ch in r)
    return len(rows) >= 3 and (not (drawn or placed) or (marked >= 3 and not boxed))


def loose_ends(art):
    # a box side (│) must start and end at a corner or junction, a tree's line may start at its title; a connection (┃) may also end on a box edge or at text, but not just beside what it should meet
    grid = []
    for line in art:
        row = []
        for ch in re.sub(TAG, "", line):
            if ch == "\ufe0f":  # widens the character before it to 2 cells, as wid() counts it
                row += [""] * bool(row and row[-1])
                continue
            w = wid(ch)
            if w == 0 and row:
                continue
            row += [ch] + [""] * (w - 1)
        grid.append(row)
    at = lambda r, x: grid[r][x] if 0 <= r < len(grid) and x < len(grid[r]) else " "
    found = []
    for x in range(max([len(r) for r in grid] + [0])):
        r = 0
        while r < len(grid):
            if at(r, x) not in ("│", "┃"):
                r += 1
                continue
            top, edge = r, {"─", "━"} if at(r, x) == "┃" else set()
            while at(r, x) in ("│", "┃"):
                r += 1
            for row, ok, side in ((top - 1, DOWN_OK | edge, "above"), (r, UP_OK | edge, "below")):
                if at(row, x) not in ok:
                    near = [n for n in (x - 2, x - 1, x + 1, x + 2) if n >= 0 and at(row, n) in ok - edge]
                    hint = f"; the line it should meet is at column {near[0] + 1}" if near else ""
                    if near or not edge and (side == "below" or at(r, x) not in ("├", "└")):
                        found.append(f"line {(top if side == 'above' else r - 1) + 1}, column {x + 1}: this vertical line meets nothing {side}{hint}")
    return found


def has_shape(text):
    # headings, a table, or a run of list items: something a drawing would carry better than prose
    lines = re.sub(r"```.*?(```|\Z)", "", text, flags=re.S).splitlines()  # code belongs in the text: its lines are not shape
    heads = sum(bool(re.match(r"\s{0,3}#{1,4} ", x)) for x in lines)
    items = sum(bool(re.match(r"\s*([-*]|\d+[.)]) ", x)) for x in lines)
    table = sum(bool(re.match(r"\s*\|.*\|\s*$", x)) for x in lines)
    return heads >= 2 or items >= 4 or table >= 2


def pictures(canvas):
    # the newest version of each numbered drawing
    latest = {}
    for o in load(canvas):
        if o.get("op") == "picture" and isinstance(o.get("num"), int):
            latest[o["num"]] = o
    return latest


def unfinished(canvas):
    # the newest drawing whose latest version still shows a part in progress
    live = [o for o in pictures(canvas).values() if any("<working>" in a for a in o.get("art", []))]
    return max(live, key=lambda o: o.get("t", 0)) if live else None


def stale(canvas, text, asked):
    # a drawing the answer points at by number, not sent again since the prompt, that still shows an open state
    latest = pictures(canvas)
    for num in map(int, re.findall(r"\bdrawing (\d+)", text.lower())):
        o = latest.get(num)
        if o and o.get("t", 0) < asked and any(ch in a for a in o.get("art", []) for ch in "◐○"):
            return o


def asked_at(canvas):
    # when the human last sent a prompt
    return max([e.get("t", 0) for e in load(canvas + "-events") if e.get("kind") == "prompt"] + [0])


def had_table(canvas):
    # did the previous answer put a table in the text? then the next prompt says so
    ends = [e for e in load(canvas + "-events") if e.get("kind") == "turn-end" and "text" in e]
    text = str(ends[-1]["text"]) if ends else ""
    return bool(re.search(r"^\s*\|.*\|\s*\n\s*\|[\s:|-]+\|\s*$", text, re.M))


def opened_prs(command, name, output):
    # a fact, like timing: the session ran "gh pr create" (or a create-pull-request tool) and a PR link came back
    ran = re.search(r"(^|[;&|\n(]\s*)gh\s+pr\s+create\b", str(command or ""))
    made = bool(ran) or "create_pull_request" in str(name).lower()
    return sorted(set(PR_URL.findall(json.dumps(output)))) if made else []


def nudge(canvas):
    # while a build drawing shows work in progress, remind the model every 5 tool calls
    pic = unfinished(canvas)
    if not pic:
        return None
    try:
        seen, count = open(canvas + ".nudge").read().split()
    except (OSError, ValueError):
        seen, count = "", 0
    count = int(count) + 1 if seen == pic["id"] else 1  # a redraw has a new id, so the count starts again
    with open(canvas + ".nudge", "w") as f:
        f.write(f"{pic['id']} {count}")
    if count % 5 == 0:
        return f'CANVAS: drawing {pic["num"]} ("{pic["title"]}") has shown the same states for {count} tool calls. If a part was finished, started or failed since, send it again now as a redraw of drawing {pic["num"]}; if nothing changed, carry on.'


def go_back(canvas, text):
    # the reason to send the model back at the end of a turn, or None. A long answer without a drawing goes back once.
    pic = unfinished(canvas)
    if pic:  # the human must not be left looking at "in progress" after the work stopped
        return f'Drawing {pic["num"]} ("{pic["title"]}") on the canvas still shows a part in progress, but you are ending the turn. Send it again as a redraw of drawing {pic["num"]} showing the real states now: green ✔ built, red ✖ failed, yellow ◐ waiting on the human, grey ○ not started. Then end with one short line and do not repeat your answer.'
    asked = asked_at(canvas)
    pic = stale(canvas, text, asked)
    if pic:  # the text moved on ("row 3 is green now") while the canvas still shows the old state
        return f'Your answer points at drawing {pic["num"]} ("{pic["title"]}"), which still shows parts as waiting (◐ or ○) and was not sent again in this turn. If anything you just said changes a state on it, send it again now as a redraw of drawing {pic["num"]} with the change wrapped in <new>…</new>. Then, or if it is still accurate, end with one short line and do not repeat your answer.'
    if len(text) < 600 or not has_shape(text):
        return None  # short, or plain prose: nothing a drawing would add
    if any(o.get("t", 0) > asked for o in pictures(canvas).values()):
        return None
    return "You answered without drawing on the canvas. Draw the substance of your answer now with the sidecanvas draw tool (the rules are in the CANVAS instructions from session start), then end with one short line. Do not repeat the answer."
