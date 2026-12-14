<div align="center">

# sidecanvas

**A canvas beside every Claude Code or Codex session, where the agent draws its answers.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3](https://img.shields.io/badge/python-3-blue.svg)
![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-orange.svg)

[Install](#install) · [Use](#use) · [How it works](#how-it-works) · [What it does on your machine](#what-it-does-on-your-machine)

</div>

```
 23  Canvas now runs from plugin                                  build

                ╭─────────╮      ╭───────────╮      ╭──────────╮
 1 this session │ ✔ hooks │━━━━━▶│ ✔ draw    │━━━━━▶│ ✔ pane   │
                ╰─────────╯      ╰───────────╯      ╰──────────╯

 search  ████████████████ 797        ●━━━━━●━━━━━◐┄┄┄┄┄○
 listing ████████ 415                plan  build test  ship
```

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

## Use

| Do this | To |
|---|---|
| `/sidecanvas:canvas off` (Codex: the message `canvas off`) | close the pane and get complete text answers |
| `/sidecanvas:canvas on` (Codex: the message `canvas on`) | bring the pane back, with earlier drawings kept |
| mouse wheel, `↑` `↓`, `PgUp` `PgDn`, `g` `G` | scroll the canvas |

**Update:** every push to this repository is a new version.

```
claude plugin update sidecanvas@sidecanvas
```

Or turn on auto-update once: `/plugin`, then Marketplaces, then `sidecanvas`. An open canvas switches to the new version by itself.

**Remove:**

```
claude plugin uninstall sidecanvas@sidecanvas
```

## How it works

One file, `canvas.py`, Python standard library only.

| Part | Role |
|---|---|
| `hook` | records session events; opens the pane when a session starts |
| `instruct`, `width`, `nudge`, `gate` | give the model the drawing rules and the pane's width, and send it back when a drawing is missing or out of date |
| `mcp` | serves the `draw` tool |
| `live` | runs in the pane: names tool calls and paints the canvas |

Run `python3 canvas.py selftest` after changing it.

## What it does on your machine

- **Records your sessions locally.** Prompts, tool calls and turn ends go to files next to each session's transcript (`<session>.canvas-events`, `<session>.canvas`).
- **Runs a worker that names tool calls.** Beside Claude Code the pane runs `claude -p` with the Haiku model; beside Codex it keeps one `codex app-server` thread with `gpt-6-luna` at medium effort. Clipped tool inputs and results are sent to it, which counts against your Claude or Codex usage. Set `CANVAS_MODEL` (Claude Code) or `CANVAS_CODEX_MODEL` (Codex) to use another model.
- **Asks herdr which pane a Codex session is in.** Codex runs hooks from a background process that does not know its pane, so the plugin looks for the Codex pane in the session's folder that shows the prompt just sent.
- **Asks GitHub.** With `gh` installed, the pane checks once a minute the status of pull requests opened in the session.
- **Approves its own draw tool.** A hook approves the plugin's `draw` tool, which only writes to the session's canvas file, so you are not asked on every drawing.
- **Adds context.** The drawing rules are added to each session once (roughly 1,700 tokens), plus one short line per prompt.

Nothing else leaves your machine.

## License

[MIT](LICENSE)
