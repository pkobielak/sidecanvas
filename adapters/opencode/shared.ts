// What the two halves of the opencode adapter share: where a session's files are, and the way into the core.
import { homedir } from 'node:os'
import { join } from 'node:path'

export const ROOT = join(import.meta.dir, '../..')
export const DIR = join(process.env.XDG_DATA_HOME || join(homedir(), '.local/share'), 'sidecanvas', 'opencode')
export const canvasOf = (session: string, dir = DIR) => join(dir, session.replace(/[^\w.-]/g, '') + '.canvas') // as core/store.py names it

export type Core = (message: string, msg: object) => Promise<any>

// one message of the contract: a JSON object in, the answer out. Not waited for in place: opencode's server runs every session.
export const python: Core = async (message, msg) => {
	try {
		const p = Bun.spawn(['python3', join(ROOT, 'canvas.py'), message], { stdin: Buffer.from(JSON.stringify(msg)), stdout: 'pipe', stderr: 'ignore' })
		return JSON.parse(await new Response(p.stdout).text())
	} catch {
		return {}
	}
}

// the model that names tool calls: the newest small one of the session's provider, or the session's own where none is known
export const small = (models: readonly any[], own?: { providerID: string; id: string }) => {
	const able = models.filter((m) => m.enabled && m.providerID === own?.providerID && /haiku|flash|nano|\bmini|lite|luna/i.test(m.id))
	const m = able.sort((a, b) => b.time.released - a.time.released)[0] ?? own
	return m ? `${m.providerID}/${m.id}` : ''
}
