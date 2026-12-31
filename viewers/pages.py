#!/usr/bin/env python3
"""The view a canvas pane opens with: one page per turn, holding the turn's drawings.

  pages.py live <canvas_file> [adapter]     the pane command: row namer + viewer
  pages.py view <canvas_file>               viewer only (look at an old session)
  pages.py selftest

While there is nothing to show, particles form a turning lantern. The systems its tool calls reach are moons around it, and the
newest call is its caption. Red goes through it when a call fails, amber while one waits for the human. The particles fly into
the drawings when they come, and from page to page.
Keys: arrows and wheel turn the pages, t opens a turn's tool calls, r forms the page again, m goes to the scrolling view
(viewers/terminal.py, which also paints the drawings and the rows shown here).
"""
import functools, math, os, random, re, select, shutil, signal, sys, termios, time, tty

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.checks import ROWS, TAG, filled, wid
from core.rows import fold
from core.store import append, load, set_screen
from viewers import terminal as T
from viewers.herdr import on_screen

E = "\x1b["
BITS = ((1, 2, 4, 64), (8, 16, 32, 128))  # braille dot by column, row
DEPTH = (23, 24, 31, 38, 44, 80, 123, 195)  # back of the globe to its front
RED, AMBER = (52, 88, 124, 160, 196, 203, 210, 224), (58, 94, 136, 172, 214, 221, 228, 230)  # the same, after a failure; while it waits for the human
SEQ = re.compile(r"\x1b\[([0-9;]*)m|(.)", re.S)
width = functools.lru_cache(4096)(wid)

# ---------- the globe ----------

COUNT, TAU = 1500, 2 * math.pi
FULL = 0.21  # radius of the lantern, as a part of the pane's shorter side
TURN = 0.4 / 1.92  # a turned page takes 0.4 s: its longest flight is 1.92 at pace 1
FPS = 30  # always, while somebody looks
SLOW, FAST = 1.3, 2.6  # how fast the lantern moves while the agent is idle, and while it works


def breath(p):  # never quite the same twice
    return 1 + 0.035 * math.sin(p * 0.9) + 0.02 * math.sin(p * 0.53 + 1)


# A round globe whose ten meridians swing like strings, with thoughts running along them, up one and down the next.
# What does not change from frame to frame, for each step from pole to pole: where it is, and the parts of its swing.
STEPS = [(t, math.sin(lat), math.cos(lat), math.sin(2.2 * lat), math.cos(2.2 * lat))
         for t in ((i + 0.5) / (COUNT // 10 + 1) for i in range(COUNT // 10)) for lat in (math.pi * (t - 0.5),)]


def globe(phase, cols, rows, middle=None, mood=None):
    # every particle of the lantern as (x, y, colour) in braille dots, 2 across and 4 down per cell; middle: the row it hangs at
    # mood (colours, in, out): another colour comes in at the south pole, where the calls hang, and leaves over the north pole
    # It is painted up to 40 times a second, so the inner loop does no more than it has to.
    out, size, sin, cos = [], min(cols * 2, rows * 4) * FULL * breath(phase), math.sin, math.cos
    midy = (rows / 2 if middle is None else middle) * 4
    leans, leanc, tilts, tiltc = sin(0.2), cos(0.2), sin(0.35), cos(0.35)
    colours, start, end = mood if mood else (DEPTH, 1, 0)
    for k in range(10):
        swing, turned = phase * 0.6 + k * 1.9, TAU * k / 10 + phase * 0.5
        ss, sc, pull = 0.42 * sin(swing), 0.42 * cos(swing), 0.07 * (1 + sin(phase * 0.5 + k * 2.4))
        lag, late = (phase * 0.4 + k * 0.618) % 1.7, k * 0.618 % 1 * 0.12
        for t, y, flat, s2, c2 in STEPS:
            a, r = turned + s2 * sc + c2 * ss, 0.95 * flat * (1 - pull * flat)
            x, z, y = r * cos(a), r * sin(a), 0.95 * y
            y, z = y * tiltc - z * tilts, y * tilts + z * tiltc
            behind = lag - (t if k % 2 else 1 - t)
            z += 2.2 - 4 * behind if 0 < behind < 0.35 else 0.7
            out.append((cols + (x * leanc - y * leans) * size, midy + (x * leans + y * leanc) * size,
                        (colours if end <= 1 - t + late < start else DEPTH)[0 if z < 0 else 7 if z >= 2 else int(z * 4)]))
    return out


# ---------- pages ----------

def cells_of(row):
    # an ANSI row as (column, character, style, width)
    x, sgr, out = 0, "", []
    for style, ch in SEQ.findall(row):
        if not ch:
            sgr = "" if style == "0" else style
            continue
        w = width(ch)
        if not w and out:  # a mark that belongs to the character before it, and may make it wider
            at, base, look_, had = out[-1]
            out[-1] = (at, base + ch, look_, width(base + ch))
            x += out[-1][3] - had
            continue
        out.append((x, ch, sgr, w))
        x += w
    return out


def pic_rows(pic, frame, cols, moving):
    # particles do what <grow> did, so a drawing is always seen fully grown
    t = pic.get("t")
    return T.picture_rows({**pic, "t": min(t, time.time() - 2)} if isinstance(t, (int, float)) else pic, frame, cols, moving)


def turns_of(ops, turns=None):
    # fold() moves a drawing that is sent again to the newest turn; here that turn gets a copy, and an old page stays as it was.
    # On a page the drawings go by number: those that travel along are on top, new ones come below.
    turns, sent = fold(ops)[0] if turns is None else turns, {}
    for o in ops:
        if isinstance(o, dict) and o.get("op") == "picture":
            sent.setdefault(o.get("n"), {})[o.get("num", o.get("id"))] = o
    for turn in turns:
        turn["pictures"] = sorted(sent.get(turn["n"], {}).values(), key=lambda o: o["num"] if isinstance(o.get("num"), int) else 0)
    return turns


def drawn(page):  # when something was last drawn on a page
    return max([pic["t"] for pic, *_ in page[3] if isinstance(pic.get("t"), (int, float))] + [0])


def newest(pages):  # the page to follow: of the last turn's pages, the one that was drawn on last
    return max([i for i, p in enumerate(pages) if p[0] is pages[-1][0]], key=lambda i: (drawn(pages[i]), -i))


def logs_of(turns):
    # the pages while the human reads the tool calls: every turn that has some, also one without a drawing, and the last one
    return [(turn, 0, 1, []) for turn in turns if turn is turns[-1] or any(call["draw"] for call in turn["calls"])]


def pages_of(turns, cols, rows):
    # [(turn, part, parts, [(picture, first row, last row)])]: a turn is one page, more only when it does not fit
    out = []
    for turn in turns:
        parts, used = [], rows
        for pic in turn["pictures"]:
            n = 1 + min(len(pic.get("art") or []), ROWS)  # its title and its rows; painting them all to count took 60 ms in a long session
            for a in range(0, n, rows):
                b = min(n, a + rows)
                if used + 1 + b - a > rows:
                    parts.append([])
                    used = -1
                parts[-1].append((pic, a, b))
                used += 1 + b - a
        out += [(turn, k, len(parts), p) for k, p in enumerate(parts)]
    if not turns or not turns[-1]["pictures"]:
        out.append((turns[-1] if turns else None, 0, 1, []))  # nothing drawn yet: the globe
    return out


def grid(page, frame, cols, rows, moving):
    # {(row, column): (character, style, width, identity)}, centred
    blocks = [[cells_of(r) for r in pic_rows(pic, frame, cols, moving)[a:b]] for pic, a, b in page[3]]
    y, out = max(0, (rows - sum(map(len, blocks)) - len(blocks) + 1) // 2), {}
    for (pic, a, _), block in zip(page[3], blocks):
        solid = [[k for k in r if k[1] != " " or "48;5" in k[2]] for r in block]
        left = min([r[0][0] for r in solid if r] + [cols])
        right = max([r[-1][0] + r[-1][3] for r in solid if r] + [0])
        shift = max(0, (cols - right + left) // 2) - left
        for k, r in enumerate(solid):
            for x, ch, sgr, w in r:
                if 0 <= x + shift and x + shift + w <= cols and y + k < rows:
                    out[y + k, x + shift] = (ch, sgr, w, (pic.get("num", pic.get("id")), a + k, x))
        y += len(block) + 1
    return out


GRACE = 6  # seconds the calls stay under a drawing once the turn is over
SAID = 4  # how many tool calls the lantern's captions hold


LONG = 8  # seconds after which a running call that prints takes the stage


def staged(turn, now):
    # the call that takes the stage: the newest one while it runs; at once with a picture of its own, after LONG with what it printed
    named = named_of(turn) if turn else []
    call = named[0][1] if named else None
    live = call and T.state_of(call, turn, True) == "active" and not call.get("wait")
    return call if live and (call["art"] or call["lines"] and now - call["t"] >= LONG) else None


def stage_rows(call):
    return len(call["art"]) if call["art"] else 4  # a count and three lines


def panel(out, row, call, now, cols, hue_, name):
    # the stage of a long call: its own picture with the values its command sent so far, or else a count if it prints one, and its last lines
    if call["art"]:
        left = max(0, (cols - max(wid(re.sub(TAG, "", filled(r, {}))) for r in call["art"])) // 2)
        for k, r in enumerate(T.art_rows([filled(r, call["vals"], call["past"]) for r in call["art"]], int(now * 10), True)):
            put(out, row + k, left, r, (name, f"art{k}"))
        return
    wide = min(cols - 8, 60)
    count = re.search(r"(\d+) ?(?:/|of) ?(\d+)", call["lines"][-1])
    if count and 0 < int(count.group(1)) <= int(count.group(2)):  # it counts its own steps
        done = round(int(count.group(1)) / int(count.group(2)) * wide * 0.6)
        put(out, row, (cols - wide) // 2, T.c(hue_, "█" * done) + T.c(238, "░" * (round(wide * 0.6) - done)) + T.c(252, f"  {count.group(1)} of {count.group(2)}"), (name, "bar"))
    for k, text in enumerate(call["lines"]):
        put(out, row + 1 + k, (cols - wide) // 2, T.c(252 if k == len(call["lines"]) - 1 else 242, T.fit(text, wide)), (name, f"line{k}"))  # as in a terminal: from the left


def outcome(call, turn, last, now):
    # how a tool call stands, as in the scrolling view: (state, words, colour)
    state, took = T.state_of(call, turn, last), f"{(call['end'] or now) - call['t']:.1f}s"
    note = T.clean(call["note"], 200) if call["note"] else ""
    return (state, *{"ok": ("✔ " + (note or took), 114), "fail": ("✖ " + (note or "failed"), 203), "gone": ("no result", 240),
                     "active": ("waiting for you · " + took, 221) if call.get("wait") else (f"{T.SPIN[int(now * 10) // 2 % 4]} {took}", 221)}[state])


def system(call):
    return T.clean(call["draw"].get("to", "?"), 28), T.COLORS.get(str(call["draw"].get("color")), 250)


def named_of(turn):  # a turn's tool calls that have a name, with their place in the turn, the newest first
    return [(i, call) for i, call in enumerate(turn["calls"]) if call["draw"]][::-1]


def put(out, row, x, text, name):
    # an ANSI text into {(row, column): cell}; x None: in the middle of that many columns, given as a tuple
    cells = cells_of(text)
    if isinstance(x, tuple):
        x = max(0, (x[0] - (cells[-1][0] + cells[-1][3] if cells else 0)) // 2)
    for at, ch, sgr, w in cells:
        if ch != " ":
            out[row, x + at] = (ch, sgr, w, (*name, at))


def captions(turn, count, now, cols, big=None):
    # what the lantern says: the newest call in bold, and the ones before it below; big: the call that takes the stage
    out, row = {}, 0
    for k, (i, call) in enumerate(named_of(turn)[:count]):
        (state, words, tone), (to, hue_), label = outcome(call, turn, True, now), system(call), T.fit(call["draw"].get("label", ""), cols - 4)
        put(out, row, (cols,), T.c(250 if k else 255, label, bold=not k), ((turn["n"], i), "label"))
        put(out, row + 1, (cols,), T.c(hue_, to) + "   " + T.c(tone, T.fit(words, cols - wid(to) - 7), bold=state == "fail" and not k), ((turn["n"], i), "more"))
        if call is big:
            panel(out, row + 2, call, now, cols, hue_, (turn["n"], i))
        row += 3 + (stage_rows(call) if call is big else 0)  # the calls before it slide down
    return out


def beads(turn, count, skip, now, cols, last):
    # the calls of a turn to read through, as beads on a string that hangs from the lantern
    out = {}
    for k, (i, call) in enumerate(named_of(turn)[skip:skip + count]):
        (state, words, tone), (to, hue_) = outcome(call, turn, last, now), system(call)
        put(out, 2 * k, 3, T.c(203 if state == "fail" else hue_, "●"), ((turn["n"], i), "bead"))
        put(out, 2 * k, 6, T.c(252, T.fit(call["draw"].get("label", ""), cols - 7)), ((turn["n"], i), "label"))
        put(out, 2 * k + 1, 6, T.c(hue_, to) + "   " + T.c(tone, T.fit(words, cols - wid(to) - 10)), ((turn["n"], i), "more"))
    return out


# ---------- moons: the systems the agent reaches ----------

BALL = [(math.sqrt(1 - y * y) * math.cos(i * 2.4), y, math.sqrt(1 - y * y) * math.sin(i * 2.4)) for i in range(44) for y in (1 - 2 * (i + 0.5) / 44,)]
SEATS = ((-0.71, -0.62), (0.71, -0.62), (-0.71, 0.5), (0.71, 0.5), (-0.37, -1.5), (0.37, -1.5))  # x in half panes, y in lanterns


OUT, HOLD = 1.5, 5  # seconds the work streams out to a moon at least, and how long it stays joined after: calls follow each other about 4 s apart
ALARM = 6  # seconds a failure stays red, on the lantern and on its moon


def answered(call):
    # when the answer starts on its way back: not before the call was seen going out; None: it still runs
    return call["end"] and max(call["end"], (call["draw"].get("t") or call["t"]) + OUT)


def moons_of(turn, now, cols, size, phase):
    # the systems of a turn, each at its seat around the lantern, from the lantern's middle: [(x, y, name, colour, its newest call,
    # whether it stays connected: the agent is still busy with what the turn's newest call brought)]
    seats, order, named = {}, [], [call for _, call in named_of(turn)[::-1]]
    for call in named:
        to, tone = system(call)
        if to not in order:
            order.append(to)
        seat = order.index(to) % len(SEATS)
        held = seats[seat][2] if seat in seats else None
        if not (held and held["ok"] is False and now < answered(held) + 2):  # a failure is seen before the next call takes its place
            seats[seat] = (to, tone, call)
    return [(SEATS[k][0] * cols, SEATS[k][1] * size + 2 * math.sin(phase * 0.5 + k * 1.7), *what, turn["end"] is None and what[2] is named[-1]) for k, what in seats.items()]


def orbit(turn, phase, now, cols, middle, size, near):
    # the particles of the moons, (x, y, colour) in dots: work streams out to a system, and its answer comes back
    # size: the lantern's radius in dots; near: 0 with the moons inside it, 1 with them at their seats
    out, midy, c, d = [], middle * 4, math.cos(phase * 0.7), math.sin(phase * 0.7)
    for x, y, _, tone, call, stays in moons_of(turn, now, cols, size, phase):
        since = now - (answered(call) or now + 1)
        busy, fresh = since < 0, since < HOLD
        face = 203 if call["ok"] is False and 0 <= since < ALARM else tone
        r, far = (8 + 1.2 * math.sin(phase * 2)) if busy else 6.5, math.hypot(x, y) or 1
        for bx, by, bz in BALL:
            out.append((cols + x * near + r * (bx * c - bz * d), midy + y * near + r * by, 237 if bx * d + bz * c <= 0 else face))
        if (fresh or stays) and near > 0.9:
            for k in range(46):
                if not stays and k * 0.618 % 1 < since - HOLD + 1:
                    continue  # in its last second the connection thins out
                t = (k / 46 + phase * (0.16 if busy else -0.3)) % 1
                out_, bend = size * 0.97 + (far - size * 0.97 - r - 1) * t, 9 * math.sin(math.pi * t) * (1 if x * y < 0 else -1)
                out.append((cols + x / far * out_ - y / far * bend, midy + y / far * out_ + x / far * bend, tone if busy or not fresh else 120 if call["ok"] else 203))
    return out


def string(high, phase, cols, middle, size, top, alarm):
    # the string the beads hang on: from the lantern's south pole in a loose curve to the first bead, then down, swaying
    x0, y0, x1, y1, out = cols - 0.18 * size, middle * 4 + 0.87 * size, 7, top * 4 + 2, []
    long = 170 + 4 * (high - 1)  # high: the rows from the first bead to the last
    for k in range(long):
        if k < 170:
            t = k / 170
            u, sag = 1 - t, 3 * math.sin(phase * 0.6 + 5 * t) * math.sin(math.pi * t)
            x = u ** 3 * x0 + 3 * u * u * t * x0 + 3 * u * t * t * (x1 + 6) + t ** 3 * x1
            y = u ** 3 * y0 + 3 * u * u * t * (y0 + 9) + 3 * u * t * t * (y1 - 12) + t ** 3 * y1 + sag
        else:
            x, y = x1 + 0.9 * math.sin(phase * 0.6 + k * 0.05), y1 + k - 170
        out.append((x, y, 203 if alarm else 123 if (k / 90 - phase * 0.35) % 1 < 0.1 else 238))
    return out


def moods(turn, now):
    # when the last tool call failed, and since when one waits for the human's approval
    calls = turn["calls"] if turn else []
    return (max([c["end"] for c in calls if c["end"] and not c["ok"]] + [0]),
            max([c["wait"] for c in calls if c.get("wait") and not c["end"]] + [0]) if turn and turn["end"] is None else 0)


def hue(sgr):
    m = re.search(r"48;5;(\d+)", sgr) or re.search(r"38;5;(\d+)", sgr)
    return int(m.group(1)) if m else 250


# ---------- particles between two scenes ----------

def look(cell):
    # what tells a changed cell from one that is only moving: connections shimmer and working parts pulse through these colours
    ch, sgr = cell[:2]
    return ch, 0 if ch in T.HEAVY else "pulse" if sgr in PULSE else sgr


FLASH = "1;38;5;231"  # what <new> blinks with: the same cell, seen while it still blinked
PULSE = {f"1;38;5;{n}" for n in (214, 221, 229)}


class Stage:
    # what is on screen: a page's cells, or the globe (cells None), and the particles on their way to it
    def __init__(self):
        self.cells, self.old, self.flights, self.shown, self.leaves = None, {}, [], {}, {}
        self.start, self.end, self.slides, self.glide = 0, 0, [], 0

    def where(self, f, t, ball):
        (sx, sy, scol, sgi, _), (tx, ty, tcol, tgi, _), delay, dur, bend, wind = f
        if sgi is not None:
            sx, sy, scol = ball[sgi]
        if tgi is not None:
            tx, ty, tcol = ball[tgi]
        p = (t - delay) / dur
        if p <= 0:
            return sx, sy, scol
        if p >= 1:
            return tx, ty, tcol
        k, side = p * p * (3 - 2 * p), bend * math.sin(math.pi * p)
        return sx + (tx - sx) * k - (ty - sy) * side + wind * math.sin(math.pi * p), sy + (ty - sy) * k + (tx - sx) * side, scol if p < 0.55 else tcol

    def visible(self, t):
        seen = {k: v for k, v in self.old.items() if t < self.leaves.get(k, 0)}
        if self.cells:
            seen.update((k, v) for k, v in self.cells.items() if t >= self.shown.get(k, 0))
            if t < self.glide:
                p = t / self.glide
                p = p * p * (3 - 2 * p)
                for (y, x), k in self.slides:
                    if k in self.cells:
                        seen[y + round((k[0] - y) * p), x + round((k[1] - x) * p)] = self.cells[k]
        return seen

    def go(self, cells, now, ball, pace=1, way=0, spring=None):
        # pace: how long the flight takes, 1 for a drawing taking shape, less for a turned page
        # way: 1 to the next page, -1 to the one before: a sweep across the pane, in place of the swirl a drawing forms with
        # spring: points that new things come out of; what goes then turns to dust, and what changed forms anew on the spot;
        # there a new colour alone is no change: the words of a tool call stay readable when it ends
        t, rnd = now - self.start, random.Random()
        seen = self.visible(t)
        points = lambda some, n: [(x * 2 + rnd.random() * 2 * c[2], y * 4 + rnd.random() * 4, hue(c[1]), None, (y, x))
                                  for (y, x), c in some.items() for _ in range(n)]
        many = lambda some: max(1, min(4, 1400 // max(1, len(some))))
        flights, shown, leaves, slides = [], {}, {}, []
        source = dict(seen)
        target = dict(cells or {})
        at = {c[3]: k for k, c in seen.items()}
        for k, c in list(target.items()):  # a drawing that is on both pages: it stays, or glides to its new place as itself
            was = at.get(c[3])
            if was is not None and (look(seen[was]) == look(c) or seen[was][:2] == (c[0], FLASH) or spring is not None and seen[was][0] == c[0]):
                del target[k]
                source.pop(was, None)
                if was == k:
                    leaves[k], shown[k] = 0, 0
                else:
                    slides.append((was, k))
                    shown[k] = 1.6 * pace
        if self.flights:
            loose = [self.where(f, t, ball) + (None, None) for f in self.flights
                     if (f[1][4] is None or t < self.shown.get(f[1][4], 0)) and (f[0][4] is None or t >= f[2])]
        else:
            loose = [b + (i, None) for i, b in enumerate(ball)] if self.cells is None else []
        def send(src, dst):
            if src and not dst:
                dst = [(p[0], p[1] + 30, 236, None, None) for p in src]
            blur = lambda p: p[0] + p[1] * 0.4 + rnd.gauss(0, 16)  # neighbours travel together, but not in ranks
            src.sort(key=blur), dst.sort(key=blur)
            n = max(len(src), len(dst))
            for i in range(n if src else 0):
                turn_at = (n - i if way > 0 else i) / n  # both lists run from left to right
                flights.append((src[i * len(src) // n], dst[i * len(dst) // n], (0.8 if way else 0.5) * turn_at + rnd.random() * (0.12 if way else 0.25),
                                rnd.uniform(0.7, 1) if way else rnd.uniform(0.7, 1.15), 0 if way else rnd.gauss(0.22, 0.16), -way * rnd.uniform(4, 22)))

        if spring is None:
            src = loose + points(source, many(source))
            dst = points(target, many(target)) if cells is not None else [b + (i, None) for i, b in enumerate(ball)]
            if dst and not src:
                src = [p[:4] + (None,) for p in points(seen, 1)] or [b + (None, None) for b in ball]  # sparks off what is already there
            send(src, dst)
        else:
            had, have = {c[3][0] for c in (self.cells or {}).values()}, {c[3][0] for c in (cells or {}).values()}
            part = lambda some, ids, inside: {k: c for k, c in some.items() if (c[3][0] in ids) is inside}
            stay, gone, changed, new = part(source, have, True), part(source, have, False), part(target, had, True), part(target, had, False)
            here = (loose if changed else []) + points(stay, many(stay))
            send(here or (list(spring) if changed else []), points(changed, many(changed)))
            send(list(spring) if new else [], points(new, many(new)))
            send(points(gone, 1), [])
        flights = [(s, d, delay * pace, dur * pace, *path) for s, d, delay, dur, *path in flights]
        for s, d, delay, dur, *_ in flights:
            if s[4] is not None:
                leaves[s[4]] = min(delay, leaves.get(s[4], 9))
            if d[4] is not None:
                shown[d[4]] = max(delay + dur, shown.get(d[4], 0))
        self.old, self.cells, self.flights, self.shown, self.leaves = seen, cells, flights, shown, leaves
        self.slides, self.glide = slides, 1.6 * pace if slides else 0
        self.start, self.end = now, max([f[2] + f[3] for f in flights] + [self.glide])

    def layer(self, now, ball, cols, rows, top=0):
        # the cells and the dots it shows now; top: the row its own row 0 is at
        t, dots = now - self.start, {}
        if (self.flights or self.slides) and t >= self.end:
            self.flights, self.old, self.shown, self.slides, self.glide = [], {}, {}, [], 0
        seen = self.visible(t)
        if self.flights:
            flying = [self.where(f, t, ball) for f in self.flights
                      if (f[0][4] is None or t >= f[2]) and (f[1][4] is None or t < self.shown.get(f[1][4], 0))]
        else:
            flying = ball if self.cells is None else []
        for x, y, col in flying:
            px, py = int(x), int(y) + top * 4
            if 0 <= px < cols * 2 and 0 <= py < rows * 4:
                bits, had = dots.get((py // 4, px // 2), (0, 0))
                dots[py // 4, px // 2] = bits | BITS[px % 2][py % 4], max(had, col)
        return {(y + top, x): c for (y, x), c in seen.items()} if top else seen, dots

    def paint(self, now, ball, cols, rows, calls=None, top=0, sparks=()):
        # calls: another stage, shown over this one from row top on; sparks: free particles behind both
        seen, dots = self.layer(now, ball, cols, rows)
        for x, y, col in sparks:
            px, py = int(x), int(y)
            if 0 <= px < cols * 2 and 0 <= py < rows * 4:
                bits, had = dots.get((py // 4, px // 2), (0, 0))
                dots[py // 4, px // 2] = bits | BITS[px % 2][py % 4], had or col
        if calls:
            over, more = calls.layer(now, [], cols, rows, top)
            seen = {**seen, **over}
            dots.update((k, (dots.get(k, (0, 0))[0] | bits, col)) for k, (bits, col) in more.items())
        out, full = [], {y for y, _ in seen} | {y for y, _ in dots}
        for y in range(rows):
            row, x, style = "", 0, ""
            if y not in full:
                out.append(" " * cols + E + "0m")
                continue
            while x < cols:
                cell, dot = seen.get((y, x)), dots.get((y, x))
                ch, want, w = (cell[0], cell[1], cell[2]) if cell else (chr(0x2800 + dot[0]), f"38;5;{dot[1]}", 1) if dot else (" ", "", 1)
                if want != style:
                    row, style = row + E + "0m" + (E + want + "m" if want else ""), want
                row, x = row + ch, x + w
            out.append(row + E + "0m")
        return out


# ---------- the pane ----------

def footer(page, at, total, behind, cols, calls=None):
    # calls, while the tool calls are open: (the first one shown, the last one shown, all of them)
    turn, part, parts, pics = page
    if turn is None:
        left = "ready"
    elif calls:
        left = f"turn {turn['n']} · " + (f"calls {calls[0]}-{calls[1]} of {calls[2]}" if calls[2] else "no tool calls")
    elif not pics:
        left = f"turn {turn['n']} · " + ("no drawing in this answer" if turn["end"] else "working…")
    else:
        left = f"turn {turn['n']}" + (f" ({part + 1}/{parts})" if parts > 1 else "") + (f" · {turn['title']}" if turn["title"] else "")
    keys = "  ←→ turns · ↑↓ calls · t back " if calls else "  ←→ · t calls · m all turns "
    trail = "".join("◉" if i == at else "●" for i in range(max(0, min(at - 4, total - 9)), min(total, max(9, at + 5)))) + f" {at + 1}/{total}"
    note = " new ▶" if behind else ""
    left = T.fit(left, max(8, cols - wid(keys) - wid(trail) - wid(note) - 4))
    gap = max(1, cols - 2 - wid(left + trail + note + keys))
    return " " + T.c(189, left) + " " * gap + T.c(221 if behind else 80, trail + note) + T.c(240, keys)


def keys_of(fd):
    data = b""
    while select.select([fd], [], [], 0)[0]:
        got = os.read(fd, 256)
        if not got:
            break
        data += got
    has = lambda *some: any(s in data for s in some)
    turn = -1 if has(b"\x1b[A", b"\x1b[D", b"\x1b[5~", b"\x1b[<64;", b"k", b"h") else 1 if has(b"\x1b[B", b"\x1b[C", b"\x1b[6~", b"\x1b[<65;", b"j", b"l", b" ") else 0
    typed = re.sub(rb"\x1b\[[<\d;]*[A-Za-z~]", b"", data)
    up_down = has(b"\x1b[A", b"\x1b[B", b"\x1b[5~", b"\x1b[6~", b"\x1b[<64;", b"\x1b[<65;", b"k", b"j")
    return turn, typed, b"\x1b[<6" in data, up_down


def paint_loop(canvas, screen=False):
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    sys.stdout.write(E + "?1049h" + E + "?25l" + E + "?7l" + E + "?1000h" + E + "?1006h")
    fd, saved, leave = sys.stdin.fileno(), None, None
    if sys.stdin.isatty():
        saved = termios.tcgetattr(fd)
        tty.setcbreak(fd)
    stage, here, key, size, room, pages, last = Stage(), None, None, -1, None, [], []
    speed, awake, looked, told = SLOW, True, 0, None
    calls, hung, middle, top, mood, failed = Stage(), (), None, 0, None, None  # the layer with the tool calls, and the lantern's place and mood
    calls.cells = {}
    prs, logs, reading, skip, opened, at_turn, near = [], [], False, 0, None, 0, 0  # the tool calls opened with t: their pages, how far they are scrolled, during which turn
    drew = due = time.time()
    phase, before, turned, born, checked = 0.0, time.time(), 0, os.path.getmtime(__file__), 0
    try:
        while leave is None:
            now = time.time()
            cols, rows = shutil.get_terminal_size((90, 40))
            bar = T.pr_rows(prs, cols)
            cols, rows = max(20, cols), max(6, rows - 2 - len(bar))
            if screen and told != cols:
                set_screen(canvas, True, max(30, cols - 4), os.getpid())
                told = cols
            if now - looked > 0.2:
                awake, looked = on_screen(), now
            if not awake:  # nobody sees it: stand still, and pick up what was drawn meanwhile once somebody does
                before = now
                time.sleep(0.25)
                continue
            try:
                now_size = os.path.getsize(canvas)
            except OSError:
                now_size = 0
            if (now_size, cols, rows) != (size, *(room or (0, 0))):
                size, room, last = now_size, (cols, rows), []
                ops = load(canvas)
                turns, *_, prs = fold(ops)
                turns = turns_of(ops, turns)
                drawings, logs = pages_of(turns, cols, rows), logs_of(turns)
            name = lambda p: (p[0]["n"] if p[0] else 0, p[1])
            step, typed, wheel, up_down = keys_of(fd) if saved else (0, b"", False, False)
            toggled = bool(turns) and (b"t" in typed or reading and turns[-1]["n"] != opened)  # a new prompt closes them too
            if toggled:
                n = at_turn if b"t" in typed else turns[-1]["n"]
                reading, skip, opened = not reading, 0, turns[-1]["n"]
                upto = [p for p in (logs if reading else drawings) if p[0]["n"] <= n] or (logs if reading else drawings)
                here = None if upto[-1][0] is turns[-1] else ((upto[-1][0]["n"], 0), None)  # the same turn, or the nearest one before it
            pages = logs if reading else drawings
            home = newest(pages)
            mark = (name(pages[home])[0], drawn(pages[home]))
            if here and here[1] and here[1] != mark:
                here = None  # it was another page of the last turn, and there is something new
            at = next((i for i, p in enumerate(pages) if here and name(p) == here[0]), home)  # here None: follow the newest
            if reading and up_down:  # there up and down go through the calls, left and right through the turns
                skip, step = skip + step, 0
            if step and (not wheel or now - turned > 0.25):  # one flick of the wheel turns one page
                at, turned, skip = max(0, min(len(pages) - 1, at + step)), now, 0
            elif wheel and step:
                turned = max(turned, now - 0.1)
            at = 0 if b"g" in typed else home if b"G" in typed else at
            page, live = pages[at], pages[at][0] is pages[-1][0]
            here = None if at == home else (name(page), mark if live else None)
            at_turn = page[0]["n"] if page[0] else 0
            speed += ((FAST if busy_turn(pages) else SLOW) - speed) * min(1, (now - before) * 2)  # glides from one to the other
            phase, before = phase + (now - before) * speed, now
            frame = int(now * 10)
            want = (cols, rows, name(page) if page[3] else "globe", tuple((p.get("num"), p.get("t"), a) for p, a, _ in page[3]))
            fresh = grid(page, frame, cols, rows, live) if page[3] else None
            if b"r" in typed and fresh:
                stage, key = Stage(), None  # form this page out of the globe again
            # the turn's tool calls: under the lantern while it works, or the last one alone below its drawings if there is room
            turn, radius, dt = page[0], min(cols * 2, rows * 4) * FULL / 4, 1 - math.exp(-6 * min(0.2, now - drew))
            drew, working = now, at == home and calls_stay(pages, now)
            fits, named = int(rows - 2 * radius - 5) // 2, len(named_of(turn)) if turn else 0
            skip = max(0, min(skip, named - fits)) if reading else 0
            failure, waits = moods(turn if live else None, now)
            if failed is None or failure != failed:
                mood = (RED, now, now + ALARM) if failure > now - 5 else mood
                failed = failure
            if waits and not (mood and mood[0] is AMBER and mood[2] is None):
                mood = (AMBER, now, None)
            elif not waits and mood and mood[2] is None:
                mood = (*mood[:2], now)
            alarm = bool(mood and mood[0] is RED and now < mood[2])
            talking = working and not reading and not fresh and named > 0
            above = radius * (1.5 if talking and len(moons_of(turn, now, cols, 1, 0)) > 4 else 1) + 2  # the lantern, and the moons over it
            big = staged(turn, now) if talking or fresh and working and not reading else None
            if big and fresh and max(y for y, _ in fresh) >= rows - 4 - stage_rows(big):
                big = None  # no room for the picture under the drawing: the call keeps its two lines
            extra = stage_rows(big) if big else 0
            said = max(1, min(SAID, int(rows - above - radius - 1 - extra) // 3))
            spare = rows - above - radius - 1 - 3 * said - extra  # rows left over; a picture taller than the pane's rest pushes the lantern up and out
            count = fits if reading else 0 if not named or not working else said if not fresh else int(max(y for y, _ in fresh) < rows - 4)
            hang = {} if not named or count < 1 else beads(turn, count, skip, now, cols, live) if reading else captions(turn, count, now, cols, big)
            shown_now = min(count, named - skip) if hang else 0
            goal = rows / 2 if fresh or not hang else (radius + max(0, rows - 2 * radius - 4 - 2 * shown_now) / 2 if reading else above + (max(0, spare) / 2 if spare > 0 or not big else spare))
            middle = goal if middle is None else middle + (goal - middle) * dt
            under = rows - 2 - extra if fresh else middle + radius + (3 if reading else 2)
            top = under if not calls.cells and not calls.flights else top + (under - top) * (dt if fresh else 1)
            near += (talking - near) * min(1, dt * 0.7)
            if talking and near > 0.8:
                for x, y, to, tone, *_ in moons_of(turn, now, cols, radius * 4, 0):
                    put(hang, round(middle + y / 4 + 2.6) - round(top), max(0, min(cols - wid(to), int(cols / 2 + x / 2 - wid(to) / 2))), T.c(tone, to), (("moon", to), "name"))
            tint = mood and (mood[0], (now - mood[1]) / 0.6, (now - mood[2]) / 0.9 if mood[2] and now > mood[2] else 0)
            ball = globe(phase, cols, rows, middle, tint) if not fresh or want != key or stage.flights else []  # not needed behind a drawing
            sparks = orbit(turn, phase, now, cols, middle, radius * 4, near) if turn and near > 0.05 and not reading else []
            if reading and hang:
                sparks = string(shown_now * 2 - 1, phase, cols, middle, radius * 4, round(top), alarm)
            state = (turn["n"], skip, reading, near > 0.8, tuple((i, T.state_of(c, turn, live), str(c["note"]), str(c.get("wait"))) for i, c in named_of(turn)[skip:skip + count]), bool(extra)) if hang else ()
            scrolled = bool(state and hung and hung[0] and state[0] == hung[0][0] and state[1] != hung[0][1])
            if (state, bool(fresh)) != hung:
                lift = round(top) * 4
                spring = [(x, y - lift, col, None, None) for x, y, col in random.sample(ball, 300)] if ball else [(random.random() * cols * 2, 12, 240, None, None) for _ in range(200)]
                calls.go(hang, now, [], 0.15 if scrolled else 0.45, 0, spring)
                hung = (state, bool(fresh))
            calls.cells = hang
            if want != key:
                way = step or (-1 if b"g" in typed else 1 if b"G" in typed else 0)
                again = fresh and key and want[:3] == key[:3]  # the same page, with a drawing changed or added
                stage.go(fresh, now, ball, TURN if way else 0.45 if toggled else 0.6 if again else 1, way) if not (key is None and fresh is None) else None
                key = want
            stage.cells = fresh  # connections shimmer and parts pulse on, in the same cells
            shown = stage.paint(now, ball, cols, rows, calls, round(top), sparks) + ["", *bar, footer(page, at, len(pages), not live and busy_turn(pages), cols, (skip + 1, min(named, skip + count), named) if reading else None)]
            sys.stdout.write(E + "?2026h" + "".join(f"{E}{i + 1};1H{r}{E}K" for i, r in enumerate(shown) if i >= len(last) or last[i] != r) + E + "?2026l")
            sys.stdout.flush()
            last = shown
            if now - checked > 1:
                checked, leave = now, T.newer_code(canvas, born, os.path.abspath(__file__))
            if b"m" in typed:
                leave = os.path.join(os.path.dirname(os.path.abspath(__file__)), "terminal.py")
            due = max(due + 1 / FPS, time.time())  # an even beat, whatever a frame took
            select.select([fd] if saved else [], [], [], max(0, due - time.time()))  # a key ends it early
    except KeyboardInterrupt:
        pass
    finally:
        if saved:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        sys.stdout.write(E + "?1006l" + E + "?1000l" + E + "?7h" + E + "?25h" + E + "?1049l")
        sys.stdout.flush()
    if leave:
        os.execv(sys.executable, [sys.executable, leave] + sys.argv[1:])


def calls_stay(pages, now):
    # the last turn's calls, while it runs and long enough after it to read them; without a drawing they are what the page holds,
    # and stay until the next prompt, which is a new turn
    turn = pages[-1][0]
    return busy_turn(pages) or bool(turn) and (not turn["pictures"] or now - turn["end"] < GRACE)


def busy_turn(pages):
    return bool(pages[-1][0]) and pages[-1][0]["end"] is None


def selftest():
    plain = lambda rows: [re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r) for r in rows]
    pic = lambda n, art: {"op": "picture", "n": n, "num": n, "title": f"t{n}", "art": art, "t": 1}
    ops = [{"op": "turn", "n": 1, "t": 0}, pic(1, ["<blue>╭──╮</blue>", "│ab│ 🚀", "╰──╯"]), {"op": "turn", "n": 2, "t": 1}, pic(2, ["<on-green> x </on-green> ━━▶ y"] * 8), {"op": "turn", "n": 3, "t": 2}]
    pages = pages_of(turns_of(ops), 60, 20)
    assert [len(p[3]) for p in pages] == [1, 1, 0]  # a page per turn, and the globe while the third has nothing
    assert len(pages_of(turns_of(ops), 60, 5)) == 4  # nine rows do not fit in five: two parts
    paints, T.art_rows = T.art_rows, None
    try:
        assert [p[3][0][1:] for p in pages_of(turns_of(ops), 60, 20)[:2]] == [(0, 4), (0, 9)]  # how high a drawing is takes no painting
    finally:
        T.art_rows = paints
    done = pages_of(turns_of(ops + [{"op": "end", "n": 3, "t": 3}]), 60, 20)
    drew = pages_of(turns_of(ops + [pic(3, ["x"]), {"op": "end", "n": 3, "t": 3}]), 60, 20)
    assert calls_stay(pages, 99) and calls_stay(drew, 3 + GRACE - 1) and not calls_stay(drew, 3 + GRACE)  # time to read the last calls
    assert calls_stay(done, 9999)  # nothing was drawn: they stay
    assert calls_stay(done, 1) and not calls_stay([(None, 0, 1, [])], 1)
    assert busy_turn(pages) and not busy_turn(done)  # an open turn is fast, an ended one slow
    ball, st, now = globe(1, 60, 20), Stage(), 100.0
    for p in (0, 3.3, 9.1):
        assert len(globe(p, 83, 43)) == COUNT and all(0 <= x < 166 and 0 <= y < 172 for x, y, _ in globe(p, 83, 43))
    still = {}
    for i in (0, 1):
        g = grid(pages[i], 0, 60, 20, False)
        s = Stage(); s.cells = g
        still[i] = plain(s.paint(now, ball, 60, 20))
    assert any("│ab│ 🚀" in r for r in still[0])
    # an icon made of a character and an emoji mark takes two columns: one that glides a column on is not painted beside itself
    icons = ("🖥️ Shell", "☁️ AWS", "📄 file", "é x")
    assert [c[-1][0] + c[-1][3] for c in map(cells_of, icons)] == [wid(i) for i in icons]
    there, here = {}, {}
    put(there, 0, 11, icons[0], ("a",)), put(here, 0, 10, icons[0], ("a",))
    s = Stage(); s.cells = {**there, (0, 10): here[0, 10]}
    row = plain(s.paint(now, [], 40, 1))[0]
    assert wid(row) == 40 and row.count("🖥") == 1, row
    for i in (0, 1, 0, None, 1):  # globe to page, page to page, back, to the globe, and out again
        g = grid(pages[i], 0, 60, 20, False) if i is not None else None
        st.go(g, now, ball)
        for k in range(60):
            rows = plain(st.paint(now + k * 0.04, ball, 60, 20))
            assert all(wid(r) == 60 for r in rows)
        now += 60 * 0.04
        assert not st.flights and (rows == still[i] if i is not None else rows != still[0])  # it lands on exactly the page
    st.go(grid(pages[0], 0, 60, 20, False), now, ball)
    st.go(grid(pages[1], 0, 60, 20, False), now + 0.5, ball)  # turned again in mid-flight
    assert plain(st.paint(now + 5, ball, 60, 20)) == still[1]
    st.go(grid(pages[0], 0, 60, 20, False), now + 5, ball, TURN, -1)
    assert 0.35 < st.end <= 0.4 and plain(st.paint(now + 5.4, ball, 60, 20)) == still[0]  # a turned page lands quickly
    state = lambda mark: grid(pages_of(turns_of([ops[0], pic(1, ["│ box │ ━━▶", mark])]), 60, 20)[0], 0, 60, 20, False)
    st.go(state("<grey>○ part</grey>"), now + 20, ball)
    st.paint(now + 30, ball, 60, 20)
    st.go(state("<green>✔ part</green>"), now + 30, ball, 0.6)
    half = re.sub("[\u2800-\u28ff]", " ", "".join(plain(st.paint(now + 30.4, ball, 60, 20))))
    assert "│ box │ ━━▶" in half and "✔ part" not in half  # only the part that changed is in the air
    assert "✔ part" in "".join(plain(st.paint(now + 32, ball, 60, 20)))
    call = lambda i, **more: [{"op": "call", "id": i, "t": 1}, {"op": "draw", "id": i, "to": f"⚙️ Tool {i}", "color": "blue", "label": f"Doing thing {i}"}] + ([{"op": "done", "id": i, "t": 2, **more}] if more else [])
    work = [ops[0], *call(1, ok=True), {"op": "note", "id": 1, "text": "went well"}, *call(2, ok=False), {"op": "note", "id": 2, "text": "it broke"}, *call(3)]
    turn = turns_of(work)[0]
    log, up = Stage(), now + 30
    log.cells = {}
    log.go(captions(turn, SAID, 5, 80), up, [], 0.45, 0, [(60, -20, 80, None, None)] * 50)
    text = lambda t, stage, top: "\n".join(re.sub("[\u2800-\u28ff]", " ", r) for r in plain(Stage().paint(t, [], 80, 24, stage, top)))
    said = text(up + 3, log, 4)
    assert said.index("Doing thing 3") < said.index("Doing thing 2") < said.index("✖ it broke") < said.index("Doing thing 1") and f"⚙️ Tool 3   {T.SPIN[1]} 4.0s" in said, said
    assert outcome(turn["calls"][2], turn, True, 5)[2] == 221 and outcome(turn["calls"][0], turn, True, 5) == ("ok", "✔ went well", 114)  # yellow while it runs, green with its result
    ended = turns_of(work + [{"op": "done", "id": 3, "t": 3, "ok": True}])[0]
    log.go(captions(ended, 3, 5, 80), up + 3.5, [], 0.45, 0, [])
    assert "Doing thing 3" in text(up + 3.7, log, 4) and "✔" not in text(up + 3.55, log, 4).split("Doing thing 2")[0]  # its words stay, its outcome forms
    log.go({}, up + 5, [], 0.45, 0, [])
    assert not text(up + 9, log, 4).strip()  # gone when the turn is over
    log.go(beads(turn, 2, 1, 5, 80, True), up + 10, [], 0.45, 0, [(60, -20, 80, None, None)])
    said = text(up + 13, log, 4)  # to read through: every call in full, from the second newest on
    assert "Doing thing 3" not in said and all(w in said for w in ("●  Doing thing 2", "⚙️ Tool 2   ✖ it broke", "●  Doing thing 1", "⚙️ Tool 1   ✔ went well"))
    assert [p[0]["n"] for p in logs_of(turns_of(work + [ops[2], ops[4]]))] == [1, 3]  # a turn without calls is left out, the last one is there
    lit = lambda t: sum(c in (75, 203, 120) for *_, c in orbit(turn, t, t, 80, 12, 30, 1))
    assert lit(4) > lit(60) > 0  # the third call still runs; the answers of the first two have long arrived
    # a call that took no time, named two seconds after it: its work is still seen going out, and its answer coming back
    quick = lambda ok, *more: turns_of([ops[0], {"op": "call", "id": 1, "t": 1}, {"op": "done", "id": 1, "t": 1, "ok": ok}, {"op": "draw", "id": 1, "to": "x", "color": "blue", "label": "a", "t": 3}, *more])[0]
    beam = lambda turn, t: {c for *_, c in orbit(turn, t, t, 80, 12, 30, 1)[len(BALL):]}
    assert [beam(quick(True), t) for t in (3.1, 4.4, 4.6, 9.4, 60)] == [{75}, {75}, {120}, {120}, {75}]  # and it stays connected while the agent works on
    assert beam(quick(True, {"op": "end", "n": 1, "t": 4}), 9.6) == set()  # until the turn is over
    assert beam(quick(True, {"op": "call", "id": 2, "t": 3}, {"op": "draw", "id": 2, "to": "y", "color": "pink", "label": "b", "t": 3}), 60) == {211, 237}  # or the next call has its name: then that one is
    assert beam(quick(False), 4.4) == {75} and beam(quick(False), 4.6) == {203}
    burst = turns_of([ops[0]] + [{"op": "call", "id": i, "t": i} for i in (1, 2, 3)] + [{"op": "done", "id": i, "t": i, "ok": True} for i in (1, 2, 3)] + [{"op": "draw", "id": i, "to": f"s{i}", "color": "blue", "label": "a", "t": i} for i in (1, 2, 3)])[0]
    joined = lambda t: (len(orbit(burst, t, t, 80, 12, 30, 1)) - 3 * len(BALL)) / 46
    assert [joined(t) for t in (3.5, 6, 60)] == [3, 3, 1]  # calls in a quick row are all joined at once, and at last only the newest
    again = quick(False, {"op": "call", "id": 2, "t": 3}, {"op": "draw", "id": 2, "to": "x", "color": "blue", "label": "b", "t": 3})
    assert beam(again, 4.6) == {203} and beam(again, 6.6) == {75}  # the next call to that system waits until the failure was seen
    assert len(moons_of(turn, 5, 80, 30, 0)) == 3 and string(5, 1, 80, 12, 30, 24, False)
    assert moods(turn, 5) == (2, 0) and moods(turns_of(work + [{"op": "wait", "id": 3, "t": 4}])[0], 5) == (2, 4)
    reds = lambda mood: sum(c in RED for *_, c in globe(1, 60, 20, 8, mood))
    assert reds(None) == 0 and 0 < reds((RED, 0.5, 0)) < COUNT == reds((RED, 9, 0)) and reds((RED, 9, 9)) == 0  # comes in, fills it, and leaves
    ops = [ops[0], pic(1, ["│ box │ ━━▶", "<grey>○ part</grey>"]), ops[2], {**pic(1, ["│ box │ ━━▶", "<green>✔ part</green>"]), "n": 2, "t": 5}, pic(2, ["new one"] * 6)]
    first, second = pages_of(turns_of(ops), 60, 20)
    assert "○" in first[3][0][0]["art"][1] and [p["num"] for p, *_ in second[3]] == [1, 2] and "✔" in second[3][0][0]["art"][1]  # a copy moved on
    small = pages_of(turns_of(ops), 60, 8)
    assert len(small) == 3 and newest(small) == 1  # its last turn has two pages, and drawing 1 was sent last
    st, now = Stage(), now + 40
    st.go(grid(first, 0, 60, 20, False), now, ball)
    a = plain(st.paint(now + 9, ball, 60, 20))
    st.go(grid(second, 0, 60, 20, False), now + 9, ball, TURN, 1)
    b, c = plain(st.paint(now + 9.17, ball, 60, 20)), plain(st.paint(now + 9.5, ball, 60, 20))
    row = lambda rows: next(i for i, r in enumerate(rows) if "│ box │ ━━▶" in re.sub("[\u2800-\u28ff]", " ", r))  # sparks may cross its gaps
    assert row(a) > row(b) > row(c)  # the drawing on both pages glides there in one piece
    # the loop itself, in a terminal of its own, with keys pressed
    import fcntl, json, pty, struct, tempfile
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "s.canvas"), "w") as f:
            f.writelines(json.dumps(o) + "\n" for o in work[:4] + [{**ops[1], "t": 1}, {"op": "end", "n": 1, "t": 3}, {"op": "turn", "n": 2, "t": time.time()}, {"op": "call", "id": 8, "t": time.time()}, {"op": "draw", "id": 8, "to": "moon rises", "label": "x"}, *[{**o, "t": time.time()} for i in (5, 6, 7, 9) for o in call(i)]])
        pid, fd = pty.fork()
        if not pid:
            os.environ.pop("HERDR_PANE_ID", None)
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), "view", os.path.join(d, "s.canvas")])
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 80, 0, 0))

        def until(words, key=b""):
            os.write(fd, key)
            raw, got, end = b"", "", time.time() + 6
            while words not in got and time.time() < end:
                if select.select([fd], [], [], 0.1)[0]:
                    raw += os.read(fd, 1 << 16)
                    got = re.sub("[\u2800-\u28ff]", " ", re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw.decode("utf-8", "ignore")))
            assert words in got, (words, got[-600:])
        try:
            until("Doing thing 9"), until("moon rises")  # the running turn: its caption, and its system beside the lantern
            until("calls 1-5 of 5", b"t"), until("Doing thing 1", b"\x1b[D"), until("│ box │", b"t"), until("m: pages", b"m"), until("t calls", b"m")
            until("│ box │", b"g"), until("Doing thing 9", b"G")
            tall = lambda n: append(os.path.join(d, "s.canvas"), {**pic(n, [f"drawing-{n}"] * 25), "n": 2, "t": time.time()})
            tall(11), until("drawing-11"), tall(12), until("drawing-12")  # each has a page to itself, and the newest is followed
            until("drawing-11", b"\x1b[D"), tall(13), until("drawing-13")  # also from an older page of the running turn
        finally:
            os.kill(pid, signal.SIGKILL), os.waitpid(pid, 0), os.close(fd)  # not SIGTERM: it would wait for its last output to be read
    assert filled("<fill done/of>████</fill> <show now>……</show> <step 2>b</step> <step 3>c</step>", {"done": "1", "of": "2", "now": "✔"}) == "██<#444444>██</#444444> ✔  <working>b</working> <grey>c</grey>"
    assert filled("<fill done/of>██</fill><show x>·</show><step 1>a</step>", {}) == "<#444444>██</#444444>·<working>a</working>"  # before the command says anything
    busy = lambda t, **more: {"n": 1, "end": None, "calls": [{"t": t, "end": None, "ok": None, "note": None, "draw": {"to": "x", "label": "y"}, "art": None, "vals": {}, "past": {}, "lines": [], **more}]}
    assert filled("<tint s><grey>● a</grey></tint> <tint t>b</tint> <pick x>▁▄█</pick><pick n/of>○◑●</pick> <show m>……………</show>|", {"s": "red", "t": "nonsense", "x": "0.5", "n": "2", "of": "2", "m": "<green>✔ ok</green>"}) == "<red>● a</red> b ▄● <green>✔ ok</green> |"
    assert filled("<trend ms>┄┄┄┄</trend>", {}, {"ms": [1.0, 4.0, 2.0]}) == "▃█▅┄" and filled("<trend ms>┄┄</trend>", {}, {"ms": [9.0, 1.0, 4.0, 2.0]}) == "█▅"  # scaled to the tallest value it shows and filled("<trend ms>┄┄</trend>", {}) == "┄┄"
    assert staged(busy(0, art=["a"]), 1) and staged(busy(0, lines=["a"]), LONG) and not staged(busy(0, lines=["a"]), 1) and not staged(busy(0), 99)  # at once with a picture, later with lines, never silent
    assert not staged(busy(0, art=["a"], wait=1), 1) and stage_rows(busy(0, art=["a", "b"])["calls"][0]) == 2 and stage_rows(busy(0, lines=["a"])["calls"][0]) == 4  # and not while the human is asked
    shown = {}
    panel(shown, 0, busy(0, lines=["step 1 of 4", "step 2 of 4"])["calls"][0], 0, 80, 39, (1, 0))
    assert "".join(ch for _, (ch, *_) in sorted(shown.items())).replace("█", "").replace("░", "") == "2of4step1of4step2of4"  # a count of its own steps becomes a bar
    print("ok")


if __name__ == "__main__":
    if sys.argv[1:2] == ["live"] and len(sys.argv) > 2:
        T.live(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None, paint_loop)
    elif sys.argv[1:2] == ["view"] and len(sys.argv) > 2:
        T.view(sys.argv[2], paint_loop)
    elif sys.argv[1:] == ["selftest"]:
        selftest()
    else:
        sys.exit(__doc__)
