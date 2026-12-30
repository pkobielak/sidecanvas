"""A session's files. The core writes them, the viewers read them (a viewer runs core/rows.py, which writes the named rows).

For a session named S in folder D (both come with every message):
  D/S.canvas          what a viewer shows: one JSON object per line, append-only (public, see core/protocol.py)
  D/S.canvas-events   what happened in the session: prompts, tool calls, turn ends; core/rows.py names rows from it
  D/S.canvas.screen   what the session's screen last said about itself: up or not, its width, the process that shows it
  D/S.canvas.queued   prompts that wait for the running turn to end; gone when there are none
  D/S.canvas.viewer   where the terminal viewer's code is now (viewers/herdr.py writes it, the viewer follows it)
"""
import json, os, re, tempfile, time, traceback

PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")


def clip(o, n=400):
    if isinstance(o, str):
        return o if len(o) <= n else o[:n] + "…"
    if isinstance(o, dict):
        return {k: clip(v, n) for k, v in list(o.items())[:30]}
    if isinstance(o, list):
        return [clip(v, n) for v in o[:20]]
    return o


def append(path, *objs):
    # one write() per call, so lines from concurrent hook processes never interleave
    data = "".join(json.dumps(o, ensure_ascii=False) + "\n" for o in objs).encode(errors="replace")  # half an emoji becomes "?"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)  # the first session in a folder starts before its harness creates that folder
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def load(path):
    ops = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    ops.append(json.loads(line))
                except ValueError:
                    pass  # half-written last line; picked up on the next reload
    except OSError:
        pass
    return ops


def canvas_of(msg):
    # the session's canvas file; every other file of the session is this path plus an ending
    return os.path.join(str(msg["dir"]), re.sub(r"[^\w.-]", "", str(msg["session"]))) + ".canvas"


def live_of(canvas):
    # the file a running command appends its progress values to. In /tmp, because every harness lets its commands write there;
    # the folder is ours alone
    return os.path.join("/tmp", f"sidecanvas-{os.getuid()}", os.path.basename(canvas)[:-len(".canvas")])


def screen(canvas):
    # None: no screen was ever opened for this session. Otherwise {"up", "cols"}: cols is the room a drawing has.
    try:
        rec = json.load(open(canvas + ".screen"))
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    if rec.get("up") and rec.get("pid"):
        try:
            os.kill(int(rec["pid"]), 0)  # shortcut: trusts the pid, a recycled pid would fool it; use a lock file if that ever bites
        except ProcessLookupError:
            rec["up"] = False  # the process that showed it is gone
        except (OSError, ValueError, TypeError):
            pass  # it is there but not ours to signal, or no number: take the record's word
    return rec


def set_screen(canvas, up, cols=None, pid=None):
    os.makedirs(os.path.dirname(canvas) or ".", exist_ok=True)
    with open(canvas + ".screen.tmp", "w") as f:
        json.dump({"up": bool(up), "cols": cols, "pid": pid}, f)
    os.replace(canvas + ".screen.tmp", canvas + ".screen")  # a reader never sees half a record


def private(name):
    # a small file outside the session's folder. On Linux everybody shares the temp folder and could put a file of this name
    # there first, so where that folder is not ours the file goes to our home.
    folder = tempfile.gettempdir()
    if os.stat(folder).st_uid != os.getuid():
        folder = os.path.join(os.path.expanduser("~"), ".cache", "sidecanvas")
        os.makedirs(folder, 0o700, exist_ok=True)
    return os.path.join(folder, name)


def log_error():
    # the canvas must never disturb a session; leave a trace instead
    with open(private("sidecanvas.log"), "a") as log:
        log.write(time.strftime("%F %T ") + traceback.format_exc() + "\n")
