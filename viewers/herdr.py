#!/usr/bin/env python3
"""herdr panes for the terminal viewer: open one beside an agent's pane, find it again, close it.

Used by the adapters whose screen is a herdr pane. What they need to know about a pane is kept in one small file per
agent pane (which session's canvas it shows, the viewer's pane, whether the human switched the canvas off).

  herdr.py pr <url>    put a pull request on the bottom bar of this pane's canvas by hand
"""
import json, os, shlex, socket, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core.rules import canvas_line
from core.store import PR_URL, append, screen, set_screen

VIEWER = os.path.join(ROOT, "viewers", "pages.py")


def herdr(*args):
    r = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=5)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {}


def own_pane():
    # the herdr pane this process runs in, for a harness whose hooks inherit herdr's variables
    return os.environ.get("HERDR_PANE_ID") if os.environ.get("HERDR_ENV") == "1" else None


def agent_panes(agent, cwd):
    # the panes of one kind of agent in a folder
    try:
        panes = herdr("pane", "list").get("result", {}).get("panes", [])
    except (OSError, subprocess.SubprocessError):  # no herdr here
        return []
    return [p["pane_id"] for p in panes if cwd and p.get("agent") == agent and os.path.realpath(p.get("cwd") or "") == os.path.realpath(cwd)]


def pane_shows(pane, text):
    return text in subprocess.run(["herdr", "pane", "read", pane, "--source", "recent-unwrapped", "--lines", "80", "--format", "text"], capture_output=True, text=True, timeout=5).stdout


def on_screen():
    # is the human looking at the tab this pane is in? Yes wherever that cannot be told: a canvas must never freeze in sight.
    # Asked several times a second by every open canvas, so over herdr's socket (0.1 ms), not with its command.
    def ask(method, **params):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(0.5)
            s.connect(os.environ["HERDR_SOCKET_PATH"])
            s.sendall((json.dumps({"id": "sidecanvas", "method": method, "params": params}) + "\n").encode())
            return json.loads(s.makefile().readline())["result"]
    try:
        tab = ask("pane.get", pane_id=os.environ["HERDR_PANE_ID"])["pane"]["tab_id"]  # a pane can move to another tab
        return ask("tab.get", tab_id=tab)["tab"]["focused"] is not False
    except (KeyError, OSError, TypeError, ValueError):
        return True


def state_path(pane):
    return os.path.join(tempfile.gettempdir(), "sidecanvas-" + (pane or "").replace(":", "-") + ".json")


def read_state(pane):
    try:
        return json.load(open(state_path(pane)))
    except (OSError, ValueError):
        return {}


def canvas_of(pane):
    # the canvas file of the session this agent pane shows now
    return read_state(pane).get("canvas") if pane else None


def up(canvas):
    return bool(canvas and (screen(canvas) or {}).get("up"))


def point(canvas):
    # tells a viewer left over from an older version of the plugin where the code is now; it restarts itself into it
    # (the file a pane of the old single-file canvas.py followed was <canvas>.code; that viewer must not follow this one)
    try:
        if open(canvas + ".viewer").read() == VIEWER:
            return
    except OSError:
        pass
    os.makedirs(os.path.dirname(canvas) or ".", exist_ok=True)
    with open(canvas + ".viewer", "w") as f:
        f.write(VIEWER)


def open_pane(pane, canvas, cwd, adapter):
    if not pane or up(canvas):
        return
    state = read_state(pane)
    if up(state.get("canvas")) and state.get("pane"):
        herdr("pane", "close", state["pane"])  # our own pane, still showing this agent pane's earlier session
    state.update(canvas=canvas, cwd=cwd, adapter=adapter)
    if screen(canvas) is None:
        set_screen(canvas, False)  # the session has a screen from here on; the viewer reports itself up once it runs
    if not state.get("off"):  # after "canvas off" we only remember the session, so "canvas on" can bring it back
        # never type into a reused shell (herdr may leave text at its prompt): always a fresh pane
        split = herdr("pane", "split", "--pane", pane, "--direction", "right", "--cwd", cwd, "--no-focus")
        state["pane"] = split.get("result", {}).get("pane", {}).get("pane_id")
        if state["pane"]:
            herdr("pane", "run", state["pane"], f"python3 {shlex.quote(VIEWER)} live {shlex.quote(canvas)} {shlex.quote(adapter)}")
    json.dump(state, open(state_path(pane), "w"))


def switch(pane, arg):
    # the human turned the canvas off or on; the answer is what the model is told
    state = read_state(pane)
    canvas = state.get("canvas")
    if arg == "off":
        if up(canvas) and state.get("pane"):
            herdr("pane", "close", state["pane"])
        state.update(off=True, pane=None)
        json.dump(state, open(state_path(pane), "w"))
        return "CANVAS off: the canvas pane is closed. Give complete text answers and do not draw."
    if arg == "on":
        state["off"] = False
        json.dump(state, open(state_path(pane), "w"))
        if not canvas:
            return "CANVAS: this session is not known to the canvas yet; it opens with the next new session."
        open_pane(pane, canvas, state.get("cwd") or os.getcwd(), state.get("adapter") or "")
        time.sleep(1.5)  # let the pane settle so the width is real
        return canvas_line((screen(canvas) or {}).get("cols"))
    return "CANVAS: nothing changed. Tell the human the command is /sidecanvas:canvas on or off in Claude Code, and the plain message canvas on or canvas off in Codex."


def selftest():
    import threading
    with tempfile.TemporaryDirectory() as d:
        old, tempfile.tempdir = tempfile.tempdir, d
        try:
            cv = os.path.join(d, "s.canvas")
            assert canvas_of(None) is None and canvas_of("w1:p1") is None and state_path("w1:p1").endswith("sidecanvas-w1-p1.json")
            json.dump({"canvas": cv, "pane": None}, open(state_path("w1:p1"), "w"))
            assert canvas_of("w1:p1") == cv and not up(cv)
            set_screen(cv, True, 96, os.getpid())
            assert up(cv)
            open_pane("w1:p1", cv, d, "x")  # a viewer is up: nothing to open, herdr is not called
            point(cv), point(cv)
            assert open(cv + ".viewer").read() == VIEWER and os.path.exists(VIEWER)
            assert switch("w1:p1", "sideways").startswith("CANVAS: nothing changed")
            assert switch("w1:p1", "off").startswith("CANVAS off") and read_state("w1:p1")["off"] is True  # no viewer pane of ours: herdr is not called
            assert switch("w9:p9", "on").startswith("CANVAS: this session is not known")
            # a stand-in for herdr's socket: the pane's tab is in sight, then it is not, then herdr is gone
            env, sock = dict(os.environ), socket.socket(socket.AF_UNIX)
            os.environ.update(HERDR_SOCKET_PATH=os.path.join(d, "s"), HERDR_PANE_ID="w1:p1")
            sock.bind(os.path.join(d, "s")), sock.listen(4)

            def answer(*focused):
                for f in focused:
                    for result in ({"pane": {"tab_id": "t"}}, {"tab": {"focused": f}}):
                        with sock.accept()[0] as c:
                            c.makefile().readline(), c.sendall((json.dumps({"result": result}) + "\n").encode())
            threading.Thread(target=answer, args=(True, False), daemon=True).start()
            assert on_screen() is True and on_screen() is False
            sock.close(), os.remove(os.path.join(d, "s"))
            assert on_screen() is True
            os.environ.clear(), os.environ.update(env)
        finally:
            tempfile.tempdir = old
    print("ok")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "pr":
        target = canvas_of(own_pane())
        ok = bool(target and PR_URL.fullmatch(sys.argv[2]))
        ok and append(target, {"op": "pr", "url": sys.argv[2], "t": time.time()})
        print("added to the canvas bar" if ok else "not added: need an open canvas and a link like https://github.com/owner/repo/pull/123")
    elif sys.argv[1:] == ["selftest"]:
        selftest()
    else:
        sys.exit(__doc__)
