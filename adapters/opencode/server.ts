// The opencode adapter, server half: opencode's plugin hooks, translated into the canvas's messages (core/protocol.py).
// The other half, tui.ts, shows the canvas in opencode's own terminal UI. package.json at the top of this repository names both.
//
//   bun adapters/opencode/server.ts selftest    check it with fake opencode events
//
// What is opencode's own:
// - The server runs in the background for every terminal and also without one, so a session has a canvas only once tui.ts
//   opened a panel for it. Until then it gets no rules and no draw tool.
// - The rules are added to every model request, not to the transcript: they survive a compaction and the human never sees
//   them. The CANVAS line is kept as metadata on the human's message and added to that message on every request, so
//   earlier messages read the same each time and the provider's prompt cache holds.
// - A go-back is a synthetic message, let in just before the session goes idle.
// - A subagent is a session of its own with a parent; it has no canvas.
// - The switch is the panel (/canvas). There is no message for it.
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DIR, ROOT, canvasOf, python, small, type Core } from './shared.ts'

const DRAW = 'sidecanvas_draw'
const PROGRESS = 'sidecanvas_progress'
const OURS = [DRAW, PROGRESS] // the canvas's own calls: they show as pictures, not as rows
const PATIENCE = 2500 // ms a session's first prompt waits for its panel to say how wide it is

const alive = (pid: number) => {
	try {
		return process.kill(pid, 0)
	} catch {
		return false
	}
}
const part = (text: string) => ({ type: 'text', text: '\n\n' + text }) // opencode joins text parts with nothing between them
const parts = (content: any) => (typeof content === 'string' ? [{ type: 'text', text: content }] : content ?? [])
const textOf = (content: any) => (typeof content === 'string' ? content : (content ?? []).filter((c: any) => c.type === 'text').map((c: any) => c.text).join('\n'))

export const adapter = (core: Core = python, dir = DIR) => ({
	id: 'sidecanvas',
	async setup(ctx: any) {
		mkdirSync(dir, { recursive: true })
		const brief = await core('rules', { extra: { tool_hint: ` (${DRAW})`, long_calls: true } })
		if (!brief.tool) return console.error('sidecanvas: the core did not answer (is python3 here?), the canvas stays off')
		const where = (session: string) => ({ session, dir, adapter: 'opencode' })
		const screen = (session: string) => {
			try {
				return JSON.parse(readFileSync(canvasOf(session, dir) + '.screen', 'utf8'))
			} catch {}
		}
		const known = (session: string) => existsSync(canvasOf(session, dir) + '.screen')

		// a panel opens when the human's first prompt is already on its way here
		const waited = new Set<string>()
		const panel = async (session: string) => {
			if (waited.has(session)) return
			waited.add(session)
			if (!readdirSync(dir).some((f) => f.startsWith('tui-') && alive(Number(f.slice(4))))) return // no terminal: opencode run, the web app
			if ((await ctx.session.get({ sessionID: session })).parentID) return
			for (const end = Date.now() + PATIENCE; Date.now() < end && !(screen(session)?.up && screen(session).cols); ) await Bun.sleep(50)
		}

		const again = new Set<string>() // sessions whose running turn was sent back
		await ctx.session.hook('prompt', async (e: any) => {
			await panel(e.sessionID)
			if (!known(e.sessionID)) return
			again.delete(e.sessionID)
			const line = (await core('prompt', { ...where(e.sessionID), text: e.prompt.text })).context
			if (line) e.metadata = { ...e.metadata, sidecanvas: line }
		})
		await ctx.session.hook('context', (e: any) => {
			if (!known(e.sessionID)) return void OURS.forEach((name) => delete e.tools[name])
			e.system.push(part(brief.text))
			for (const m of e.messages) if (m.metadata?.sidecanvas) m.content = [...parts(m.content), part(m.metadata.sidecanvas)]
		})
		await ctx.session.hook('experimental.idle', async (e: any) => {
			if (!known(e.sessionID)) return
			if (e.background.some((b: any) => b.kind === 'subagent' && b.sessionID === e.sessionID)) return // its answer wakes the session: the turn goes on
			const said = (await ctx.session.context({ sessionID: e.sessionID })).findLast((m: any) => m.type === 'assistant')
			const reason = (await core('turn-end', { ...where(e.sessionID), text: textOf(said?.content), again: again.delete(e.sessionID) })).go_back
			if (!reason) return
			again.add(e.sessionID)
			await ctx.session.synthetic({ sessionID: e.sessionID, text: reason, description: 'The canvas asks for a drawing' })
		})

		const call = (e: any) => ({ ...where(e.sessionID), id: e.id, name: e.tool })
		await ctx.tool.hook('execute.before', (e: any) => {
			// not waited for: the tool must not start later because of the canvas
			if (!OURS.includes(e.tool) && known(e.sessionID)) void core('tool', { ...call(e), phase: 'start', input: e.input, long: e.tool === 'question' })
		})
		await ctx.tool.hook('execute.after', async (e: any) => {
			if (!known(e.sessionID)) return
			const done = e.status === 'completed'
			const ok = done && !(e.result.metadata?.exit > 0) // a shell command that failed is still "completed"
			const output = done ? textOf(e.result.content) : e.error.message
			const note = (await core('tool', { ...call(e), phase: 'end', ok, output, command: e.input?.command, own: OURS.includes(e.tool) })).context
			if (note && done) e.result = { ...e.result, content: [...parts(e.result.content), part(note)] }
		})
		const offer = (editor: any, name: string, tool: any) =>
			tool &&
			editor.add({
				name,
				description: tool.description,
				input: tool.inputSchema,
				options: { namespace: 'sidecanvas', codemode: false },
				execute: async (input: any, at: any) => ({
					content: (await core(name, { ...input, ...where(at.sessionID) })).text ?? 'NOT drawn: the canvas did not answer. Put this content in your text answer instead.',
				}),
			})
		await ctx.tool.transform((editor: any) => (offer(editor, 'progress', brief.progress), offer(editor, 'draw', brief.tool)))

		const stop = new AbortController()
		void (async () => {
			try {
				for await (const { type, data } of ctx.event.subscribe({ types: ['session.execution.failed', 'session.execution.interrupted', 'permission.asked'], signal: stop.signal })) {
					if (!waited.has(data.sessionID) || !known(data.sessionID)) continue // events of every project come here; its own plugin instance heard the prompt
					if (type === 'permission.asked') {
						if (data.source?.type === 'tool') void core('tool', { ...where(data.sessionID), id: data.source.id, name: data.action, phase: 'ask' })
					} else if (data.reason !== 'superseded') {
						again.delete(data.sessionID)
						void core('turn-end', { ...where(data.sessionID), aborted: true, ...(data.error ? { text: data.error.message ?? 'The turn ended on an error.' } : {}) })
					}
				}
			} catch (e) {
				if (!stop.signal.aborted) console.error('sidecanvas: opencode\'s events ended:', e)
			}
		})()
		return () => stop.abort()
	},
})

export default adapter()

if (import.meta.main && process.argv[2] === 'selftest') {
	const assert = (ok: unknown, what: string) => {
		if (!ok) throw new Error('selftest: ' + what)
	}
	const dir = mkdtempSync(join(tmpdir(), 'sidecanvas-opencode-'))

	// a fake opencode around the plugin: its hooks, its draw tool, and the messages it was asked to let in
	const load = async (core?: Core, parentID?: string) => {
		const on: Record<string, Function> = {}
		const sent: any[] = []
		const events: any[] = []
		let wake = () => {}
		let tool: any, progress: any
		let said = ''
		const hook = async (name: string, handler: Function) => void (on[name] = handler)
		const stop = await adapter(core, dir).setup({
			session: { hook, get: async () => ({ parentID }), context: async () => [{ type: 'user', text: 'x' }, { type: 'assistant', content: [{ type: 'reasoning', text: 'hm' }, { type: 'text', text: said }] }], synthetic: async (m: any) => sent.push(m) },
			tool: { hook, transform: async (edit: Function) => edit({ add: (t: any) => (t.name === 'draw' ? (tool = t) : (progress = t)) }) },
			event: {
				async *subscribe({ signal }: any) {
					while (!signal.aborted) {
						while (events.length) yield events.shift()
						await new Promise<void>((resolve) => ((wake = resolve), signal.addEventListener('abort', resolve)))
					}
				},
			},
		})
		return {
			tool, progress: () => progress, sent, stop: stop as () => void,
			prompt: async (sessionID: string, text: string) => {
				const e: any = { sessionID, prompt: { text } }
				await on.prompt(e)
				return e.metadata
			},
			request: (sessionID: string, metadata: any) => {
				const e: any = { sessionID, system: [], tools: { [DRAW]: {}, [PROGRESS]: {}, read: {} }, messages: [{ role: 'user', metadata, content: [{ type: 'text', text: 'hello' }] }, { role: 'assistant', content: [] }] }
				on.context(e)
				return e
			},
			starts: (sessionID: string, id: string, tool: string, input: object) => on['execute.before']({ sessionID, id, tool, input }),
			ends: async (sessionID: string, id: string, tool: string, content: string, more: object = {}) => {
				const e: any = { sessionID, id, tool, input: {}, status: 'completed', result: { content, metadata: { exit: 0 } }, ...more }
				await on['execute.after'](e)
				return e
			},
			idle: (sessionID: string, text: string, background: object[] = []) => ((said = text), on['experimental.idle']({ sessionID, background })),
			event: async (type: string, data: object) => (events.push({ type, data }), wake(), await Bun.sleep(200)),
		}
	}
	const up = (session: string, cols = 90) => python('screen', { session, dir, adapter: 'opencode', up: true, cols, pid: process.pid })
	const kinds = (session: string) => readFileSync(canvasOf(session, dir) + '-events', 'utf8').trim().split('\n').map((l) => JSON.parse(l))

	// the shared scripted session: this adapter must say exactly its messages, and hand opencode the answers in opencode's shape
	const script: { message: string; in: any; out: any }[] = JSON.parse(readFileSync(join(ROOT, 'tests/session.json'), 'utf8'))
	const canned = [...script]
	const said: { message: string; in: any }[] = []
	await up('script')
	const scripted = await load(async (message, msg: any) => {
		const { session, dir, adapter, ...rest } = msg
		said.push({ message, in: rest })
		const k = canned.findIndex((s) => s.message === message)
		return k < 0 ? {} : canned.splice(k, 1)[0].out
	})
	const answers: any[] = []
	for (const { message, in: i } of script.slice(1)) {
		if (message === 'prompt') answers.push(scripted.request('script', await scripted.prompt('script', i.text)))
		if (message === 'draw') answers.push((await scripted.tool.execute(i, { sessionID: 'script' })).content)
		if (message === 'tool') answers.push(i.phase === 'end' ? (await scripted.ends('script', i.id, i.name, i.output)).result.content : scripted.starts('script', i.id, i.name, i.input))
		if (message === 'turn-end') answers.push(await scripted.idle('script', i.text))
	}
	assert(said.length === script.length, 'it says as many messages as the script has: ' + said.map((m) => m.message))
	script.forEach((step, k) => {
		const same = said[k].message === step.message && Object.entries(step.in).every(([key, value]) => JSON.stringify(said[k].in[key]) === JSON.stringify(value))
		assert(same, `message ${k} is the scripted ${step.message}: ${JSON.stringify(said[k])}`)
	})
	const [request, refused, drawn, redrawn, , ended] = answers
	assert(scripted.tool.description === script[0].out.tool.description && scripted.tool.options.namespace + '_' + scripted.tool.name === DRAW, "the draw tool carries the core's description")
	assert(request.system[0].text === '\n\n' + script[0].out.text && request.messages[0].content[1].text === '\n\n' + script[1].out.context && request.messages[1].content.length === 0, 'a request carries the rules, and the CANVAS line on its own prompt')
	assert(refused === script[2].out.text && drawn === script[3].out.text && redrawn === script[4].out.text, "a draw call answers with the core's text")
	assert(ended.length === 2 && ended[1].text === '\n\n' + script[6].out.context, "a result carries the core's reminder")
	assert(scripted.sent.length === 1 && scripted.sent[0].text === script[7].out.go_back, 'a go-back is one synthetic message')
	scripted.stop()

	// against the real core
	const real = await load()
	const long = '## Plan\n' + '- a step that is long enough to count as a list item here\n'.repeat(12) + '## More\n' + 'word '.repeat(60)
	let since = Date.now()
	assert((await real.prompt('nobody', 'hello')) === undefined && Date.now() - since < 1000, 'without a terminal a prompt does not wait')
	const bare = real.request('nobody', undefined)
	assert(!bare.tools[DRAW] && !bare.tools[PROGRESS] && bare.tools.read && bare.system.length === 0, 'a session without a panel gets no rules and no tool of the canvas')
	await real.idle('nobody', long)
	assert(real.sent.length === 0 && !existsSync(canvasOf('nobody', dir) + '-events'), 'and nothing of it is recorded')
	writeFileSync(join(dir, 'tui-' + process.pid), '')
	setTimeout(() => up('s'), 300)
	const line = await real.prompt('s', 'hello')
	assert(line.sidecanvas.startsWith('CANVAS on, 90 columns'), 'the first prompt waits for the panel that is opening')
	assert(real.request('s', line).system[0].text.includes(`draw tool (${DRAW}). It takes`), 'the rules name the tool')
	const child = await load(undefined, 'a-parent')
	since = Date.now()
	assert((await child.prompt('sub', 'x')) === undefined && Date.now() - since < 1000, 'a subagent has no canvas and is not waited for')
	child.stop()
	real.starts('s', 'a', 'shell', { command: 'false' })
	await real.event('permission.asked', { sessionID: 's', action: 'shell', source: { type: 'tool', id: 'a' } })
	await real.ends('s', 'a', 'shell', 'Exit code: 1', { result: { content: 'Exit code: 1', metadata: { exit: 1 } } })
	await real.ends('s', 'b', 'read', '', { status: 'error', result: undefined, error: { message: 'no such file' } })
	assert(kinds('s').filter((e) => e.kind === 'tool-end').every((e) => e.ok === false) && kinds('s').some((e) => e.kind === 'tool-ask' && e.id === 'a'), 'failed calls and a permission request are recorded')
	await real.idle('s', long, [{ kind: 'subagent', sessionID: 's' }])
	assert(real.sent.length === 0, 'the turn goes on while its subagent works')
	await real.idle('s', long)
	await real.idle('s', long)
	assert(real.sent.length === 1, 'a long answer with shape and no drawing goes back, once')
	await real.prompt('s', 'again')
	assert((await real.tool.execute({ form: 'flow', title: 'Two', art: 'A ━▶ B', session: 'elsewhere' }, { sessionID: 's' })).content.startsWith('drawn as drawing 1'), 'a drawing is drawn, in this session whatever the model sends')
	assert((await real.progress().execute({ art: '<fill done/of>████</fill>' }, { sessionID: 's' })).content.startsWith('kept for your command') && scripted.progress() === undefined, "a command's picture has a tool of its own, where the core hands one out")
	await real.idle('s', long)
	assert(real.sent.length === 1, 'an answer with a drawing passes')
	await real.prompt('s', 'stop me')
	await real.event('session.execution.interrupted', { sessionID: 's', reason: 'user' })
	assert(kinds('s').at(-1).aborted === true && !('text' in kinds('s').at(-1)), 'an interrupted turn ends')
	await python('screen', { session: 's', dir, adapter: 'opencode', up: false })
	assert((await real.prompt('s', 'x')).sidecanvas.startsWith('CANVAS off'), 'a closed panel is a canvas that is off')
	real.stop()

	const m = (id: string, released: number, providerID = 'p') => ({ id, providerID, enabled: true, time: { released } })
	assert(small([m('big', 9), m('x-haiku-4', 1), m('x-haiku-5', 5), m('y-flash', 9, 'q')], { providerID: 'p', id: 'big' }) === 'p/x-haiku-5', 'the namer is the newest small model of the same provider')
	assert(small([m('gemini-pro', 1)], { providerID: 'p', id: 'big' }) === 'p/big' && small([]) === '', 'or the model of the session')
	rmSync(dir, { recursive: true })
	console.log('ok')
	process.exit(0)
}
