# sidecanvas

A pane beside each Claude Code session in [herdr](https://herdr.dev), where Claude presents its answers as drawings. The canvas holds the slides; the chat is the narration.

- **Claude draws its answers.** Anything with shape (amounts, timelines, comparisons, architectures, plans) goes on the canvas as coloured text art, and the chat text points at it by number instead of repeating it.
- **Builds fill in live.** For longer work Claude draws the parts first and redraws them as each one goes from waiting to in progress to built.
- **Tool calls are named.** Each tool call appears as one short line saying what it does and how it ended.
- **Pull requests stay in view.** A pull request opened in the session is pinned to a bar at the bottom with its status and checks.

## Needs

- [herdr](https://herdr.dev) (the pane is a herdr split; outside herdr the plugin does nothing)
- `python3` on the PATH (standard library only)
- the `claude` command on the PATH (a small Haiku worker names the tool calls)
- optional: the `gh` command, signed in, for the pull request bar

## Install

At the prompt of a Claude Code session in a terminal:

```
/plugin install sidecanvas --marketplace pkobielak/sidecanvas
```

Answer `y` to add the marketplace, then choose a scope. From a shell:

```
claude plugin install sidecanvas --marketplace pkobielak/sidecanvas
```

Start a new Claude Code session inside herdr; the canvas opens to its right.

## Use

| Do this | To |
|---|---|
| `/sidecanvas:canvas off` | close the pane and get complete text answers (for example when reading on a phone) |
| `/sidecanvas:canvas on` | bring the pane back; earlier drawings are kept |
| mouse wheel, `↑` `↓`, `PgUp` `PgDn`, `g` `G` in the pane | scroll the canvas |

## Updates

Every push to this repository is a new version. To get it:

```
claude plugin update sidecanvas@sidecanvas
```

or turn on auto-update once: `/plugin`, then Marketplaces, then `sidecanvas`. Claude Code then updates the plugin by itself a few minutes into a session; the new version loads at the next launch or after `/reload-plugins`.

## Remove

```
claude plugin uninstall sidecanvas@sidecanvas
```

## What it does on your machine

- **Hooks.** It records each prompt, tool call and turn end of your sessions to a file next to the session's transcript (`<session>.canvas-events`), and paints from a second file (`<session>.canvas`). Nothing leaves your machine except what the next two points name.
- **A Haiku worker.** The pane runs `claude -p` with the Haiku model to name tool calls. Clipped tool inputs and results are sent to it, which uses your Claude usage. Set `CANVAS_MODEL` to use another model.
- **GitHub.** With `gh` installed, the pane asks GitHub once a minute for the status of pull requests opened in the session.
- **Its own draw tool is approved for you.** The plugin ships a `draw` tool that only writes to the session's canvas file, and a hook that approves that one tool so you are not asked on every drawing.
- **Extra context.** The drawing rules are added to each session once (roughly 1,700 tokens) and one short line to each prompt.

## How it works

One file, `canvas.py`, does everything:

| Part | Role |
|---|---|
| `hook` | records session events; opens the pane when a session starts |
| `instruct`, `width`, `nudge`, `gate` | tell the model the rules, the pane's width, when a build drawing went stale, and send it back when a long answer has no drawing |
| `mcp` | serves the `draw` tool |
| `live` | runs in the pane: names tool calls and paints the canvas |

Run `python3 canvas.py selftest` after changing it.

## Licence

MIT
