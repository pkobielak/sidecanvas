// The Amp adapter: Amp's web app, with the canvas as a page in the thread's Portal tab (orb and runner threads).
//
// It translates Amp's plugin events into the canvas's messages (core/protocol.py) and serves viewers/web.html, which
// shows the session's canvas file. Amp looks for the plugin in .amp/plugins/, where a one-line file points here.
//
//   bun adapters/amp/plugin.ts selftest [keep]    check it with fake Amp events (keep: leave the page up)
//
// What is Amp's own:
// - There is no context for a whole session, so the rules ride on a thread's first prompt.
// - The screen is ours to serve: a small server in this process, shared as a portal, opened beside the transcript.
// - A go-back is a new turn started by the plugin; it is marked so that it is sent only once.
// - No tool-call rows (no namer yet) and no canvas on/off switch.
import type { PluginAPI } from '@ampcode/plugin'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const ROOT = join(import.meta.dir, '../..')
const COLS = 100 // shortcut: a fixed drawing width and the page scales its font to fit; measure the tab when that reads badly
const PORT = 4747
const MARK = '[sidecanvas] '

type Core = (message: string, msg: object) => any

// one message of the contract: a JSON object in, the answer out
const python: Core = (message, msg) => {
	try {
		return JSON.parse(Bun.spawnSync(['python3', join(ROOT, 'canvas.py'), message], { stdin: Buffer.from(JSON.stringify(msg)) }).stdout.toString())
	} catch {
		return {}
	}
}

export default function sidecanvas(amp: PluginAPI, core: Core = python) {
	const dir = amp.system.cacheDirectory
	mkdirSync(dir, { recursive: true })
	const where = (thread: string) => ({ session: thread, dir, adapter: 'amp' })
	const brief = core('rules', { extra: { tool_hint: ' (its name ends in __draw)' } })
	if (!brief.tool) return amp.logger.log('sidecanvas: the core did not answer (is python3 here?), the canvas stays off')
	const page = readFileSync(join(ROOT, 'viewers/web.html'), 'utf8').replace('__COLS__', String(COLS))

	// the canvas file is public to viewers: the newest picture for each number, ordered by time
	const pictures = (thread: string) => {
		const latest = new Map<unknown, { t: number }>()
		let ops = ''
		try {
			ops = readFileSync(join(dir, thread + '.canvas'), 'utf8')
		} catch {}
		for (const line of ops.split('\n')) {
			try {
				const o = JSON.parse(line)
				if (o.op === 'picture') latest.set(o.num ?? o.id, o)
			} catch {}
		}
		return JSON.stringify([...latest.values()].sort((a, b) => a.t - b.t)) // a redraw is newer, so it moves to the bottom
	}

	let server: ReturnType<typeof Bun.serve> | undefined
	const serve = () => {
		const options = (port: number) => ({
			port,
			hostname: '0.0.0.0',
			fetch(req: Request, srv: any) {
				const url = new URL(req.url)
				const thread = (url.searchParams.get('t') ?? '').replace(/[^\w-]/g, '') // it becomes part of a file name
				if (url.pathname !== '/ws') return new Response(page, { headers: { 'content-type': 'text/html; charset=utf-8' } })
				return srv.upgrade(req, { data: { thread } }) ? undefined : new Response('not a websocket', { status: 400 })
			},
			// a WebSocket, not polling: requests from a page that polls keep a paused orb awake
			websocket: {
				open(ws: any) {
					ws.subscribe(ws.data.thread)
					ws.send(pictures(ws.data.thread))
				},
				message() {},
			},
		})
		try {
			return (server ??= Bun.serve(options(PORT)))
		} catch {
			return (server ??= Bun.serve(options(0))) // another plugin process on this machine has the port
		}
	}
	amp.onDispose(() => server?.stop(true))

	const portals = new Map<string, string>()
	const portal = async (thread: string, ctx: any) => {
		try {
			let url = portals.get(thread)
			if (!url) {
				const p = Bun.spawn(['amp', 'orb', 'portal', String(serve().port), '--title', 'Canvas'], {
					env: { ...process.env, AMP_THREAD_ID: thread },
					stdout: 'pipe',
					stderr: 'pipe',
				})
				const patience = setTimeout(() => p.kill(), 20000)
				const [out, err] = await Promise.all([new Response(p.stdout).text(), new Response(p.stderr).text()])
				clearTimeout(patience)
				const base = out.match(/https?:\/\/\S+/)?.[0]
				if (!base) throw new Error((err || out).trim() || 'amp orb portal printed no link')
				url = new URL('/?t=' + thread, base).href
				portals.set(thread, url)
				// the open below reaches only the owner's open desktop tabs; the button works on any screen
				ctx.thread.createQuickAction?.({ text: 'Canvas', icon: 'eye', action: 'open-portal', args: { url } })
			}
			await ctx.ui.perform({ action: 'open-portal', args: { url } })
			return true
		} catch (e) {
			amp.logger.log('sidecanvas: no Portal tab for this thread, the canvas stays off:', String(e))
			return portals.has(thread)
		}
	}

	amp.on('agent.start', async (event, ctx) => {
		const thread = event.thread.id
		if (event.message.startsWith(MARK) || !(await portal(thread, ctx))) return {}
		core('screen', { ...where(thread), up: true, cols: COLS, pid: process.pid }) // up for as long as this process serves the page
		const briefed = join(dir, thread + '.briefed')
		const first = !existsSync(briefed)
		if (first) writeFileSync(briefed, '')
		const line = core('prompt', { ...where(thread), text: event.message }).context
		const content = [first ? brief.text : '', line].filter(Boolean).join('\n\n')
		return content ? { message: { content } } : {}
	})

	amp.on('agent.end', (event) => {
		if (event.status !== 'done') return
		const text = event.messages
			.filter((m: any) => m.role === 'assistant')
			.map((m: any) => m.content.filter((b: any) => b.type === 'text').map((b: any) => b.text).join('\n').trim())
			.filter(Boolean)
			.pop()
		const reason = core('turn-end', { ...where(event.thread.id), text: text ?? '', again: event.message.startsWith(MARK) }).go_back
		if (reason) return { action: 'continue', userMessage: MARK + reason }
	})

	amp.registerTool({
		name: 'sidecanvas__draw',
		title: 'Draw on the canvas',
		defer: false,
		description: brief.tool.description,
		inputSchema: brief.tool.inputSchema,
		async execute(input, ctx) {
			const thread = ctx.thread.id
			const said = core('draw', { ...input, ...where(thread) }).text
			server?.publish(thread, pictures(thread))
			return said ?? 'NOT drawn: the canvas did not answer. Put this content in your text answer instead.'
		},
	})
}

if (import.meta.main && process.argv[2] === 'selftest') {
	const assert = (ok: unknown, what: string) => {
		if (!ok) throw new Error('selftest: ' + what)
	}
	const cache = mkdtempSync(join(tmpdir(), 'sidecanvas-amp-'))
	// a stand-in for the amp command, so the Portal link is this machine's port
	writeFileSync(join(cache, 'amp'), '#!/bin/sh\necho "http://localhost:$3"\n')
	chmodSync(join(cache, 'amp'), 0o755)
	process.env.PATH = cache + ':' + process.env.PATH

	// a fake Amp around the plugin: what it registered, and what it was asked to open
	const load = (thread: string, core?: Core) => {
		const on: Record<string, Function> = {}
		const opened: string[] = []
		let draw: any
		const ctx = { thread: { id: thread }, ui: { perform: async (a: any) => void opened.push(a.args.url) } }
		sidecanvas({
			system: { cacheDirectory: cache, workspaceRoot: null },
			logger: { log: console.log },
			on: (name: string, handler: Function) => (on[name] = handler),
			onDispose() {},
			registerTool: (definition: any) => (draw = definition),
		} as any, core)
		return {
			opened,
			turn: (message: string) => on['agent.start']({ thread: ctx.thread, message }, ctx),
			end: (message: string, said: string) => on['agent.end']({ thread: ctx.thread, message, status: 'done', messages: [{ role: 'assistant', content: [{ type: 'text', text: said }] }] }),
			draw: (input: object) => draw.execute(input, ctx),
			tool: () => draw,
		}
	}

	// the shared scripted session: this adapter must say exactly its messages, and hand Amp the answers in Amp's shape
	const script: { message: string; in: any; out: any }[] = JSON.parse(readFileSync(join(ROOT, 'tests/session.json'), 'utf8'))
	const canned = script.map((s) => ({ ...s }))
	const said: { message: string; in: any }[] = []
	const scripted = load('T-script', (message, msg: any) => {
		const { session, dir, adapter, ...rest } = msg
		if (message !== 'screen') said.push({ message, in: rest })
		const k = canned.findIndex((s) => s.message === message)
		return k < 0 ? {} : canned.splice(k, 1)[0].out
	})
	const answers: any[] = [scripted.tool()]
	for (const step of script.slice(1)) {
		if (step.message === 'prompt') answers.push(await scripted.turn(step.in.text))
		if (step.message === 'draw') answers.push(await scripted.draw(step.in))
		if (step.message === 'turn-end') answers.push(scripted.end(step.in.again ? MARK + 'go back' : 'a prompt', step.in.text))
	}
	assert(said.length === script.length, 'it says as many messages as the script has: ' + said.map((m) => m.message))
	script.forEach((step, k) => {
		const same = said[k].message === step.message && Object.entries(step.in).every(([key, value]) => JSON.stringify(said[k].in[key]) === JSON.stringify(value))
		assert(same, `message ${k} is the scripted ${step.message}: ${JSON.stringify(said[k])}`)
	})
	const [tool, prompt, refused, drawn, redrawn, back, done] = answers
	assert(tool.name === 'sidecanvas__draw' && tool.description === script[0].out.tool.description, "the draw tool carries the core's description")
	assert(prompt.message.content === script[0].out.text + '\n\n' + script[1].out.context, 'the first prompt carries the rules and the CANVAS line')
	assert(refused === script[2].out.text && drawn === script[3].out.text && redrawn === script[4].out.text, "a draw call answers with the core's text")
	assert(back.action === 'continue' && back.userMessage === MARK + script[5].out.go_back && done === undefined, 'a go-back is a marked new turn, sent once')

	// against the real core: the same session draws, and the page gets the drawing
	const real = load('T-selftest')
	const long = '## Plan\n' + '- a step that is long enough to count as a list item here\n'.repeat(12) + '## More\n' + 'word '.repeat(60)
	const one = await real.turn('hello')
	assert(one.message.content.includes('a visual canvas pane') && one.message.content.includes(`CANVAS on, ${COLS} columns`), 'first prompt carries the rules and the CANVAS line')
	assert(one.message.content.includes('(its name ends in __draw). It takes') && !one.message.content.includes('shell command does the same'), 'the rules carry this adapter\'s own lines only')
	assert(real.opened[0]?.includes('?t=T-selftest'), 'the Portal tab is opened on this thread')
	assert(real.end('hello', long).userMessage.startsWith(MARK), 'a long answer with shape and no drawing goes back')
	assert(real.end(MARK + 'go back', long) === undefined, 'it goes back once only')
	const two = await real.turn('again')
	assert(!two.message.content.includes('a visual canvas pane') && two.message.content.includes('CANVAS on'), 'later prompts carry only the CANVAS line')
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art: '- one\n- two\n- three' })).startsWith('NOT drawn'), 'a list is refused by the core')
	const art = '╭────────╮ asks  ╭────────╮\n│ <blue>client</blue> │━━━━━━▶│ <working>server</working> │\n╰────────╯       ╰────────╯\n<grow>████████</grow> 📄 <on-green> ok </on-green> <new>changed</new>'
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art, session: 'elsewhere', dir: '/tmp' })).startsWith('drawn as drawing 1'), 'a drawing is drawn, in this thread whatever the model sends')
	assert(real.end('again', long).userMessage.includes('in progress'), 'a turn may not end on a part in progress')
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art: art.replace(/working>/g, 'green>'), redraw: 1 })).startsWith('redrawn'), 'a redraw keeps the number')
	assert(real.end('again', long) === undefined, 'an answer with a finished drawing passes')
	const served = await fetch(real.opened[0])
	assert(served.ok && (await served.text()).includes('<title>Canvas</title>'), 'the page is served')
	const got: any[] = await new Promise((resolve) => (new WebSocket(real.opened[0].replace('http', 'ws').replace('/?', '/ws?')).onmessage = (e) => resolve(JSON.parse(String(e.data)))))
	assert(got.length === 1 && got[0].num === 1 && got[0].title === 'Two boxes', 'the page gets the drawing')
	console.log('ok', real.opened[0])
	if (process.argv[3] !== 'keep') process.exit(0)
	await real.draw({ form: 'build', title: 'To look at', art: '<green>✔ parser</green> ━━▶ <working>… client</working> ━━▶ <grey>○ tests</grey>' })
}
