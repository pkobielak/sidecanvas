<div align="center">

# sidecanvas

**A canvas beside every Claude Code, Codex, opencode or Amp session, where the agent draws its answers.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3](https://img.shields.io/badge/python-3-blue.svg)
![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-orange.svg)

[Install](#install) · [Use](#use) · [How it works](#how-it-works) · [What it does on your machine](#what-it-does-on-your-machine)

</div>

![A Claude Code session in herdr with the sidecanvas pane beside it: named tool calls, a flow, bars, a timeline and a live build](demo.png)

sidecanvas opens a pane next to each Claude Code or Codex session in [herdr](https://herdr.dev), a panel inside [opencode](https://opencode.ai)'s own terminal UI, and a page in the Portal tab of each [Amp](https://ampcode.com) thread. The canvas holds the slides; the chat is the narration.

## Features

- **Drawn answers.** Amounts, timelines, comparisons, architectures and plans go on the canvas as coloured, animated text art. The chat points at each drawing by number and does not repeat it.
- **Live builds.** For longer work Claude draws the parts first, then redraws them as each one goes from waiting to in progress to built.
- **One page per turn.** Each turn's drawings get the whole pane, and you page back through the session. A drawing that is redrawn in a later turn is copied to that turn's page, so earlier pages stay as they were (not in Amp).
- **A lantern while it works.** Until there is a drawing, a turning lantern of particles holds the page. Each system a tool call reaches is a moon around it, work streams there and back, and the call's own words are the caption. It turns red when a call fails and amber while one waits for you, and its particles become the drawing (not in Amp).
- **Named tool calls.** Each tool call shows as one short line: what it does and how it ended.
- **Progress of long commands.** Before a command that may run long, the agent draws a picture of its progress with a tool of its own, and the command fills it in while it runs: bars, values, colours, a curve. The picture shows on that call and the other calls move down; on a page that has a drawing it shows under the drawing, where there is room. Beside Claude Code a long command without a picture shows its last printed lines after 8 seconds.
- **Pull requests in view.** A pull request opened in the session is pinned to a bar with its status and checks (not in Amp).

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

### opencode

You need opencode 2 (tested with 2.5.1) and `python3`. herdr is not needed: the canvas is a side panel of opencode's own terminal UI.

```
opencode plugin add github:pkobielak/sidecanvas#main
```

Start `opencode` in a terminal at least 108 columns wide. The panel opens with a session and closes with `/canvas`. In a narrower terminal it stays closed, and `/canvas` opens it over the whole screen. Click it to use its keys; `Esc` goes back to the prompt.

`opencode run`, subagents and the web and desktop apps have no canvas. The terminal and opencode's server must be on the same machine.

### Amp

In [Amp](https://ampcode.com)'s web app the canvas is a page in the thread's Portal tab, for threads that run in an orb or on a runner. That machine needs `python3`. The repository is the plugin: Amp starts at its `index.ts`.

**For all your threads, and only yours.** Amp keeps a Git repository of personal plugins for each user and loads it in every thread that user runs, whatever the project. Put this repository there as a folder named `sidecanvas`:

```sh
amp git-setup                        # lets git push to repositories Amp hosts
amp plugins repositories             # prints the address of your "User Plugins" repository
mkdir amp-plugins && cd amp-plugins && git init -b main
git remote add origin <that address>
git pull origin main                 # skip this the first time: the repository appears with your first push
rm -rf sidecanvas && mkdir sidecanvas
curl -sL https://github.com/pkobielak/sidecanvas/archive/refs/heads/main.tar.gz | tar -xz --strip-components 1 -C sidecanvas
git add -A && git commit -m "sidecanvas" && git push -u origin main
```

A new thread loads what you pushed; a running one needs Amp's "reload configuration". To update, run the last three lines again. Other members of your workspace do not get it.

Other places:

| Where it should work | Install |
|---|---|
| one machine (the CLI or a runner there, not orbs) | `git clone https://github.com/pkobielak/sidecanvas ~/.config/amp/plugins/sidecanvas` |
| every thread on one project, for everyone | copy the folder into that project's `.amp/plugins/sidecanvas/` and commit it |
| threads on this repository | nothing: `.amp/plugins/` already points at it |

The Portal tab opens with a thread's first prompt, and a `Canvas` button above the composer opens it on any screen. It shows what the pane shows, without the pull request bar.

**Named tool calls need a token.** Amp keeps a linked Claude subscription out of orbs, so the namer cannot use it. Run `claude setup-token` on your machine and save the result as a personal secret named `CC_OAUTH_TOKEN` (Personal Settings, Secrets & Env Vars), so every orb of yours gets it. The plugin then installs the `claude` command in the orb if it is missing and names rows with it, as fast as on a laptop. Everything that runs in the orb can read that secret. Without it the canvas shows drawings and turns only.

## Use

| Do this | To |
|---|---|
| `/sidecanvas:canvas off` (Codex and Amp: the message `canvas off`) | close the pane and get complete text answers; in Amp the page stays and says it is off |
| `/sidecanvas:canvas on` (Codex and Amp: the message `canvas on`) | bring the pane back, with earlier drawings kept |
| `/canvas` in opencode | close the panel, which turns the canvas off, or open it again |
| mouse wheel, `←` `→` | turn the pages; `g` and `G` go to the first and the newest |
| `t` | open the tool calls of the page's turn: `↑` `↓` scroll them, `←` `→` go to other turns, `t` goes back |
| `r` | form the page out of the lantern again |
| `m` | switch between the pages and one long scroll of all turns, for this pane |

The keys work once you click the canvas pane. In Amp the canvas is one long page that scrolls like any other. A canvas in a herdr tab you are not looking at stands still, and catches up when you come back.

**Update:** every push to this repository is a new version. Restart open sessions after an update; a session that was open during it may lose its canvas until then.

```
claude plugin update sidecanvas@sidecanvas
```

opencode updates a plugin installed from `#main` by itself.

In Claude Code, turn on auto-update once: `/plugin`, then Marketplaces, then `sidecanvas`. An open canvas switches to the new version by itself.

**Remove:**

```
claude plugin uninstall sidecanvas@sidecanvas
```

In opencode: `opencode plugin remove github:pkobielak/sidecanvas#main`.

## How it works

Python standard library only; the Amp and opencode adapters are TypeScript, as those require.

| Part | Role |
|---|---|
| `core/` | the canvas itself: the drawing rules, the checks a drawing must pass, when the model is sent back, a session's files, and `rows.py`, which names tool calls and folds the session into turns. It knows no harness and no screen |
| `viewers/` | what shows a session's canvas in a pane: `pages.py` a page per turn, `terminal.py` all turns in one scroll; `herdr.py` opens and finds that pane, `web.html` is the page for Amp |
| `adapters/` | one folder per harness with its screen: `claude-code`, `codex`, `amp`, `opencode`. An adapter translates its harness's events into the core's messages and the answers back |
| `canvas.py` | the command line over `core/` |

An adapter and the core exchange six messages (`rules`, `screen`, `prompt`, `draw`, `tool`, `turn-end`) and nothing else. The contract is written at the top of [`core/protocol.py`](core/protocol.py). To add a harness, add a folder to `adapters/`.

Run `tests/run` after a change. It runs every part's self-check and replays one scripted session (`tests/session.json`) through each adapter, which must translate it into the same messages. A push to `main` is a release, so let git run it before every push: `git config core.hooksPath .githooks`, once per clone.

By hand, inside the session's herdr pane:

| Command | Does |
|---|---|
| `python3 viewers/pages.py view <session>.canvas` | shows an old session's canvas |
| `python3 viewers/herdr.py pr <url>` | puts a pull request on the bottom bar |

## What it does on your machine

- **Records your sessions locally.** Prompts, tool calls and turn ends go to files next to each session's transcript (`<session>.canvas-events`, `<session>.canvas`); in Amp, to the plugin's cache folder; in opencode, to `~/.local/share/sidecanvas/opencode`.
- **Keeps a file for progress values.** A command with a progress picture appends its values to `/tmp/sidecanvas-<uid>/<session>`, and the pane reads them from there. The folder is yours alone. The files are small and stay until the system clears `/tmp`.
- **Reads what a running command prints.** Beside Claude Code the pane reads the file Claude Code keeps a running command's output in, under `/tmp/claude-<uid>/`, and writes the last lines to the session's canvas file. To find that file after `/clear` it reads `~/.claude/sessions/` and asks `lsof` which file the session's process holds open. None of this is a documented part of Claude Code: if it moves, a long command without a picture shows no lines and nothing else changes.
- **Runs a worker that names tool calls.** Beside Claude Code the pane runs `claude -p` with the Haiku model; beside Codex it keeps one `codex app-server` thread with `gpt-6-luna` at medium effort; in Amp it runs the same `claude -p` in the orb, with the token you gave it; in opencode it asks the newest small model of the session's provider, or the session's own model if there is none, through opencode's background service in an archived helper session, and names the rows by simple rules, without a model, when that model refuses or reaches its usage limit. Clipped tool inputs and results are sent to it, which counts against your Claude, Codex, Amp or opencode usage. Set `CANVAS_MODEL` (Claude Code), `CANVAS_CODEX_MODEL` (Codex) or `CANVAS_AMP_MODEL` (Amp, as `provider/model`) or `CANVAS_OPENCODE_MODEL` (opencode, as `provider/model`) to use another model.
- **Asks herdr which pane a Codex session is in.** Codex runs hooks from a background process that does not know its pane, so the plugin looks for the Codex pane in the session's folder that shows the prompt just sent.
- **Asks GitHub.** With `gh` installed, the pane checks once a minute the status of pull requests opened in the session. Not in Amp.
- **Serves the page in Amp.** The plugin runs a small web server in the thread's orb and shares it through Amp's portal, which only people who can open the thread can reach.
- **Approves its own draw tool.** A hook approves the plugin's `draw` tool, which only writes to the session's canvas file, so you are not asked on every drawing.
- **Adds context.** The drawing rules are added to each session once (about 3,100 tokens), plus about 290 tokens with every prompt.

Nothing else leaves your machine.

## License

[MIT](LICENSE)
