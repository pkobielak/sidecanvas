#!/usr/bin/env python3
"""sidecanvas: a canvas beside a coding agent's session, where the agent presents its answers as drawings.

  canvas.py <message>    one message of the contract: a JSON object on stdin, the answer on stdout
  canvas.py selftest     check the core

The contract (rules, screen, prompt, draw, tool, turn-end) is written at the top of core/protocol.py.

  core/       the canvas itself; knows no harness and no screen
  viewers/    what shows a session's canvas: a terminal pane (with herdr), a web page
  adapters/   one folder per harness with its screen: claude-code, codex, amp, opencode
  tests/      one scripted session every adapter must translate the same way; tests/run checks everything
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import protocol

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd in protocol.MESSAGES:
        try:
            msg = json.load(sys.stdin)
        except ValueError:
            msg = {}
        print(json.dumps(protocol.handle(cmd, msg)))
    elif cmd == "selftest":
        protocol.selftest()
    else:
        sys.exit(__doc__)
