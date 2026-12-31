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
//   The page says how wide it is. What it shows comes from `core/rows.py feed`, one process per thread.
// - Rows are named by Claude Code's namer, as on a laptop (0.5s an answer; through Amp's own models it took 1.5s to 12s).
//   Amp keeps a linked subscription out of orbs, so the human puts a token for it into the orb's secrets, as
//   CC_OAUTH_TOKEN. Without it the canvas shows drawings and turns, and no rows.
// - A go-back is a new turn started by the plugin; it is marked so that it is sent only once.
// - A Task subagent's tool calls arrive as the thread's own; they are told apart by the thread's messages and get no row.
// - The switch is the message "canvas off" or "canvas on". There is no pull request bar.
import type { PluginAPI } from '@ampcode/plugin'
import { appendFileSync, chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const ROOT = join(import.meta.dir, '../..')
const COLS = 84 // a drawing's room until the page has said how wide it is
const PORT = 4747
const MARK = '[sidecanvas] '
const DRAW = 'sidecanvas__draw'
const PROGRESS = 'sidecanvas__progress'
const OURS = [DRAW, PROGRESS] // the canvas's own calls: they show as pictures, not as rows
const SWITCH = /^\s*\/?canvas\s+(on|off)\s*$/i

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
	const brief = core('rules', { extra: { tool_hint: ' (its name ends in __draw)', long_calls: true } })
	if (!brief.tool) return amp.logger.log('sidecanvas: the core did not answer (is python3 here?), the canvas stays off')
	const page = readFileSync(join(ROOT, 'viewers/web.html'), 'utf8')

	// what a thread is to the canvas, kept as empty files so that it outlives this process
	const mark = (thread: string, what: 'briefed' | 'off') => join(dir, `${thread}.${what}`)
	const known = (thread: string) => existsSync(mark(thread, 'briefed')) // it has a canvas
	const off = (thread: string) => existsSync(mark(thread, 'off'))
	const widths = new Map<string, number>()
	// up for as long as this process serves the page, and down while the canvas is switched off
	const screen = (thread: string) => core('screen', { ...where(thread), up: !off(thread), cols: widths.get(thread) ?? COLS, pid: process.pid })

	// the namer is Claude Code's, given a token from `claude setup-token` among the orb's secrets; the command is installed if missing
	const token = process.env.CC_OAUTH_TOKEN
	const claude = async () => Bun.which('claude') ?? ((await Bun.spawn(['npm', 'install', '-g', '@anthropic-ai/claude-code'], { stdout: 'ignore', stderr: 'ignore' }).exited) === 0 && Bun.which('claude'))
	const namer: Promise<string[]> = token ? claude().then((found) => (found ? ['claude-code'] : []), () => []) : Promise.resolve([])

	// what the page shows: `rows.py feed` prints it, one line each time it changes
	const feeds = new Map<string, { p?: any; last: string }>()
	const feed = (thread: string) => {
		if (feeds.has(thread) || off(thread) || !known(thread)) return
		const f: { p?: any; last: string } = { last: '' }
		feeds.set(thread, f)
		;(async () => {
			const whose = await namer
			if (feeds.get(thread) !== f) return // switched off meanwhile
			const p = (f.p = Bun.spawn(['python3', join(ROOT, 'core/rows.py'), 'feed', join(dir, thread + '.canvas'), ...whose], {
				env: { ...process.env, ...(token ? { CLAUDE_CODE_OAUTH_TOKEN: token } : {}) },
				stdout: 'pipe',
				stderr: 'ignore',
			}))
			const decoder = new TextDecoder()
			let rest = ''
			for await (const chunk of p.stdout) {
				const lines = (rest + decoder.decode(chunk, { stream: true })).split('\n')
				rest = lines.pop()!
				for (const line of lines) server?.publish(thread, (f.last = line))
			}
			if (feeds.get(thread) === f) feeds.delete(thread)
		})()
	}
	const flip = (thread: string, on: boolean) => {
		if (on) rmSync(mark(thread, 'off'), { force: true })
		else {
			writeFileSync(mark(thread, 'off'), '')
			feeds.get(thread)?.p?.kill() // nothing is named while nobody looks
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
				// a page that names no thread gets no socket: subscribing it to nothing throws, and that ends the plugin
				return thread && srv.upgrade(req, { data: { thread } }) ? undefined : new Response('not a websocket', { status: 400 })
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
		for (const f of feeds.values()) f.p?.kill()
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
	// a Task subagent's calls come with the parent's thread and nothing that tells them apart; the canvas shows this
	// agent's calls only, and those are the ones the thread's own last messages hold. Asked once per call, about 0.3s.
	const mine = new Map<string, Promise<boolean>>()
	const own = (id: string, ctx: any) => {
		const asked = mine.get(id) ?? Promise.resolve(ctx.thread.messages({ from: 'end', limit: 5 })).then(
			(messages) => JSON.stringify(messages).includes(id),
			(e) => (amp.logger.log('sidecanvas: could not tell whose call this is, no row for it:', String(e)), false),
		)
		mine.set(id, asked)
		return asked
	}
	amp.on('tool.call', (event, ctx) => {
		const thread = event.thread.id
		// not waited for: the tool must not start later because of the canvas
		if (!OURS.includes(event.tool) && watched(thread)) own(event.toolUseID, ctx).then((yes) => yes && core('tool', { ...where(thread), id: event.toolUseID, phase: 'start', name: event.tool, input: event.input }))
		return { action: 'allow' }
	})
	const owed = new Map<string, string>()
	amp.on('tool.result', async (event, ctx) => {
		const thread = event.thread.id
		if (!watched(thread)) return
		const yes = await own(event.toolUseID, ctx)
		mine.delete(event.toolUseID)
		if (!yes) return
		const ok = event.status === 'done' && !(Number((event.output as any)?.exitCode) > 0) // a shell command that failed is still "done" to Amp
		const said = core('tool', { ...where(thread), id: event.toolUseID, phase: 'end', name: event.tool, ok, output: event.output ?? event.error, own: OURS.includes(event.tool) })
		// the reminder to update a drawing that went stale rides on the next result that carries text: plain, or a shell's {output}
		const note = said.context ?? owed.get(thread)
		if (!note) return
		const out: any = event.output
		const text = typeof out === 'string' ? out : out?.output
		if (event.status !== 'done' || typeof text !== 'string') return void owed.set(thread, note)
		owed.delete(thread)
		return { status: 'done', output: typeof out === 'string' ? text + '\n\n' + note : { ...out, output: text + '\n\n' + note } }
	})

	const offer = (name: string, title: string, message: string, tool: any) =>
		tool &&
		amp.registerTool({
			name,
			title,
			defer: false,
			description: tool.description,
			inputSchema: tool.inputSchema,
			async execute(input, ctx) {
				const said = core(message, { ...input, ...where(ctx.thread.id) }).text
				return said ?? 'NOT drawn: the canvas did not answer. Put this content in your text answer instead.'
			},
		})
	offer(DRAW, 'Draw on the canvas', 'draw', brief.tool)
	offer(PROGRESS, "Show a command's progress", 'progress', brief.progress)
}

if (import.meta.main && process.argv[2] === 'selftest') {
	const assert = (ok: unknown, what: string) => {
		if (!ok) throw new Error('selftest: ' + what)
	}
	const cache = mkdtempSync(join(tmpdir(), 'sidecanvas-amp-'))
	// stand-ins on the PATH. For the amp command: the Portal link is this machine's port
	writeFileSync(join(cache, 'amp'), '#!/bin/sh\necho "http://localhost:$3"\n')
	// for the claude command, as the namer runs it: it answers each event by rule
	writeFileSync(join(cache, 'claude'), `#!/usr/bin/env python3
import sys, json
def answer(e):
    if "prompt" in e: return {"i": e["i"], "title": "Said hello"}
    if e.get("tool") == "todo_write": return {"i": e["i"], "chain": ["plan", "build", "check"], "at": 1}
    if "tool" in e: return {"i": e["i"], "to": "📄 files", "color": "blue", "label": "reads " + str(e["input"].get("path"))}
    if "stop" in e: return {"i": e["i"], "summary": "answered"}
    return {"i": e["i"], "note": "read" if e["ok"] else "no such file"}
for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    open(sys.argv[0] + ".asked", "a").write(text + "\\n")
    print(json.dumps({"type": "result", "result": "\\n".join(json.dumps(answer(json.loads(row))) for row in text.splitlines())}), flush=True)
`)
	chmodSync(join(cache, 'amp'), 0o755)
	chmodSync(join(cache, 'claude'), 0o755)
	process.env.PATH = cache + ':' + process.env.PATH

	// a fake Amp around the plugin: what it registered, and a page that opens when the plugin asks for one
	const load = (thread: string, core?: Core) => {
		const on: Record<string, Function> = {}
		const page = { url: '', seen: [] as any[], ws: undefined as WebSocket | undefined }
		let draw: any, progress: any
		const perform = async (a: any) => {
			page.url = a.args.url
			if (page.ws) return
			page.ws = new WebSocket(page.url.replace('http', 'ws').replace('/?', '/ws?'))
			page.ws.onopen = () => page.ws!.send('{"cols":90}')
			page.ws.onmessage = (e) => page.seen.push(JSON.parse(String(e.data)))
		}
		const asked: string[] = [] // the tool calls this thread's own agent made; a subagent's (ids starting with sub) are not among its messages
		const ctx = { thread: { id: thread, messages: async () => asked }, ui: { perform } }
		sidecanvas({
			system: { cacheDirectory: cache, workspaceRoot: null },
			logger: { log: console.log },
			on: (name: string, handler: Function) => (on[name] = handler),
			onDispose() {},
			registerTool: (definition: any) => (definition.name === DRAW ? (draw = definition) : (progress = definition)),
		} as any, core)
		const call = (toolUseID: string, tool: string, input: object) => (toolUseID.startsWith('sub') || asked.push(toolUseID), { thread: ctx.thread, toolUseID, tool, input })
		return {
			page,
			turn: (message: string) => on['agent.start']({ thread: ctx.thread, message }, ctx),
			end: (message: string, said: string, status = 'done') => on['agent.end']({ thread: ctx.thread, message, status, messages: [{ role: 'assistant', content: [{ type: 'text', text: said }] }] }),
			draw: (input: object) => draw.execute(input, ctx),
			tool: () => draw,
			progress: (input: object) => progress.execute(input, ctx),
			tools: () => [draw, progress].map((t) => t?.name),
			starts: (id: string, tool: string, input: object) => on['tool.call'](call(id, tool, input), ctx),
			ends: (id: string, tool: string, output: unknown, status = 'done') => on['tool.result']({ ...call(id, tool, {}), status, output }, ctx),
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
		if (step.message === 'tool') answers.push(await (step.in.phase === 'end' ? scripted.ends(step.in.id, step.in.name, step.in.output) : scripted.starts(step.in.id, step.in.name, step.in.input)))
		if (step.message === 'turn-end') answers.push(scripted.end(step.in.again ? MARK + 'go back' : 'a prompt', step.in.text))
	}
	assert(said.length === script.length, 'it says as many messages as the script has: ' + said.map((m) => m.message))
	script.forEach((step, k) => {
		const same = said[k].message === step.message && Object.entries(step.in).every(([key, value]) => JSON.stringify(said[k].in[key]) === JSON.stringify(value))
		assert(same, `message ${k} is the scripted ${step.message}: ${JSON.stringify(said[k])}`)
	})
	const [tool, prompt, refused, drawn, redrawn, started, ended, back, done] = answers
	assert(tool.name === DRAW && tool.description === script[0].out.tool.description, "the draw tool carries the core's description")
	assert(prompt.message.content === script[0].out.text + '\n\n' + script[1].out.context, 'the first prompt carries the rules and the CANVAS line')
	assert(refused === script[2].out.text && drawn === script[3].out.text && redrawn === script[4].out.text, "a draw call answers with the core's text")
	assert(started.action === 'allow' && ended.output === script[6].in.output + '\n\n' + script[6].out.context, "a call is let through, and its result carries the core's reminder")
	assert(back.action === 'continue' && back.userMessage === MARK + script[7].out.go_back && done === undefined, 'a go-back is a marked new turn, sent once')

	// without a token for the namer there are turns and drawings, and no rows
	const plain = load('T-plain')
	await plain.turn('hello')
	plain.starts('a', 'Read', { path: 'README.md' })
	plain.end('hello', 'Hi.')
	const bare = await plain.shows('a turn that ended', ([t]) => t.end)
	assert(bare.turns[0].calls.length === 0 && bare.model === 'no namer', 'no token, no rows')

	// against the real core, with a token: the same session draws, its tool calls become named rows, and the page gets all of it
	process.env.CC_OAUTH_TOKEN = 'a-test-token'
	const real = load('T-selftest')
	const long = '## Plan\n' + '- a step that is long enough to count as a list item here\n'.repeat(12) + '## More\n' + 'word '.repeat(60)
	const one = await real.turn('hello')
	assert(one.message.content.includes('a visual canvas pane') && one.message.content.includes('CANVAS on, 90 columns'), "the first prompt carries the rules, and the CANVAS line with the page's own width")
	assert(one.message.content.includes('(its name ends in __draw). It takes') && !one.message.content.includes('shell command does the same'), "the rules carry this adapter's own lines only")
	assert(real.page.url.includes('?t=T-selftest'), 'the Portal tab is opened on this thread')
	const served = await fetch(real.page.url)
	assert(served.ok && (await served.text()).includes('<title>Canvas</title>'), 'the page is served')
	const let_in = await new Promise((done) => {
		const nobody = new WebSocket(real.page.url.replace(/^http/, 'ws').replace(/\/\?t=.*/, '/ws'))
		nobody.onopen = () => done(true)
		nobody.onclose = nobody.onerror = () => done(false)
	})
	assert(!let_in && (await fetch(real.page.url)).ok, 'a page that names no thread gets no socket, and the plugin lives on')
	assert(real.starts('a', 'Read', { path: 'README.md' }).action === 'allow' && real.starts('b', 'Read', { path: 'gone.md' }).action === 'allow', 'a tool call is let through')
	real.starts('sub1', 'shell_command', { command: 'echo from a subagent' })
	assert((await real.ends('sub1', 'shell_command', { output: 'x', exitCode: 0 })) === undefined, "a subagent's call is let through")
	await real.shows('two running calls, and no row for the subagent\'s', ([t]) => t.title === 'Said hello' && t.calls.length === 2 && t.calls[1].draw?.label === 'reads gone.md' && t.calls[0].end === null && t.calls[0].tool === 'Read')
	assert((await real.ends('a', 'Read', { text: 'file' })) === undefined && (await real.ends('b', 'shell_command', { output: 'cat: no such file', exitCode: 1 })) === undefined, 'a result is left as it is')
	real.starts('c', 'todo_write', {})
	await real.shows('how the calls ended, and the plan', ([t]) => t.calls[0].ok === true && t.calls[0].note === 'read' && t.calls[1].ok === false && t.calls[1].note === 'no such file' && t.chain?.nodes.length === 3)
	assert(readFileSync(join(cache, 'claude.asked'), 'utf8').includes('"path": "README.md"'), "the rows are named by Claude Code's namer")
	assert(real.end('hello', long).userMessage.startsWith(MARK), 'a long answer with shape and no drawing goes back')
	assert(real.end(MARK + 'go back', long) === undefined, 'it goes back once only')
	await real.shows('the turn summed up', ([t]) => t.end && t.summary === 'answered')
	const two = await real.turn('again')
	assert(!two.message.content.includes('a visual canvas pane') && two.message.content.includes('CANVAS on'), 'later prompts carry only the CANVAS line')
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art: '- one\n- two\n- three' })).startsWith('NOT drawn'), 'a list is refused by the core')
	const art = '╭────────╮ asks  ╭────────╮\n│ <blue>client</blue> │━━━━━━▶│ <working>server</working> │\n╰────────╯       ╰────────╯\n<grow>████████</grow> 📄 <on-green> ok </on-green> <new>changed</new>'
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art, session: 'elsewhere', dir: '/tmp' })).startsWith('drawn as drawing 1'), 'a drawing is drawn, in this thread whatever the model sends')
	assert(String(real.tools()) === String([DRAW, PROGRESS]) && String(scripted.tools()) === String([DRAW, undefined]), 'a core that hands out the progress tool gets it registered')
	assert((await real.progress({ art: '<fill done/of>████</fill> <show now>…</show>' })).startsWith('kept for your command') && (await real.progress({ art: '… building' })).startsWith('NOT drawn: a progress picture'), "a command's picture has a tool of its own")
	real.starts('d', DRAW, {})
	for (let k = 0; k < 5; k++) assert((await real.ends('d' + k, DRAW, { drawn: true })) === undefined, 'a result that is not text carries no reminder')
	const reminded = (await real.ends('e', 'shell_command', { output: 'text', exitCode: 0 })).output
	assert(reminded.output.startsWith('text\n\nCANVAS: drawing 1') && reminded.exitCode === 0, 'the reminder about a stale drawing rides on the next result with text')
	for (let k = 5; k < 9; k++) await real.ends('d' + k, DRAW, { drawn: true })
	assert((await real.ends('g', 'Read', 'plain')).output.startsWith('plain\n\nCANVAS: drawing 1'), 'on plain text as well')
	assert(real.end('again', long).userMessage.includes('in progress'), 'a turn may not end on a part in progress')
	assert((await real.draw({ form: 'flow', title: 'Two boxes', art: art.replace(/working>/g, 'green>'), redraw: 1 })).startsWith('redrawn'), 'a redraw keeps the number')
	assert(real.end('again', long) === undefined, 'an answer with a finished drawing passes')
	await real.shows('the drawing, and no row for the draw call', (turns) => turns[1]?.pictures[0]?.num === 1 && turns[1].pictures[0].title === 'Two boxes' && turns[1].calls.length === 0)

	// the switch: a plain message, as in Codex
	assert((await real.turn('canvas off')).message.content.startsWith('CANVAS off'), 'the canvas is switched off by a message')
	assert((await real.draw({ form: 'flow', title: 'Off', art })).startsWith('NOT drawn: the canvas is off'), 'nothing is drawn while it is off')
	real.starts('f', 'Read', { path: 'x' })
	assert(real.end('canvas off', 'ok.', 'cancelled') === undefined, 'a turn the human stopped is not sent back')
	await Bun.sleep(300)
	assert(real.page.seen.some((m) => m.off === true), 'the page hears that the canvas is off')
	assert((await real.turn('canvas on')).message.content.startsWith('CANVAS on, 90 columns'), 'and switched on again')
	real.end('canvas on', 'The canvas is on.')
	real.page.ws!.send('{"cols":72}')
	await Bun.sleep(100)
	assert((await real.turn('narrower')).message.content.startsWith('CANVAS on, 72 columns'), 'a page that changes its width says so')
	real.end('narrower', '', 'cancelled')
	// a command's progress: the picture is kept for its call, the command writes its values to the file the tool named, and the page gets it filled in
	await real.turn('slow')
	const kept = await real.draw({ form: 'bars', title: 'Progress', art: '<fill done/of>████</fill> <show now>…</show>' })
	assert(kept.startsWith('kept for your command'), 'a picture of a command\'s progress is kept for that command')
	real.starts('h', 'shell_command', { command: 'sh slow.sh' })
	appendFileSync(kept.match(/>> (\S+)/)![1], 'done=2 of=4 now=two\n')
	await real.shows('the picture on its call, filled in', (turns) => turns[5].calls.some((c: any) => c.end === null && c.art?.[0].startsWith('██<#444444>██</#444444> two')))
	await real.ends('h', 'shell_command', { output: 'x', exitCode: 0 })
	real.end('slow', '', 'cancelled')
	const state = await real.shows('every turn ended', (turns) => turns.length === 6 && turns.every((t) => t.end) && turns[2].calls.length === 0)
	assert(real.page.seen.findLast((m) => 'off' in m).off === false && state.model === (process.env.CANVAS_MODEL ?? 'haiku') && state.lat.length > 0, 'the page knows who named the rows and how fast')
	console.log('ok', real.page.url)
	if (process.argv[3] !== 'keep') process.exit(0)
	await real.turn('look')
	real.starts('k', 'Read', { path: 'a file that is being read right now' })
	await real.draw({ form: 'build', title: 'To look at', art: '<green>✔ parser</green> ━━▶ <working>… client</working> ━━▶ <grey>○ tests</grey>' })
	const live = (await real.draw({ form: 'bars', title: 'Progress', art: '<tint s1>● parse</tint>  <tint s2>● build</tint>  <tint s3>● test</tint>\n<blue><fill done/of>████████████████████████</fill></blue> <show done>0</show> of 3   <pick done/of>○◔◑◕●</pick>' })).match(/>> (\S+)/)![1]
	real.starts('l', 'shell_command', { command: 'a command that reports its progress' })
	appendFileSync(live, 'done=1 of=3 s1=green s2=working s3=grey\n')
}
