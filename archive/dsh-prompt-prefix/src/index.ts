import type { Context } from '@deepseek-ai/cordis'
import { createHash, randomBytes } from 'node:crypto'
import { mkdirSync, readFileSync, readdirSync, realpathSync, renameSync, rmSync, statSync, unlinkSync, utimesSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { isAbsolute, join, resolve } from 'node:path'
import { reminderText } from '../../tooling/runtime/notice.mjs'

export const name = 'dsh-prompt-prefix'

/**
 * Moves the session-stable injections (workspace instructions, skill catalog,
 * memory profile) from after the first user message to the end of the system
 * prompt, keeping stable content in a consistent place for cache reuse (a hit
 * depends on the model service and an identical prefix).
 * The first step captures what the official plugins produced; later steps only
 * deduplicate against that pin. Anything that differs from the pin passes through.
 */

interface TextBlock { type?: string, text?: string }
interface Message { id?: string, role?: string, content?: TextBlock[] | string, source?: Record<string, unknown> }
interface Section { name: string, order: number, text: string, interpolate?: boolean, complete?: boolean }
interface Assembly { sections: Section[] }
interface SessionEvent { seq?: number, type?: string, data?: Message & { message?: Message } }
interface Session {
  id: unknown
  header?: { cwd?: string, origin?: string }
  inheritedEventCount?: number
  snapshotEvents?: (from?: number, to?: number) => readonly SessionEvent[]
  events?: SessionEvent[]
  surface?: { nodes: readonly number[] }
}
interface Agent { session?: Session }
interface Decision { kind?: string, messages: Message[] }
interface ProfileSource { profileMessage?: (agent: Agent, options: { consume: boolean }) => Promise<Message | null> }
interface SessionQuery { observeSession(id: unknown): Promise<{ events: readonly SessionEvent[], [Symbol.dispose](): void }> }
type Listener = (...args: any[]) => unknown
interface LooseContext {
  on(event: string, listener: Listener, options?: { prepend?: boolean }): unknown
  inject(deps: string[], callback: (scoped: LooseContext) => void): unknown
  get(name: string): unknown
  logger(name: string): { info(...args: unknown[]): void, warn(...args: unknown[]): void }
}

interface Catalog { text: string, digest: string }

export interface Pin {
  v: 1
  createdAt: number
  instructions?: string
  catalog?: Catalog
  /** Original catalog for forks before the first replacement; older pins only have catalog. */
  initialCatalog?: Catalog | null
  profile?: string
}

const POINTER_TEXT = 'The workspace instructions for this session are fixed in the system prompt, section "Workspace instructions", and are not sent again.'
// The key lets a forked session, which inherits this pointer instead of the full
// baseline, find and reuse the parent's pin.
export const pointer = (key: string) => reminderText('dsh-prompt-prefix', 'Workspace instructions location', `${POINTER_TEXT}\n<!-- prompt-prefix pin=${key} -->`)
const POINTER_KEY = /<!-- prompt-prefix pin=([0-9a-f]{32}) -->/
export const pinKey = (sessionId: string) => digest(sessionId).slice(0, 32)
// dsh-message-tidy reads the replaced baseline from here to diff later updates. It cannot ride on the message itself:
// the host rejects any symbol or non-enumerable key when it logs the message, which fails the whole turn.
// Keyed on globalThis so hot reloads and the other plugin share one table.
export const PINNED_ORIGINALS: WeakMap<object, Message> =
  ((globalThis as Record<symbol, unknown>)[Symbol.for('dsh-prompt-prefix.originals')] ??= new WeakMap()) as WeakMap<object, Message>
const MAX_AGE_MS = 30 * 24 * 3600 * 1000

const digest = (text: string) => createHash('sha256').update(text).digest('hex')

export function textOf(message: Message): string {
  const content = message.content
  if (typeof content === 'string') return content
  return (content ?? []).map((block) => (typeof block?.text === 'string' ? block.text : '')).join('')
}

function injectionText(message: Message): string | undefined {
  const content = message.content
  if (typeof content === 'string') return content || undefined
  const block = content?.length === 1 ? content[0] : undefined
  return block?.type === 'text' && block.text ? block.text : undefined
}

export function stripListing(text: string): string {
  return text.replace(/\n?<available-memories>[\s\S]*?<\/available-memories>/g, '')
}

export function renderSections(pin: Pin, withdrawCatalog = false): Section[] {
  const out: Section[] = []
  if (pin.instructions) out.push({ name: 'prefix:instructions', order: Number.MAX_SAFE_INTEGER - 2, text: `# Workspace instructions\n\n${pin.instructions}`, interpolate: false })
  if (pin.catalog || withdrawCatalog) out.push({ name: 'prefix:skills', order: Number.MAX_SAFE_INTEGER - 1, text: pin.catalog ? `# Skill catalog\n\n${pin.catalog.text}` : '', interpolate: false })
  if (pin.profile) out.push({ name: 'prefix:memory', order: Number.MAX_SAFE_INTEGER, text: `# Memory profile\n\n${pin.profile}`, interpolate: false })
  return out
}

function realpathOrSelf(path: string): string {
  try { return realpathSync(path) } catch { return path }
}

export class PinStore {
  private readonly cache = new Map<string, Pin>()
  private readonly dir: string
  constructor(dir: string) { this.dir = dir }
  private path(key: string) { return join(this.dir, `${key}.json`) }
  get(sessionId: string): Pin | undefined {
    const hit = this.cache.get(sessionId)
    if (hit) return hit
    const pin = this.byKey(pinKey(sessionId))
    if (pin) this.cache.set(sessionId, pin)
    return pin
  }
  /** Reads a pin file and refreshes its mtime so pruning only drops pins no session has used. */
  byKey(key: string): Pin | undefined {
    try {
      const file = this.path(key)
      const pin = JSON.parse(readFileSync(file, 'utf8')) as Pin
      if (pin?.v !== 1) return undefined
      try { const now = new Date(); utimesSync(file, now, now) } catch {}
      return pin
    } catch { return undefined }
  }
  set(sessionId: string, pin: Pin) {
    mkdirSync(this.dir, { recursive: true })
    // An interrupted in-place write leaves truncated JSON, which reads as "no pin" and drops the session's fixed prefix.
    const file = this.path(pinKey(sessionId))
    const temp = `${file}.${process.pid}.${randomBytes(6).toString('hex')}.tmp`
    try {
      writeFileSync(temp, JSON.stringify(pin))
      renameSync(temp, file)
      this.cache.set(sessionId, pin)
    } catch (error) {
      rmSync(temp, { force: true })
      throw error
    }
  }
  prune(now = Date.now()) {
    let names: string[] = []
    try { names = readdirSync(this.dir) } catch { return }
    for (const n of names) {
      const p = join(this.dir, n)
      try { if (now - statSync(p).mtimeMs > MAX_AGE_MS) unlinkSync(p) } catch {}
    }
  }
}

interface RewriteEnv { capturing: boolean, globalFiles: Set<string>, cwd?: string | undefined, key: string }

/** Nested instruction message that only re-delivers a user-global file through another path. */
export function isGlobalDuplicate(source: Record<string, unknown>, env: RewriteEnv): boolean {
  const changes = source['changes']
  if (!Array.isArray(changes) || changes.length === 0) return false
  return changes.every((change) => {
    const path = (change as { path?: unknown, action?: unknown })?.path
    if ((change as { action?: unknown }).action !== 'set' || typeof path !== 'string') return false
    const full = isAbsolute(path) ? path : env.cwd ? resolve(env.cwd, path) : undefined
    return full !== undefined && env.globalFiles.has(realpathOrSelf(full))
  })
}

/** The OpenViking startup profile; its kind is `plugin:openviking-memory` in DSH, `plugin` in older builds. */
export function isMemoryProfile(source: Record<string, unknown> | undefined): boolean {
  if (!source || source['form'] !== 'instructions') return false
  const kind = String(source['kind'] ?? '')
  if (kind !== 'plugin' && !kind.startsWith('plugin:')) return false
  return `${kind} ${String(source['plugin'] ?? '')}`.includes('openviking')
}

function inheritedEvents(session: Session): readonly SessionEvent[] {
  if (typeof session.snapshotEvents !== 'function') return session.events ?? []
  return session.inheritedEventCount ? session.snapshotEvents(0, session.inheritedEventCount) : []
}

function baselinePointer(message: Message): string | undefined {
  if (message.source?.['kind'] !== 'agent-instructions' || message.source['baseline'] !== true) return undefined
  const text = injectionText(message)
  const key = text && POINTER_KEY.exec(text)?.[1]
  return key && text === pointer(key) ? key : undefined
}

/** Parent pin key carried by a workspace pointer in the fork's inherited history. */
export function inheritedKey(session: Session, own: string, events = inheritedEvents(session)): string | undefined {
  for (const event of events) {
    const key = event.type === 'user/message' && event.data && baselinePointer(event.data)
    if (key && key !== own) return key
  }
  return undefined
}

function freshPin(): Pin { return { v: 1, createdAt: Date.now() } }

function setCatalog(pin: Pin, text: string, capturing: boolean): void {
  if (pin.initialCatalog === undefined && (pin.catalog || !capturing)) pin.initialCatalog = pin.catalog ?? null
  pin.catalog = { text, digest: digest(text) }
}

function captureMessage(pin: Pin, message: Message, captureBaseline: boolean): boolean {
  const text = injectionText(message)
  if (!text) return false
  const source = message.source
  if (source?.['kind'] === 'skill-catalog' && pin.catalog?.text !== text) {
    setCatalog(pin, text, captureBaseline)
    return true
  }
  if (!captureBaseline) return false
  if (source?.['kind'] === 'agent-instructions' && source['baseline'] === true && !pin.instructions && !baselinePointer(message)) {
    pin.instructions = text
    return true
  }
  if (!pin.profile && isMemoryProfile(source)) {
    const profile = stripListing(text)
    if (profile) { pin.profile = profile; return true }
  }
  return false
}

function isCatalogRecord(message: Message): boolean {
  const entries = message.source?.['entries']
  return message.source?.['kind'] === 'skill-catalog' && Array.isArray(entries)
    && entries.every(entry => typeof entry?.name === 'string' && entry.name !== '' && typeof entry.description === 'string')
    && injectionText(message) !== undefined
}

/** Older pin files kept only the latest catalog. The first rc.5 system message contains the catalog at capture. */
function restoreLegacyForkCatalog(pin: Pin, events: readonly SessionEvent[]): void {
  if (!pin.instructions || !pin.catalog) return
  const instructions = `# Workspace instructions\n\n${pin.instructions}`
  const heading = '\n\n# Skill catalog\n\n'
  for (const event of events) {
    const message = event.type === 'system/message' ? event.data?.message : undefined
    if (message?.source?.['kind'] !== 'system-prompt' || message.source['sections'] !== undefined) continue
    const text = injectionText(message) ?? ''
    const index = text.lastIndexOf(instructions)
    if (index < 0) continue
    const tail = text.slice(index + instructions.length)
    if (tail.startsWith(heading)) {
      const body = tail.slice(heading.length)
      if (body === pin.catalog.text || body.startsWith(`${pin.catalog.text}\n\n`)) return
      const catalog = /^<system-reminder>\n[\s\S]*?<\/system-reminder>/.exec(body)?.[0]
      if (catalog?.includes('\n<available_skills>\n') && catalog.includes('\n</available_skills>')) {
        pin.catalog = { text: catalog, digest: digest(catalog) }
        return
      }
    }
    delete pin.catalog
    return
  }
}

function inheritedPin(session: Session, store: PinStore, own: string): Pin | undefined {
  const events = inheritedEvents(session)
  if (events.length === 0) return undefined
  const key = inheritedKey(session, own, events)
  const parent = key ? store.byKey(key) : undefined
  const pin = { ...parent, ...freshPin() }
  if (parent?.initialCatalog === null) delete pin.catalog
  else if (parent?.initialCatalog) pin.catalog = parent.initialCatalog
  else if (parent) restoreLegacyForkCatalog(pin, events)
  const visible = session.surface && new Set(session.surface.nodes)
  for (const event of events) {
    if (event.type !== 'user/message' || !event.data) continue
    // A section-admitting host keeps the first baseline in full, so a fork can have no pointer at all.
    if (event.data.source?.['kind'] === 'skill-catalog' && (!isCatalogRecord(event.data)
      || (visible && (event.seq === undefined || !visible.has(event.seq))))) continue
    captureMessage(pin, event.data, true)
  }
  delete pin.initialCatalog
  return pin.instructions || pin.catalog || pin.profile ? pin : undefined
}

function deduplicate(message: Message, pin: Pin, env: RewriteEnv): Message[] {
  const source = message.source
  const text = injectionText(message)
  if (!text || !source) return [message]
  if (source['kind'] === 'agent-instructions') {
    if (source['baseline'] === true) {
      if (text !== pin.instructions) return [message]
      const replaced = { ...message, content: [{ type: 'text', text: pointer(env.key) }] }
      PINNED_ORIGINALS.set(replaced, message)
      return [replaced]
    }
    if (pin.instructions && isGlobalDuplicate(source, env)) return []
  }
  if (source['kind'] === 'skill-catalog' && text === pin.catalog?.text) return []
  if (isMemoryProfile(source) && stripListing(text) === pin.profile) return []
  return [message]
}

/** On hosts that render after pre-step, a newly captured pin can cover this same batch. */
export function rewrite(messages: Message[], pin: Pin, env: RewriteEnv): { messages: Message[], changed: boolean } {
  let changed = false
  const rewritten = messages.flatMap(message => {
    const previousCatalog = pin.catalog
    if (captureMessage(pin, message, env.capturing)) {
      changed = true
      // Keep a catalog replacement in visible history for the official skill plugin and replay.
      if (pin.catalog !== previousCatalog && (previousCatalog || !env.capturing)) return [message]
    }
    return deduplicate(message, pin, env)
  })
  return { messages: rewritten, changed }
}

export function apply(ctx: Context): void {
  const loose = ctx as unknown as LooseContext
  const log = loose.logger(name)
  const home = process.env['DSH_HOME'] || join(homedir(), '.dsh')
  const store = new PinStore(join(home, 'plugins', 'prompt-prefix', 'sessions'))
  store.prune()
  const globalFiles = new Set([join(home, 'AGENTS.md'), join(homedir(), '.agents', 'AGENTS.md')].map(realpathOrSelf))
  const slots = new WeakMap<Agent, {
    pin: Pin | undefined
    capturing: boolean
    mutable?: { sections: Section[], added: Section[] }
  }>()
  const sectionSessions = new WeakSet<Session>()
  const recovered = new WeakSet<object>()

  const recoverCatalog = async (pin: Pin, session: Session, id: unknown): Promise<{ pin: Pin, valid: boolean }> => {
    if (!session.surface) return { pin, valid: true }
    try {
      const query = loose.get('sessionQuery') as SessionQuery | undefined
      if (!query) throw new Error('sessionQuery unavailable')
      const observation = await query.observeSession(id)
      try {
        const visible = new Set(session.surface.nodes)
        const latest = [...observation.events].reverse().find(event => event.seq !== undefined && visible.has(event.seq)
          && event.type === 'user/message' && event.data && isCatalogRecord(event.data))
        const text = latest?.data && injectionText(latest.data)
        if (!text || text === pin.catalog?.text) return { pin, valid: true }
        const restored = { ...pin }
        setCatalog(restored, text, false)
        return { pin: restored, valid: true }
      } finally {
        observation[Symbol.dispose]()
      }
    } catch (error) {
      log.warn('could not restore visible skill catalog: %s', error instanceof Error ? error.message : String(error))
      const { catalog: _catalog, ...rest } = pin
      return { pin: rest, valid: false }
    }
  }

  loose.on('session/event', (session: Session, event: SessionEvent) => {
    if (!sectionSessions.has(session) || event.type !== 'user/message' || !event.data) return
    try {
      const id = String(session.id)
      const pin = { ...(store.get(id) ?? freshPin()) }
      if (captureMessage(pin, event.data, true)) store.set(id, pin)
    } catch (error) {
      log.warn('could not save committed injection: %s', error instanceof Error ? error.message : String(error))
    }
  })

  loose.inject(['systemPrompt'], (scoped) => {
    scoped.on('system-prompt/assemble', async (assembly: Assembly, context: { agent?: Agent, session?: Session }, next: () => Promise<Assembly>) => {
      const complete = assembly?.sections?.some(section => section.complete === true)
      const result = await next()
      const agent = context?.agent
      const session = agent?.session
      if (!agent || !session || session.id === undefined || !Array.isArray(result?.sections)) return result
      // The section-admitting loop supplies its Session here and captures rendered text before pre-step.
      const admitsSections = context.session !== undefined
      if (admitsSections) sectionSessions.add(session)
      if (complete || result.sections.some(section => section.complete === true)) {
        slots.delete(agent)
        return result
      }
      const id = String(session.id)
      const stored = store.get(id)
      let renderPin = stored
      let withdrawCatalog = false
      if (!recovered.has(agent)) {
        const candidate = stored ?? inheritedPin(session, store, pinKey(id))
        if (candidate) {
          const restored = await recoverCatalog(candidate, session, session.id)
          renderPin = restored.pin
          // Omitting a section on this host leaves its previous instructions active.
          withdrawCatalog = admitsSections && !restored.valid
          if (restored.valid) {
            if (stored !== renderPin) store.set(id, renderPin)
            recovered.add(agent)
          }
        } else recovered.add(agent)
      }
      const added = renderPin ? renderSections(renderPin, withdrawCatalog) : []
      const sections = [...result.sections, ...added]
      slots.set(agent, {
        pin: renderPin,
        capturing: !stored,
        ...admitsSections ? {} : { mutable: { sections, added } },
      })
      return { ...result, sections }
    }, { prepend: true })
  })

  loose.on('agent/pre-step', async ({ agent }: { agent?: Agent }, next: () => Promise<Decision>) => {
    const decision = await next()
    const session = agent?.session
    if (!agent || !session) return decision
    const slot = slots.get(agent)
    slots.delete(agent)
    if (!slot || decision?.kind !== 'enter' || !Array.isArray(decision.messages)) return decision
    const id = String(session.id)
    const env: RewriteEnv = { capturing: slot.capturing, globalFiles, cwd: session.header?.cwd, key: pinKey(id) }
    if (!slot.mutable) {
      // Only deduplicate against this assembly. The Session event records any new original after admission.
      const covered = slot.pin
      return covered ? { ...decision, messages: decision.messages.flatMap(message => deduplicate(message, covered, env)) } : decision
    }

    let consumed: Message | null = null
    try {
      const pin = { ...(slot.pin ?? freshPin()) }
      const result = rewrite(decision.messages, pin, env)
      if (env.capturing && !pin.profile && session.header?.origin !== 'subagent') {
        const memory = loose.get('openvikingMemory') as ProfileSource | undefined
        // The memory plugin already waited for the server this step; do not stack a second health timeout.
        consumed = await Promise.race([
          memory?.profileMessage?.(agent, { consume: true }).catch(() => null) ?? Promise.resolve(null),
          new Promise<null>((done) => setTimeout(() => done(null), 2000).unref?.()),
        ])
        if (consumed) {
          const profile = stripListing(injectionText(consumed) ?? '')
          if (profile) pin.profile = profile
          else result.messages.push(consumed)
        }
      }
      if (result.changed || (consumed && pin.profile)) {
        store.set(id, pin)
        const { sections, added } = slot.mutable
        for (const section of added) {
          const index = sections.indexOf(section)
          if (index >= 0) sections.splice(index, 1)
        }
        sections.push(...renderSections(pin))
      }
      if (env.capturing && (pin.instructions || pin.catalog || pin.profile)) {
        log.info('pinned %s: instructions=%d skills=%d memory=%d', id, pin.instructions?.length ?? 0, pin.catalog?.text.length ?? 0, pin.profile?.length ?? 0)
      }
      return { ...decision, messages: result.messages }
    } catch (error) {
      log.warn('left step unchanged: %s', error instanceof Error ? error.message : String(error))
      return consumed ? { ...decision, messages: [...decision.messages, consumed] } : decision
    }
  }, { prepend: true })
}
