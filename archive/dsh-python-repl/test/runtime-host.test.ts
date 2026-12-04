import assert from 'node:assert/strict'
import { it } from 'node:test'
import type { PythonReplRuntime } from '../src/index.ts'
import type { Agent } from '@deepseek-ai/dsh-agent'
import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import type { ToolDefinition, ToolExecution, ToolExecutionResult } from '@deepseek-ai/dsh-tools'
import type { JobsService } from '../src/bash-jobs.ts'
import { selectTestHost } from './fixtures/host-release.ts'

selectTestHost()
const [{ Context }, { default: SystemPrompt }, { default: ToolsService, defineTool }, hostPipeline, { mountAgents }, python] = await Promise.all([
  import('@deepseek-ai/cordis'), import('@deepseek-ai/dsh-system-prompt'), import('@deepseek-ai/dsh-tools'),
  import('@deepseek-ai/dsh-tools/pipeline'), import('./fixtures/agents.ts'), import('../src/index.ts'),
])
const registries = 'ToolStep' in hostPipeline

type Step = { dispose?(): void }
interface StepRegistry {
  register(tool: ToolDefinition): () => void
  resolve(options: unknown): Promise<Step>
  execute(options: unknown): Promise<{ results: { result: ToolExecutionResult }[]; additionalContexts?: unknown[] }>
  guard(check: (exec: ToolExecution) => string | undefined): () => void
}

it('runs real Python cells with guards, images, cancellation, and origin-bound background approvals', { timeout: 30_000 }, async t => {
  const ctx = new Context()
  t.after(() => ctx.fiber.dispose())
  await mountAgents(ctx)
  const events: string[] = []
  const agent = { id: 'demo-session', sessionId: 'demo-session', ctx, session: { id: 'demo-session', header: {}, append(type: string) { events.push(type) } } } as unknown as Agent
  const agents = ctx.get('agents')!
  const detach = agents.enter(agent)
  t.after(detach)
  // A nesting caller can have a different ambient initiator from the agent on the tool dispatch.
  const initiator = { id: 'fixture-driver' } as unknown as Agent
  const jobText: string[] = []
  const jobStarted = Promise.withResolvers<ReturnType<Parameters<JobsService['start']>[0]['run']>>()
  ctx.provide('jobs' as never, {
    start(spec: Parameters<JobsService['start']>[0]) {
      assert.equal(spec.owner, agent.id)
      jobStarted.resolve(spec.run({ id: 'example-job', append: text => jobText.push(text), updateProgress() {} }))
      return 'example-job'
    },
    async wait() { await (await jobStarted.promise).done; return { id: 'example-job', status: 'completed' } },
    list() { return [] },
  } as never)
  const asked = Promise.withResolvers<void>()
  const decision = Promise.withResolvers<'allowed-once'>()
  ctx.provide('approval' as never, { request(input: { agent: object; toolName: string; signal: AbortSignal }) {
    assert.equal(input.agent, agent); assert.equal(input.toolName, 'change_note'); assert.equal(input.signal.aborted, false)
    asked.resolve(); return decision.promise
  } } as never)
  ctx.provide('workingDirectory' as never, { ensure: async () => process.cwd(), get: () => process.cwd() } as never)
  await ctx.plugin({ apply: python.apply, Config: python.Config }, { python: process.env.DSH_PY ?? 'python3', skillRoots: [], projectSkillRoots: [], snapshotEnabled: false })
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolsService)
  const executor = registries ? (await import('../src/python-registry.ts')).default : await import('@deepseek-ai/dsh-tool-executor-ptc')
  await ctx.plugin(executor as never, { maxParallelSubCalls: 4 } as never)
  await ctx.fiber.await()
  const runtime = ctx.get('ptcRuntime') as PythonReplRuntime
  t.after(() => runtime.disposeAll())
  // Use the interpreter provided to the test without provisioning a venv or installing packages.
  runtime.sessionFor(agent.session.id, process.cwd(), process.env.DSH_PY ?? 'python3')
  const registry = ctx.get('tools') as unknown as StepRegistry
  const steps: Step[] = []
  const roots: symbol[] = []
  const pending: ToolExecution[] = []
  const finalized: [string, boolean][] = []
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (exec.name === 'run_code') roots.push(exec.token)
    if (exec.name === 'change_note' || exec.name === 'read_note') pending.push(exec)
    return exec.name === 'change_note' ? { kind: 'ask', reason: 'Review the fictional edit' } : next()
  })
  ctx.on('tools/result', (exec, result) => { finalized.push([exec.name, result.isError]) })
  let changed = 0
  const note = (name: string, label: string) => defineTool({
    name, description: `Read the ${label} note.`, parameters: {},
    output: { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: value }] },
    async execute() { if (name === 'change_note') changed++; return label },
  })
  registry.register(note('read_note', 'first'))
  registry.register(note('guarded_note', 'guarded'))
  registry.guard(exec => exec.name === 'guarded_note' ? 'fictional guard' : undefined)
  const remove = registry.register(note('change_note', 'original'))
  const image = { type: 'image', attachment: { attachmentId: 'example-image', mediaType: 'image/png', bytes: 128, width: 16, height: 8 } } as Extract<ContentBlock, { type: 'image' }>
  registry.register(defineTool({
    name: 'illustrate', description: 'Return a fictional image.', parameters: {},
    output: { schema: { type: 'string' }, render: () => [{ type: 'text', text: 'caption' }, image] },
    async execute() { return 'picture ready' },
  }))
  const cancelEntered = Promise.withResolvers<void>()
  registry.register(defineTool({
    name: 'wait_for_cancel', description: 'Wait until this fictional call is cancelled.', parameters: {},
    output: { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: value }] },
    async execute(_args, exec) {
      const aborted = Promise.withResolvers<void>()
      if (exec.signal.aborted) aborted.reject(exec.signal.reason)
      else exec.signal.addEventListener('abort', () => aborted.reject(exec.signal.reason), { once: true })
      cancelEntered.resolve()
      await aborted.promise
      return 'not reached'
    },
  }))
  const contextBatches: unknown[][] = []
  const call = async (code: string, signal = new AbortController().signal) => {
    const step = registries ? (hostPipeline as unknown as { ToolStep: { capture(registry: StepRegistry, agent: Agent): Step } }).ToolStep.capture(registry, agent)
      : await registry.resolve({ agent, modelSelection: { provider: 'fixture', model: 'example' }, signal })
    steps.push(step)
    try {
      const batch = await agents.withInitiator(initiator, () => registry.execute({
        calls: [{ type: 'tool-call', id: `example-${steps.length}`, name: 'run_code', arguments: JSON.stringify({ code, description: 'Read example notes' }) }],
        agent, signal, ...(registries ? { toolStep: step } : { toolSet: step }),
      }))
      contextBatches.push(batch.additionalContexts ?? [])
      return batch.results[0]!.result
    } finally { step.dispose?.() }
  }

  const first = await call(`import asyncio
ready = asyncio.Event()
kept = (await tools.read_note({}))
try:
    await tools.guarded_note({})
except ToolCallError as error:
    guarded = str(error)
async def later():
    await ready.wait()
    try:
        await tools.change_note({})
    except ToolCallError:
        return kept, await tools.read_note({})
job = await repl.background(later(), label="example")
print("job started")
print(kept)
print(guarded)`)
  assert.equal(first.isError, false, JSON.stringify(first))
  assert.match(JSON.stringify(first.content), /job started\\nfirst/)
  assert.match(JSON.stringify(first.content), /fictional guard/)
  const second = await call('ready.set()\nprint(kept)')
  assert.equal(second.isError, false, JSON.stringify(second))
  await asked.promise
  assert.equal(changed, 0)
  remove(); registry.register(note('change_note', 'replacement'))
  decision.resolve('allowed-once')
  const result = await (await jobStarted.promise).done
  assert.equal(result.status, 'completed', `${result.detail} ${jobText.join('')}`)
  assert.equal(changed, 0, 'a replacement cannot inherit approval of the discarded definition')
  assert.match(jobText.join(''), /\('first', 'first'\)/)
  assert.ok(finalized.some(([name, error]) => name === 'change_note' && error))
  assert.deepEqual(pending.map(e => e.rootCallId), ['example-1', 'example-1', 'example-1'])
  for (const exec of pending) {
    assert.equal(exec.agent, agent); assert.equal(exec.parent, roots[0])
    assert.equal(registries ? (exec as ToolExecution & { toolStep: Step }).toolStep : exec.toolSet, steps[0])
  }
  assert.ok(events.includes('tool/ptc-dispatch'))
  assert.ok(!runtime.sessions.has(initiator.id))
  const failed = await call('print("before error")\nraise ValueError("fictional error")')
  assert.equal(failed.isError, true)
  assert.match(JSON.stringify(failed.content), /before error/); assert.match(JSON.stringify(failed.content), /fictional error/)

  const illustrated = await call('image_value = await tools.illustrate({})\nprint(image_value)')
  assert.equal(illustrated.isError, false, JSON.stringify(illustrated))
  assert.match(JSON.stringify(illustrated.content), /picture ready/)
  assert.match(JSON.stringify(contextBatches.at(-1)), /example-image/)

  const controller = new AbortController()
  const cancelledCall = call(`cancel_side_effects = ['before']
try:
    await tools.wait_for_cancel({})
except asyncio.CancelledError:
    cancel_side_effects.append('cancelled')
    print('python saw CancelledError')
    raise`, controller.signal)
  await cancelEntered.promise
  controller.abort()
  const cancelled = await cancelledCall
  assert.equal(cancelled.isError, true)
  // The host may discard cell logs on abort; the next cell proves which exception Python caught.
  const afterCancel = await call('print(cancel_side_effects)')
  assert.equal(afterCancel.isError, false, JSON.stringify(afterCancel))
  assert.match(JSON.stringify(afterCancel.content), /before.*cancelled/)
})
