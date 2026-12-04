import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'
import { pathToFileURL } from 'node:url'

const modules = process.env.DSH_TEST_NODE_MODULES

test('released host assembles, commits, resumes and forks the pinned sections', { skip: !modules }, async t => {
  const require = createRequire(join(resolve(modules!), '@deepseek-ai', 'dsh-agent-loop', 'package.json'))
  const load = (name: string) => import(pathToFileURL(require.resolve(`@deepseek-ai/${name}`)).href)
  const [{ Context, Service }, { SessionStore }, { SessionProjectionRegistry }, { SystemPrompt, renderPrompt },
    { agentEvents, assembleContextFor }, { createMessage, createUserMessage }] = await Promise.all(
    ['cordis', 'dsh-session', 'dsh-session-projection', 'dsh-system-prompt', 'dsh-agent', 'dsh-llm'].map(load),
  )
  t.diagnostic(`DSH ${require('@deepseek-ai/dsh-agent-loop/package.json').version}`)
  const home = mkdtempSync(join(tmpdir(), 'prefix-release-'))
  const previous = process.env.DSH_HOME
  process.env.DSH_HOME = home
  t.after(() => {
    if (previous === undefined) delete process.env.DSH_HOME
    else process.env.DSH_HOME = previous
    rmSync(home, { recursive: true, force: true })
  })
  const { apply, pinKey, pointer, stripListing } = await import('../lib/index.js')
  let queryAvailable = true
  async function start() {
    const ctx = new Context()
    await ctx.plugin(SessionStore)
    await ctx.plugin(SessionProjectionRegistry)
    await ctx.plugin(SystemPrompt, { personaPrefix: 'Harness guidance' })
    await ctx.plugin(class extends Service {
      constructor(ctx: any) { super(ctx, 'sessionQuery') }
      async observeSession(id: string) {
        if (!queryAvailable) throw new Error('Observation unavailable')
        return { events: ctx.sessions.get(id).snapshotEvents(), [Symbol.dispose]() {} }
      }
    })
    await ctx.plugin({ name: 'dsh-prompt-prefix', apply })
    return ctx
  }
  const ctx = await start()
  const agent = { session: ctx.sessions.create('release-parent') }
  const sectioned = 'session' in assembleContextFor(agent)
  const message = (text: string, source: object) => createUserMessage({ content: [{ type: 'text', text }], source })
  const baseline = message('Workspace {{literal}} rules', { kind: 'agent-instructions', form: 'instructions', baseline: true })
  const catalog = (name: string) => message(`Available skill ${name}`, {
    kind: 'skill-catalog', form: 'catalog', entries: [{ name, description: 'Example skill' }],
  })
  const profile = message('Memory profile\n<available-memories>ephemeral</available-memories>', {
    kind: 'plugin:openviking-memory', form: 'instructions',
  })
  const visible = (messages: any[]) => messages.map(m => m.content[0].text)
  async function step(ctx: any, agent: any, turn: number, injections: any[]) {
    const { session } = agent
    session.append('turn/start', { turn })
    const assembly = await ctx.systemPrompt.assemble(assembleContextFor(agent))
    const user = message(`Turn ${turn}`, { kind: 'user' })
    const decision = await agentEvents(ctx, agent).waterfall('agent/pre-step', { messages: [user], turn, step: 1 },
      async () => ({ kind: 'enter', messages: [user, ...injections], startsRequestSeries: true }))
    assert.equal(decision.startsRequestSeries, true)
    session.append('step/start', { turn, step: 1 })
    const updates = sectioned ? assembly.systemUpdates(false) : [{
      message: createMessage({ role: 'system', content: [{ type: 'text', text: renderPrompt(assembly) }], source: { kind: 'system-prompt' } }),
      intent: { surfaceOp: 'append' },
    }]
    for (const { message, intent } of updates) session.append('system/message', { turn, step: 1, message }, intent)
    for (const m of decision.messages) session.append('user/message', m, { surfaceOp: 'append' })
    session.append('step/end', { turn, step: 1 })
    session.append('turn/end', { turn, reason: { kind: 'completed' } })
    return { prompt: renderPrompt(assembly), messages: visible(decision.messages.slice(1)), updates }
  }

  const initial = [baseline, catalog('atlas'), profile]
  const first = await step(ctx, agent, 1, initial)
  const marker = pointer(pinKey(agent.session.id))
  assert.deepEqual(first.messages, sectioned ? visible(initial) : [marker])
  assert.equal(first.prompt.includes('Workspace {{literal}} rules'), !sectioned)
  const cut = agent.session.snapshotEvents()
  const second = await step(ctx, agent, 2, initial)
  assert.deepEqual(second.messages, [marker])
  assert.match(second.prompt, /Workspace \{\{literal\}\} rules/)
  assert.match(second.prompt, /Available skill atlas/)
  assert.ok(second.prompt.includes(stripListing(profile.content[0].text)))
  assert.doesNotMatch(second.prompt, /available-memories/)
  if (sectioned) {
    const sections = second.updates.flatMap((u: any) => u.message.source.sections)
    assert.deepEqual(sections.map((s: any) => s.name), ['prefix:instructions', 'prefix:skills', 'prefix:memory'])
    assert.ok(sections.every((s: any) => Number.isFinite(s.order)))
    assert.ok(sections[0].order < sections[1].order && sections[1].order < sections[2].order)
    assert.deepEqual((await step(ctx, agent, 3, [])).updates, [])
  }
  const change = await step(ctx, agent, 4, [catalog('birch')])
  assert.deepEqual(change.messages, ['Available skill birch'])
  assert.match(change.prompt, sectioned ? /Available skill atlas/ : /Available skill birch/)
  const next = await step(ctx, agent, 5, [])
  assert.match(next.prompt, /Available skill birch/)
  assert.doesNotMatch(next.prompt, /Available skill atlas/)

  const resumedCtx = await start()
  const resumed = { session: resumedCtx.sessions.create(agent.session.id, { seed: agent.session.snapshotEvents() }) }
  if (sectioned) {
    queryAvailable = false
    const blind = await step(resumedCtx, resumed, 6, [catalog('birch')])
    assert.deepEqual(blind.messages, ['Available skill birch'])
    const withdrawal = blind.updates.flatMap((u: any) => u.message.source.sections.map((s: any) => [s.name, u.message.content[s.contentIndex].text]))
    assert.deepEqual(withdrawal, [['prefix:skills', '']])
    queryAvailable = true
  }
  assert.equal((await step(resumedCtx, resumed, 7, [])).prompt, next.prompt)
  const fork = { session: resumedCtx.sessions.create('release-fork', {
    seed: cut, inheritedEventCount: cut.length, meta: { isSeeded: true },
  }) }
  const forked = await step(resumedCtx, fork, 2, [])
  assert.match(forked.prompt, /Workspace \{\{literal\}\} rules/)
  assert.match(forked.prompt, /Memory profile/)
  assert.match(forked.prompt, /Available skill atlas/)
  assert.doesNotMatch(forked.prompt, /Available skill birch/)
})
