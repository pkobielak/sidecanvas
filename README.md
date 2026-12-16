<div align="center">

# sidecanvas

**A canvas beside every Claude Code or Codex session, where the agent draws its answers.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3](https://img.shields.io/badge/python-3-blue.svg)
![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-orange.svg)

[Install](#install) · [Use](#use) · [How it works](#how-it-works) · [What it does on your machine](#what-it-does-on-your-machine)

</div>

![A Claude Code session in herdr with the sidecanvas pane beside it: named tool calls, a flow, bars, a timeline and a live build](demo.png)

sidecanvas opens a pane next to each Claude Code or Codex session in [herdr](https://herdr.dev). The canvas holds the slides; the chat is the narration.

## Features

- **Drawn answers.** Amounts, timelines, comparisons, architectures and plans go on the canvas as coloured, animated text art. The chat points at each drawing by number and does not repeat it.
- **Live builds.** For longer work Claude draws the parts first, then redraws them as each one goes from waiting to in progress to built.
- **Named tool calls.** Each tool call shows as one short line: what it does and how it ended.
- **Pull requests in view.** A pull request opened in the session is pinned to a bar with its status and checks.

## Install

You need [herdr](https://herdr.dev), `python3` and the `claude` command on your PATH. The `gh` command is optional and feeds the pull request bar.

```
claude plugin install sidecanvas --marketplace pkobielak/sidecanvas
```

Start a new Claude Code session inside herdr. The canvas opens to its right.

### Codex

You need the `codex` command (tested with 0.177) in place of `claude`.

```
codex plugin marketplace add pkobielak/sidecanvas
codex plugin add sidecanvas@sidecanvas
```

Start `codex` inside herdr. Codex asks you to review the plugin's hooks: trust the ones whose source is `sidecanvas@sidecanvas`. It asks again after every update of the plugin, because it ties its trust to the plugin's contents. The canvas opens with your first prompt.

### Amp (proof of concept)

In [Amp](https://ampcode.com)'s web app the canvas is a page in the thread's Portal tab. Amp loads the plugin from `.amp/plugins/` when a thread runs on this repository; it is not yet packaged for other projects. It shows drawings only: no named tool calls and no on/off switch.

## Use

| Do this | To |
|---|---|
| `/sidecanvas:canvas off` (Codex: the message `canvas off`) | close the pane and get complete text answers |
| `/sidecanvas:canvas on` (Codex: the message `canvas on`) | bring the pane back, with earlier drawings kept |
| mouse wheel, `↑` `↓`, `PgUp` `PgDn`, `g` `G` | scroll the canvas |

**Update:** every push to this repository is a new version. Restart open sessions after an update; a session that was open during it may lose its canvas until then.

```
claude plugin update sidecanvas@sidecanvas
```

Or turn on auto-update once: `/plugin`, then Marketplaces, then `sidecanvas`. An open canvas switches to the new version by itself.

**Remove:**

```
claude plugin uninstall sidecanvas@sidecanvas
```

## How it works

Python standard library only; the Amp adapter is TypeScript, as Amp requires.

| Part | Role |
|---|---|
| `core/` | the canvas itself: the drawing rules, the checks a drawing must pass, when the model is sent back, a session's files. It knows no harness and no screen |
| `viewers/` | what shows a session's canvas: `terminal.py` paints it in a pane and names tool calls, `herdr.py` opens and finds that pane, `web.html` is the page for Amp |
| `adapters/` | one folder per harness with its screen: `claude-code`, `codex`, `amp`. An adapter translates its harness's events into the core's messages and the answers back |
| `canvas.py` | the command line over `core/` |

An adapter and the core exchange six messages (`rules`, `screen`, `prompt`, `draw`, `tool`, `turn-end`) and nothing else. The contract is written at the top of [`core/protocol.py`](core/protocol.py). To add a harness, add a folder to `adapters/`.

Run `tests/run` after a change. It runs every part's self-check and replays one scripted session (`tests/session.json`) through each adapter, which must translate it into the same messages.

By hand, inside the session's herdr pane:

| Command | Does |
|---|---|
| `python3 viewers/terminal.py view <session>.canvas` | shows an old session's canvas |
| `python3 viewers/herdr.py pr <url>` | puts a pull request on the bottom bar |

## What it does on your machine

- **Records your sessions locally.** Prompts, tool calls and turn ends go to files next to each session's transcript (`<session>.canvas-events`, `<session>.canvas`); in Amp, to the plugin's cache folder.
- **Runs a worker that names tool calls.** Beside Claude Code the pane runs `claude -p` with the Haiku model; beside Codex it keeps one `codex app-server` thread with `gpt-6-luna` at medium effort. Clipped tool inputs and results are sent to it, which counts against your Claude or Codex usage. Set `CANVAS_MODEL` (Claude Code) or `CANVAS_CODEX_MODEL` (Codex) to use another model.
- **Asks herdr which pane a Codex session is in.** Codex runs hooks from a background process that does not know its pane, so the plugin looks for the Codex pane in the session's folder that shows the prompt just sent.
- **Asks GitHub.** With `gh` installed, the pane checks once a minute the status of pull requests opened in the session.
- **Approves its own draw tool.** A hook approves the plugin's `draw` tool, which only writes to the session's canvas file, so you are not asked on every drawing.
- **Adds context.** The drawing rules are added to each session once (roughly 1,700 tokens), plus one short line per prompt.

Nothing else leaves your machine.

## License

[MIT](LICENSE)
