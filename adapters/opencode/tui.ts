// The opencode adapter, terminal half: the canvas as a side panel of opencode's own terminal UI (its session.panel slot).
//
// The panel holds an embedded terminal that runs viewers/pages.py, the view a herdr pane shows. The viewer reports itself
// as the session's screen (up, its width), as it does there. This half opens and closes the panel, and that is the switch:
// a closed panel is a canvas that is off. It opens by itself once per session, where there is room beside the conversation.
//
// shortcut: the two halves meet in files (shared.ts), so the canvas needs opencode's server on the same machine; send the
// messages over the plugin's RPC once somebody uses it with a remote server.
import { EmbeddedTerminalRenderable } from '@opentui/core'
import { mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createEffect, onCleanup, untrack } from 'solid-js'
import { DIR, ROOT, canvasOf, python, small } from './shared.ts'

const NAME = 'sidecanvas'
const SPLIT = 108 // opencode puts a panel beside the conversation from this width on, and over it below

export default {
	id: 'sidecanvas.tui',
	setup(ctx: any) {
		mkdirSync(DIR, { recursive: true })
		const here = join(DIR, `tui-${process.pid}`) // tells the server half that a terminal is there to open a panel
		writeFileSync(here, '')
		const seen = new Set<string>() // sessions whose panel opened by itself; after that it is the human's to open and close
		const current = () => {
			const route = ctx.ui.router.current()
			return route.type === 'session' ? (route.sessionID as string) : undefined
		}
		const left = new Set<string>() // sessions whose panel went away because the human went to another session

		const open = () => {
			ctx.ui.panel.open(NAME)
			setTimeout(() => ctx.keymap.dispatch('pane.focus.left'), 50) // opencode gives a new panel the keys; the human is typing a prompt
		}
		const arrive = (session?: string) => {
			if (!session || ctx.data.session.get(session)?.parentID) return // the canvas shows the human's sessions, not a subagent's
			if ((seen.has(session) && !left.has(session)) || ctx.renderer.width < SPLIT || ctx.ui.panel.current()) return
			seen.add(session)
			left.delete(session)
			open()
		}

		const view = (session: string) => {
			let p: any
			let gone = false
			const start = (cols: number, rows: number) => {
				const model = process.env.CANVAS_OPENCODE_MODEL || small(ctx.data.location.model.list() ?? [], ctx.data.session.get(session)?.model)
				p = Bun.spawn(['python3', join(ROOT, 'viewers/pages.py'), 'live', canvasOf(session), 'opencode'], {
					env: { ...process.env, TERM: 'xterm-256color', CANVAS_OPENCODE_MODEL: model, CANVAS_OPENCODE: process.execPath, CANVAS_OPENCODE_CWD: ctx.data.session.get(session)?.location?.directory || process.cwd() },
					terminal: { cols, rows, data: (_: unknown, data: Uint8Array) => void (gone || terminal.write(data)) },
				} as any)
				p.exited.then(() => {
					if (!gone) return ctx.ui.panel.close() // the viewer ended by itself
					// out of sight, not off: a session that works on in another tab still draws, at the width it had
					if (left.has(session)) python('screen', { session, dir: DIR, adapter: 'opencode', up: true, cols: Math.max(30, cols - 4), pid: process.pid })
				})
			}
			const terminal: any = new EmbeddedTerminalRenderable(ctx.renderer, {
				flexGrow: 1,
				transparentBackground: true,
				onData: (data: Uint8Array) => p?.terminal.write(data),
				onTerminalResize: (cols: number, rows: number) => (p ? p.terminal.resize(cols, rows) : start(cols, rows)),
			} as any)
			onCleanup(() => {
				gone = true
				if (untrack(current) !== session) left.add(session)
				p?.kill()
			})
			return terminal
		}

		ctx.ui.slot({
			append: 'session.panel',
			render: (panel: any) => {
				if (panel.name !== NAME) return null
				const terminal = view(panel.sessionID)
				createEffect(() => panel.focused && terminal.focus()) // a click on the panel gives the viewer its keys
				ctx.keymap.layer(() => ({
					commands: [{ bind: 'escape', title: 'Back to the prompt', group: 'Canvas', run: () => (panel.presentation === 'fullscreen' ? panel.close() : ctx.keymap.dispatch('pane.focus.left')) }],
				}))
				return terminal
			},
		})
		ctx.ui.slot({
			append: 'app',
			render: () => {
				createEffect(() => {
					const session = current()
					untrack(() => arrive(session))
				})
				return null
			},
		})
		ctx.keymap.layer(() => ({
			mode: 'global',
			commands: [
				{
					id: 'sidecanvas.toggle',
					title: 'Turn the canvas on or off',
					group: 'Canvas',
					palette: true,
					slash: { name: 'canvas' },
					run: () => (ctx.ui.panel.current()?.name === NAME ? ctx.ui.panel.close() : open()),
				},
			],
		}))
		return () => rmSync(here, { force: true })
	},
}
