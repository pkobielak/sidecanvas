// The Amp adapter: Amp's web app, with the canvas as a page in the thread's Portal tab (orb and runner threads).
//
// It translates Amp's plugin events into the canvas's messages (core/protocol.py) and serves viewers/web.html, which
// shows the session's canvas. Amp finds the plugin through a one-line file that points here (.amp/plugins/, or index.ts
// at the top of this repository when the repository itself is installed as a plugin).
//
//   bun adapters/amp/plugin.ts selftest [keep]    check it with fake Amp events (keep: leave the page up)
//
// What is Amp's own:
// - There is no context for a whole session, so the rules ride on a thread's first prompt.
// - The screen is ours to serve: a small server in this process, shared as a portal, opened beside the transcript.
//   The page says how wide it is. What it shows comes from `viewers/rows.py feed`, one process per thread.
// - Rows are named by Amp's own model: that feed asks through this process, which asks amp.ai.generate.
// - A go-back is a new turn started by the plugin; it is marked so that it is sent only once.
// - The switch is the message "canvas off" or "canvas on". There is no pull request bar.
import type { PluginAPI } from '@ampcode/plugin'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const ROOT = join(import.meta.dir, '../..')
const COLS = 84 // a drawing's room until the page has said how wide it is
const PORT = 4747
const MARK = '[sidecanvas] '
const DRAW = 'sidecanvas__draw'
const SWITCH = /^\s*\/?canvas\s+(on|off)\s*$/i
const MODEL = process.env.CANVAS_AMP_MODEL ?? 'anthropic/claude-haiku-5-5' // the model that names rows, as provider/model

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
	const page = readFileSync(join(ROOT, 'viewers/web.html'), 'utf8')

	// what a thread is to the canvas, kept as empty files so that it outlives this process
	const mark = (thread: string, what: 'briefed' | 'off') => join(dir, `${thread}.${what}`)
	const known = (thread: string) => existsSync(mark(thread, 'briefed')) // it has a canvas; a Task subagent's thread never has
	const off = (thread: string) => existsSync(mark(thread, 'off'))
	const widths = new Map<string, number>()
	// up for as long as this process serves the page, and down while the canvas is switched off
	const screen = (thread: string) => core('screen', { ...where(thread), up: !off(thread), cols: widths.get(thread) ?? COLS, pid: process.pid })

	// what the page shows: `rows.py feed` prints it line by line, and asks here for the names of the rows
	const feeds = new Map<string, { p: any; last: string }>()
	let model: string | undefined = MODEL // undefined: Amp's own fast model, once the named one turned out not to be allowed here
	const generate = (request: { prompt: string; system: string; threadID: any }) =>
		Promise.race([amp.ai.generate({ ...request, maxTokens: 2000, ...(model ? { model: model as any } : {}) }), Bun.sleep(30000).then(() => '')]) // the feed waits for every answer
	const feed = (thread: string) => {
		if (feeds.has(thread) || off(thread) || !known(thread)) return
		const p = Bun.spawn(['python3', join(ROOT, 'viewers/rows.py'), 'feed', join(dir, thread + '.canvas'), model ?? "Amp's fast model"], { stdin: 'pipe', stdout: 'pipe', stderr: 'ignore' })
		const f = { p, last: '' }
		feeds.set(thread, f)
		const name = async ({ ask, system }: { ask: string; system: string }) => {
			const request = { prompt: ask, system, threadID: thread }
			const answer = await generate(request)
				.catch((e) => {
					if (!model) throw e
					amp.logger.log(`sidecanvas: ${model} did not answer, asking Amp's fast model from now on:`, String(e))
					model = undefined
					return generate(request)
				})
				.catch((e) => (amp.logger.log('sidecanvas: no names for the rows:', String(e)), ''))
			p.stdin.write(JSON.stringify({ answer }) + '\n') // it waits for an answer, even an empty one
			p.stdin.flush()
		}
		;(async () => {
			const decoder = new TextDecoder()
			let rest = ''
			for await (const chunk of p.stdout) {
				const lines = (rest + decoder.decode(chunk, { stream: true })).split('\n')
				rest = lines.pop()!
				for (const line of lines) {
					if (line.startsWith('{"ask"')) name(JSON.parse(line)).catch(() => {})
					else server?.publish(thread, (f.last = line))
				}
			}
			if (feeds.get(thread) === f) feeds.delete(thread)
		})()
	}
	const flip = (thread: string, on: boolean) => {
		if (on) rmSync(mark(thread, 'off'), { force: true })
		else {
			writeFileSync(mark(thread, 'off'), '')
			feeds.get(thread)?.p.kill() // nothing is named while nobody looks
			feeds.delete(thread)
		}
		server?.publish(thread, JSON.stringify({ off: !on }))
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
					const thread = ws.data.thread
					ws.subscribe(thread)
					feed(thread)
					const last = feeds.get(thread)?.last
					if (last) ws.send(last)
					ws.send(JSON.stringify({ off: off(thread) }))
				},
				// the page says how wide it is
				message(ws: any, data: unknown) {
					const thread = ws.data.thread
					let cols = 0
					try {
						cols = Math.floor(JSON.parse(String(data)).cols)
					} catch {}
					if (!(cols >= 40 && cols <= 400) || widths.get(thread) === cols) return
					widths.set(thread, cols)
					if (known(thread)) screen(thread)
				},
			},
		})
		try {
			return (server ??= Bun.serve(options(PORT)))
		} catch {
			return (server ??= Bun.serve(options(0))) // another plugin process on this machine has the port
		}
	}
	amp.onDispose(() => {
		server?.stop(true)
		for (const f of feeds.values()) f.p.kill()
	})

	const portals = new Map<string, string>()
	const sized = new Set<string>()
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
			// a drawing is checked against the page's width, so the first prompt after the page opens waits a moment for it
			for (let k = 0; k < 30 && !widths.has(thread) && !sized.has(thread); k++) await Bun.sleep(100)
			sized.add(thread)
			return true
		} catch (e) {
			amp.logger.log('sidecanvas: no Portal tab for this thread, the canvas stays off:', String(e))
			return portals.has(thread)
		}
	}
	amp.on('agent.start', async (event, ctx) => {
		const thread = event.thread.id
		if (event.message.startsWith(MARK)) return {}
		const word = event.message.match(SWITCH)?.[1].toLowerCase()
		if (word) flip(thread, word === 'on')
		if (!off(thread) && !(await portal(thread, ctx))) return {}
		screen(thread)
		const first = !off(thread) && !known(thread)
		if (first) writeFileSync(mark(thread, 'briefed'), '')
		feed(thread)
		const line = core('prompt', { ...where(thread), text: event.message }).context
		const content = [first ? brief.text : '', line].filter(Boolean).join('\n\n')
		return content ? { message: { content } } : {}
	})

	amp.on('agent.end', (event) => {
		const thread = event.thread.id
		if (!known(thread)) return
		const text = event.messages
			.filter((m: any) => m.role === 'assistant')
			.map((m: any) => m.content.filter((b: any) => b.type === 'text').map((b: any) => b.text).join('\n').trim())
			.filter(Boolean)
			.pop()
		// an error ends the turn with what was said last, a stop by the human with nothing
		if (event.status !== 'done') return void core('turn-end', { ...where(thread), aborted: true, ...(event.status === 'error' ? { text: text ?? 'The turn ended on an error.' } : {}) })
		const reason = core('turn-end', { ...where(thread), text: text ?? '', again: event.message.startsWith(MARK) }).go_back
		if (reason) return { action: 'continue', userMessage: MARK + reason }
	})

	// tool calls become rows. No command line is passed on: it only feeds the pull request bar, which Amp does not have.
	const watched = (thread: string) => known(thread) && !off(thread)
	amp.on('tool.call', (event) => {
		const thread = event.thread.id
		if (event.tool !== DRAW && watched(thread)) core('tool', { ...where(thread), id: event.toolUseID, phase: 'start', name: event.tool, input: event.input })
		return { action: 'allow' }
	})
	const owed = new Map<string, string>()
	amp.on('tool.result', (event) => {
		const thread = event.thread.id
		if (!watched(thread)) return
		const said = core('tool', { ...where(thread), id: event.toolUseID, phase: 'end', name: event.tool, ok: event.status === 'done', output: event.output ?? event.error, own: event.tool === DRAW })
		// the reminder to update a drawing that went stale rides on the next result that is plain text
		const note = said.context ?? owed.get(thread)
		if (!note) return
		if (event.status !== 'done' || typeof event.output !== 'string') return void owed.set(thread, note)
		owed.delete(thread)
		return { status: 'done', output: event.output + '\n\n' + note }
	})

	amp.registerTool({
		name: DRAW,
		title: 'Draw on the canvas',
		defer: false,
		description: brief.tool.description,
		inputSchema: brief.tool.inputSchema,
		async execute(input, ctx) {
			const said = core('draw', { ...input, ...where(ctx.thread.id) }).text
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

	// Amp's model, as far as a namer needs it: one answer for each event it is asked about
	const named: string[] = []
	let allowed = false
	const generate = async ({ prompt, system, model }: { prompt: string; system: string; model?: string }) => {
		if (model && !allowed) throw new Error('this workspace does not allow that model')
		named.push(prompt)
		assert(system.includes('one JSON object per line'), 'the namer gets its system prompt')
		const answer = (e: any) =>
			'prompt' in e ? { i: e.i, title: 'Said hello' }
			: e.tool === 'todo_write' ? { i: e.i, chain: ['plan', 'build', 'check'], at: 1 }
			: 'tool' in e ? { i: e.i, to: '📄 files', color: 'blue', label: 'reads ' + e.input.path }
			: 'stop' in e ? { i: e.i, summary: 'answered' }
			: { i: e.i, note: e.ok ? 'read' : 'no such file' }
		return prompt.split('Events to answer now:\n').pop()!.split('\n').map((line) => JSON.stringify(answer(JSON.parse(line)))).join('\n')
	}

	// a fake Amp around the plugin: what it registered, and a page that opens when the plugin asks for one
	const load = (thread: string, core?: Core) => {
		const on: Record<string, Function> = {}
		const page = { url: '', seen: [] as any[], ws: undefined as WebSocket | undefined }
		let draw: any
		const perform = async (a: any) => {
			page.url = a.args.url
			if (page.ws) return
			page.ws = new WebSocket(page.url.replace('http', 'ws').replace('/?', '/ws?'))
			page.ws.onopen = () => page.ws!.send('{"cols":90}')
			page.ws.onmessage = (e) => page.seen.push(JSON.parse(String(e.data)))
		}
		const ctx = { thread: { id: thread }, ui: { perform } }
		sidecanvas({
			system: { cacheDirectory: cache, workspaceRoot: null },
			logger: { log: console.log },
			ai: { generate },
			on: (name: string, handler: Function) => (on[name] = handler),
			onDispose() {},
			registerTool: (definition: any) => (draw = definition),
		} as any, core)
		const call = (toolUseID: string, tool: string, input: object) => ({ thread: ctx.thread, toolUseID, tool, input })
		return {
			page,
			turn: (message: string) => on['agent.start']({ thread: ctx.thread, message }, ctx),
			end: (message: string, said: string, status = 'done') => on['agent.end']({ thread: ctx.thread, message, status, messages: [{ role: 'assistant', content: [{ type: 'text', text: said }] }] }),
			draw: (input: object) => draw.execute(input, ctx),
			tool: () => draw,
			starts: (id: string, tool: string, input: object) => on['tool.call'](call(id, tool, input)),
			ends: (id: string, tool: string, output: unknown, status = 'done') => on['tool.result']({ ...call(id, tool, {}), status, output }),
			// what the page shows, once it shows what is asked for
			shows: async (what: string, wanted: (turns: any[]) => unknown) => {
				for (let k = 0; k < 100; k++) {
					const state = page.seen.findLast((m) => m.turns)
					try {
						if (state && wanted(state.turns)) return state
					} catch {} // the turn asked about is not there yet
					await Bun.sleep(50)
				}
				throw new Error('selftest: the page never showed ' + what)
			},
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
	assert(tool.name === DRAW && tool.description === script[0].out.tool.description, "the draw tool carries the core's description")
	assert(prompt.message.content === script[0].out.text + '\n\n' + script[1].out.context, 'the first prompt carries the rules and the CANVAS line')
	assert(refused === script[2].out.text && drawn === script[3].out.text && redrawn === script[4].out.text, "a draw call answers with the core's text")
	assert(back.action === 'continue' && back.userMessage === MARK + script[5].out.go_back && done === undefined, 'a go-back is a marked new turn, sent once')

	// against the real core: the same session draws, its tool calls become named rows, and the page gets all of it
	const real = load('T-selftest')
	const long = '## Plan\n' + '- a step that is long enough to count as a list item here\n'.repeat(12) + '## More\n' + 'word '.repeat(60)
	const one = await real.turn('hello')
	assert(one.message.content.includes('a visual canvas pane') && one.message.content.includes('CANVAS on, 90 columns'), "the first prompt carries the rules, and the CANVAS line with the page's own width")
	assert(one.message.content.includes('(its name ends in __draw). It takes') && !one.message.content.includes('shell command does the same'), "the rules carry this adapter's own lines only")
	assert(real.page.url.includes('?t=T-selftest'), 'the Portal tab is opened on this thread')
	const served = await fetch(real.page.url)
	assert(served.ok && (await served.text()).includes('<title>Canvas</title>'), 'the page is served')
	assert(real.starts('a', 'Read', { path: 'README.md' }).action === 'allow' && real.starts('b', 'Read', { path: 'gone.md' }).action === 'allow', 'a tool call is let through')
	await real.shows('two running calls', ([t]) => t.title === 'Said hello' && t.calls.length === 2 && t.calls[1].draw?.label === 'reads gone.md' && t.calls[0].end === null && t.calls[0].tool === 'Read' && t.calls[0].hint === 'README.md')
	assert(real.ends('a', 'Read', { text: 'file' }) === undefined && real.ends('b', 'Read', undefined, 'error') === undefined, 'a result is left as it is')
	real.starts('c', 'todo_write', {})
	await real.shows('how the calls ended, and the plan', ([t]) => t.calls[0].ok === true && t.calls[0].note === 'read' && t.calls[1].ok === false && t.calls[1].note === 'no such file' && t.chain?.nodes.length === 3)
	assert(named.length > 1 && named.at(-1)!.includes('for context only') && named.at(-1)!.includes('"to": "📄 files"'), 'a later ask carries what was named before')
	assert(real.end('hello', long).userMessage.startsWith(MARK), 'a long answer with shape and no drawing goes back')
	assert(real.end(MARK + 'go back', long) === undefined, 'it goes back once only')
	await real.shows('the turn summed up', ([t]) => t.end && t.summary === 'answered')
	const two = await real.turn('again')
	assert(!two.message.content.includes('a visual canvas pane') && two.message.content.includes('CANVAS on'), 'later prompts carry only the CANVAS line')
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art: '- one\n- two\n- three' })).startsWith('NOT drawn'), 'a list is refused by the core')
	const art = '╭────────╮ asks  ╭────────╮\n│ <blue>client</blue> │━━━━━━▶│ <working>server</working> │\n╰────────╯       ╰────────╯\n<grow>████████</grow> 📄 <on-green> ok </on-green> <new>changed</new>'
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art, session: 'elsewhere', dir: '/tmp' })).startsWith('drawn as drawing 1'), 'a drawing is drawn, in this thread whatever the model sends')
	real.starts('d', DRAW, {})
	for (let k = 0; k < 5; k++) assert(real.ends('d' + k, DRAW, { drawn: true }) === undefined, 'a result that is not text carries no reminder')
	assert(real.ends('e', 'Read', 'text').output.startsWith('text\n\nCANVAS: drawing 1'), 'the reminder about a stale drawing rides on the next text result')
	assert(real.end('again', long).userMessage.includes('in progress'), 'a turn may not end on a part in progress')
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art: art.replace(/working>/g, 'green>'), redraw: 1 })).startsWith('redrawn'), 'a redraw keeps the number')
	assert(real.end('again', long) === undefined, 'an answer with a finished drawing passes')
	await real.shows('the drawing, and no row for the draw call', (turns) => turns[1]?.pictures[0]?.num === 1 && turns[1].pictures[0].title === 'Two boxes' && turns[1].calls.length === 0)

	// the switch: a plain message, as in Codex
	const before = named.length
	assert((await real.turn('canvas off')).message.content.startsWith('CANVAS off'), 'the canvas is switched off by a message')
	assert((await real.draw({ form: 'flow', title: 'Off', art })).startsWith('NOT drawn: the canvas is off'), 'nothing is drawn while it is off')
	real.starts('f', 'Read', { path: 'x' })
	assert(real.end('canvas off', 'ok.', 'cancelled') === undefined, 'a turn the human stopped is not sent back')
	await Bun.sleep(300)
	assert(real.page.seen.some((m) => m.off === true) && named.length === before, 'the page hears that the canvas is off, and nothing is named meanwhile')
	assert((await real.turn('canvas on')).message.content.startsWith('CANVAS on, 90 columns'), 'and switched on again')
	real.end('canvas on', 'The canvas is on.')
	real.page.ws!.send('{"cols":72}')
	await Bun.sleep(100)
	assert((await real.turn('narrower')).message.content.startsWith('CANVAS on, 72 columns'), 'a page that changes its width says so')
	real.end('narrower', '', 'cancelled')
	const state = await real.shows('every turn ended', (turns) => turns.length === 5 && turns.every((t) => t.end) && turns[2].calls.length === 0)
	assert(real.page.seen.findLast((m) => 'off' in m).off === false && state.model === "Amp's fast model" && state.lat.length > 0, 'the page knows how fast the rows were named, and that the model which was not allowed gave way to Amp\'s own')
	console.log('ok', real.page.url)
	if (process.argv[3] !== 'keep') process.exit(0)
	await real.turn('look')
	real.starts('k', 'Read', { path: 'a file that is being read right now' })
	await real.draw({ form: 'build', title: 'To look at', art: '<green>✔ parser</green> ━━▶ <working>… client</working> ━━▶ <grey>○ tests</grey>' })
}
