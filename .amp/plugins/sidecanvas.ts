// sidecanvas for Amp: the canvas is a web page in the thread's Portal tab (web app, orb or runner threads).
//
// canvas.py is used as it is, through its own commands (instruct, width, hook, mcp, gate). Beside Claude Code it
// learns its pane from herdr's variables and sees a live viewer through the viewer's pid and width files; here this
// file plays both: it names a pane per thread and is the viewer, so it writes those files itself.
//
//   bun .amp/plugins/sidecanvas.ts selftest [keep]    check it with fake Amp events (keep: leave the page up)
import type { PluginAPI } from '@ampcode/plugin'
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export const description = 'A canvas in the Portal tab where the agent presents its answers as drawings.'

const COLS = 100 // shortcut: a fixed drawing width and the page scales its font to fit; measure the tab when that reads badly
const PORT = 4747
const MARK = '[sidecanvas] '

export default function sidecanvas(amp: PluginAPI) {
	const dir = amp.system.cacheDirectory
	mkdirSync(dir, { recursive: true })
	const root = amp.system.workspaceRoot && amp.helpers.filePathFromURI(amp.system.workspaceRoot)
	const canvasPy = [join(import.meta.dir, '../../canvas.py'), join(import.meta.dir, 'canvas.py'), root && join(root, 'canvas.py')].find(
		(p) => p && existsSync(p),
	)
	if (!canvasPy) return amp.logger.log('sidecanvas: canvas.py not found, the canvas stays off')

	const py = (thread: string, cmd: string, input: unknown) =>
		Bun.spawnSync(['python3', canvasPy, cmd], {
			stdin: Buffer.from(JSON.stringify(input) + '\n'),
			env: { ...process.env, HERDR_ENV: '1', HERDR_PANE_ID: 'amp-' + thread, TMPDIR: dir },
		}).stdout.toString()
	const json = (s: string) => {
		try {
			return JSON.parse(s)
		} catch {
			return {}
		}
	}
	const context = (out: string): string => json(out).hookSpecificOutput?.additionalContext ?? ''

	// what canvas.py reads to find this thread's canvas and to see a viewer that is up
	const present = (thread: string) => {
		const canvas = join(dir, thread + '.canvas')
		writeFileSync(join(dir, `sidecanvas-amp-${thread}.json`), JSON.stringify({ canvas }))
		writeFileSync(canvas + '.pid', String(process.pid))
		writeFileSync(canvas + '.cols', String(COLS + 4)) // canvas.py keeps 4 columns for the terminal viewer's indent
		return { canvas, transcript_path: join(dir, thread + '.jsonl') }
	}

	const pictures = (thread: string) => {
		const latest = new Map<unknown, { t: number }>()
		let ops = ''
		try {
			ops = readFileSync(join(dir, thread + '.canvas'), 'utf8')
		} catch {}
		for (const line of ops.split('\n')) {
			const o = json(line)
			if (o.op === 'picture') latest.set(o.num ?? o.id, o)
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
				if (url.pathname !== '/ws') return new Response(PAGE, { headers: { 'content-type': 'text/html; charset=utf-8' } })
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
		const { canvas, transcript_path } = present(thread)
		const first = !existsSync(canvas + '-events') // Amp has no context for a whole session: the rules ride on a thread's first prompt
		py(thread, 'hook', { hook_event_name: 'UserPromptSubmit', transcript_path, prompt: event.message })
		// the prompt itself is not passed on: canvas.py would read "canvas on" as its herdr pane switch
		const content = [first ? context(py(thread, 'instruct', {})) : '', context(py(thread, 'width', { transcript_path }))].filter(Boolean).join('\n\n')
		return content ? { message: { content } } : {}
	})

	amp.on('agent.end', (event) => {
		const thread = event.thread.id
		const transcript_path = join(dir, thread + '.jsonl')
		if (event.status !== 'done' || !existsSync(join(dir, thread + '.canvas.pid'))) return
		const said = event.messages
			.filter((m: any) => m.role === 'assistant')
			.map((m: any) => m.content.filter((b: any) => b.type === 'text').map((b: any) => b.text).join('\n').trim())
			.filter(Boolean)
			.pop()
		const stop = { transcript_path, last_assistant_message: said ?? '', stop_hook_active: event.message.startsWith(MARK) }
		py(thread, 'hook', { hook_event_name: 'Stop', ...stop })
		const reason = json(py(thread, 'gate', stop)).reason
		if (reason) return { action: 'continue', userMessage: MARK + reason }
	})

	const tool = json(py('load', 'mcp', { jsonrpc: '2.0', id: 1, method: 'tools/list' })).result?.tools?.[0]
	if (!tool) return amp.logger.log('sidecanvas: canvas.py did not answer (is python3 here?), the canvas stays off')
	amp.registerTool({
		name: 'sidecanvas__draw',
		title: 'Draw on the canvas',
		defer: false,
		description: tool.description,
		inputSchema: tool.inputSchema,
		async execute(input, ctx) {
			const thread = ctx.thread.id
			const call = { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'draw', arguments: input } }
			const said = json(py(thread, 'mcp', call)).result?.content?.[0]?.text
			server?.publish(thread, pictures(thread))
			return said ?? 'NOT drawn: canvas.py did not answer. Put this content in your text answer instead.'
		},
	})
}

// The canvas page. Colours are canvas.py's terminal colours as hex; the tags are the ones its rules give the model.
const PAGE = String.raw`<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Canvas</title>
<style>
body{margin:0;padding:14px 16px 30vh;background:#16161a;color:#bcbcbc;line-height:normal;
  font-family:ui-monospace,"SF Mono",Menlo,"Cascadia Mono","DejaVu Sans Mono",monospace;
  font-size:min(14px,calc((100vw - 32px)/(__COLS__*.61)))}
.pic{margin:0 0 1.4em}
.head{color:#eee;font-weight:bold}
.head i{color:#585858;font-style:normal;font-weight:normal}
pre{margin:.3em 0 0;font:inherit;font-variant-ligatures:none}
.w2{display:inline-block;width:2ch;line-height:1}
.t-b{font-weight:bold}
.t-dim{color:#585858}
.t-working,.t-pulse{font-weight:bold;animation:pulse 1.2s linear infinite}
.t-working *,.t-pulse *{color:inherit!important}
@keyframes pulse{0%,100%{color:#ffaf00}25%,75%{color:#ffd75f}50%{color:#ffffaf}}
.fresh .t-grow{display:inline-block;animation:grow 1.2s linear both}
@keyframes grow{from{clip-path:inset(0 100% 0 0)}to{clip-path:inset(0)}}
.fresh .t-new{animation:flash .7s steps(1) 11}
@keyframes flash{0%{filter:brightness(2.4)}50%{filter:none}}
#state{position:fixed;right:10px;bottom:8px;color:#585858;font-size:11px}
</style>
<div id="pics"></div><div id="state"></div>
<script>
var NAMED={orange:'#ffaf00',blue:'#5fafff',green:'#87d787',purple:'#af87ff',cyan:'#5fd7d7',yellow:'#ffd75f',pink:'#ff87af',grey:'#bcbcbc',white:'#eeeeee',red:'#ff5f5f'}
var seen=null
// as canvas.py's TAG: anything else in angle brackets is text (List<str>, <html>)
var TAG=new RegExp('(</?(?:(?:on-)?(?:'+Object.keys(NAMED).join('|')+'|#[0-9a-f]{6})|b|dim|grow|new|working|pulse)>)')
function tint(n){return /^#[0-9a-f]{6}$/.test(n)?n:NAMED[n]}
// drawings come from a model: everything is escaped; an emoji takes exactly 2 columns, as the rules promise
function text(s){
  return s.replace(/[&<>]/g,function(c){return '&#'+c.charCodeAt(0)+';'})
    .replace(/(\p{Emoji_Presentation}|[^\x00-\x7f]️|[0-9#*]️⃣)/gu,'<span class="w2">$1</span>')
}
function row(line){
  var out='',open=0
  line.split(TAG).forEach(function(part,k){
    if(k%2==0){out+=text(part);return}
    if(part[1]=='/'){if(open){out+='</span>';open--}return}
    var t=part.slice(1,-1),bg=t.slice(0,3)=='on-'&&tint(t.slice(3)),fg=tint(t)
    out+='<span'+(bg?' style="background:'+bg+';color:#000;font-weight:bold"':fg?' style="color:'+fg+'"':' class="t-'+t.replace(/#/g,'')+'"')+'>'
    open++
  })
  while(open-->0)out+='</span>'
  return out
}
function show(pics){
  var first=!seen
  seen=seen||{}
  document.getElementById('pics').innerHTML=pics.length?pics.map(function(p){
    var fresh=!first&&!seen[p.id]
    seen[p.id]=1
    return '<div class="pic'+(fresh?' fresh':'')+'"><div class="head">◆ '+(p.num==null?'':p.num+' · ')+text(String(p.title||'picture'))+
      '<i>  '+text(String(p.form||''))+'</i></div><pre>'+(p.art||[]).map(function(a){return row(String(a))}).join('\n')+'</pre></div>'
  }).join(''):'<div class="head"><i>No drawings yet.</i></div>'
  scrollTo(0,document.body.scrollHeight)
}
function connect(){
  var state=document.getElementById('state')
  var ws=new WebSocket((location.protocol=='https:'?'wss://':'ws://')+location.host+'/ws'+location.search)
  ws.onopen=function(){state.textContent=''}
  ws.onmessage=function(e){show(JSON.parse(e.data))}
  // Amp closes portal WebSockets at each of its deploys
  ws.onclose=function(){state.textContent='reconnecting…';setTimeout(connect,1500)}
}
connect()
</script>`.replace('__COLS__', String(COLS))

if (import.meta.main && process.argv[2] === 'selftest') {
	const assert = (ok: unknown, what: string) => {
		if (!ok) throw new Error('selftest: ' + what)
	}
	const cache = mkdtempSync(join(tmpdir(), 'sidecanvas-amp-'))
	// a stand-in for the amp command, so the Portal link is this machine's port
	writeFileSync(join(cache, 'amp'), '#!/bin/sh\necho "http://localhost:$3"\n')
	chmodSync(join(cache, 'amp'), 0o755)
	process.env.PATH = cache + ':' + process.env.PATH
	const on: Record<string, Function> = {}
	const opened: string[] = []
	let draw: any
	const ctx = { thread: { id: 'T-selftest' }, ui: { perform: async (a: any) => void opened.push(a.args.url) } }
	sidecanvas({
		system: { cacheDirectory: cache, workspaceRoot: null },
		helpers: {},
		logger: { log: console.log },
		on: (name: string, handler: Function) => (on[name] = handler),
		onDispose() {},
		registerTool: (definition: any) => (draw = definition),
	} as any)
	const turn = (message: string) => on['agent.start']({ thread: ctx.thread, message }, ctx)
	const end = (message: string, said: string) =>
		on['agent.end']({ thread: ctx.thread, message, status: 'done', messages: [{ role: 'assistant', content: [{ type: 'text', text: said }] }] })
	const long = '## Plan\n' + '- a step that is long enough to count as a list item here\n'.repeat(12) + '## More\n' + 'word '.repeat(60)

	const one = await turn('hello')
	assert(one.message.content.includes('a visual canvas pane') && one.message.content.includes(`CANVAS on, ${COLS} columns`), 'first prompt carries the rules and the CANVAS line')
	assert(opened[0]?.includes('?t=T-selftest'), 'the Portal tab is opened on this thread')
	assert(end('hello', long).userMessage.startsWith(MARK), 'a long answer with shape and no drawing goes back')
	assert(end(MARK + 'go back', long) === undefined, 'it goes back once only')
	const two = await turn('again')
	assert(!two.message.content.includes('a visual canvas pane') && two.message.content.includes('CANVAS on'), 'later prompts carry only the CANVAS line')
	assert((await draw.execute({ form: 'flow', title: 'Two boxes', art: '- one\n- two\n- three' }, ctx)).startsWith('NOT drawn'), 'a list is refused by canvas.py')
	const art = '╭────────╮ asks  ╭────────╮\n│ <blue>client</blue> │━━━━━━▶│ <working>server</working> │\n╰────────╯       ╰────────╯\n<grow>████████</grow> 📄 <on-green> ok </on-green> <new>changed</new>'
	assert((await draw.execute({ form: 'flow', title: 'Two boxes', art }, ctx)).startsWith('drawn as drawing 1'), 'a drawing is drawn')
	assert(end('again', long).userMessage.includes('in progress'), 'a turn may not end on a part in progress')
	assert((await draw.execute({ form: 'flow', title: 'Two boxes', art: art.replace(/working>/g, 'green>'), redraw: 1 }, ctx)).startsWith('redrawn'), 'a redraw keeps the number')
	assert(end('again', long) === undefined, 'an answer with a finished drawing passes')
	const page = await fetch(opened[0])
	assert(page.ok && (await page.text()).includes('<title>Canvas</title>'), 'the page is served')
	const got: any[] = await new Promise((resolve) => (new WebSocket(opened[0].replace('http', 'ws').replace('/?', '/ws?')).onmessage = (e) => resolve(JSON.parse(String(e.data)))))
	assert(got.length === 1 && got[0].num === 1 && got[0].title === 'Two boxes', 'the page gets the drawing')
	console.log('ok', opened[0])
	if (process.argv[3] !== 'keep') process.exit(0)
	await draw.execute({ form: 'build', title: 'To look at', art: '<green>✔ parser</green> ━━▶ <working>… client</working> ━━▶ <grey>○ tests</grey>' }, ctx)
}
