import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import { describe, it, type TestContext } from 'node:test'
import type { ContentBlock } from '@deepseek-ai/dsh-llm'
import type { PtcBindingFunction, PtcRunSpec } from '@deepseek-ai/dsh-ptc-runtime'
import type { ToolDefinition, ToolExecutionResult, ToolRunContext } from '@deepseek-ai/dsh-tools'
import type { ModelStep, RegistryLimits } from '../src/python-registry-calls.ts'

import { selectTestHost } from './fixtures/host-release.ts'

selectTestHost()
const pipeline = await import('@deepseek-ai/dsh-tools/pipeline')
const composable = 'ToolStep' in pipeline
const { defineTool } = await import('@deepseek-ai/dsh-tools')
const text = (value: string) => ({ type: 'text' as const, text: value })
const image = { type: 'image', attachment: { attachmentId: 'example-image', mediaType: 'image/png', bytes: 128, width: 16, height: 8 } } as Extract<ContentBlock, { type: 'image' }>
const output = (value: string) => ({ output: [text(value)] })
interface Spec extends PtcRunSpec {
  pythonToolScope: {
    agent: object; schemas: readonly { name: string; description: string; output: unknown }[]
    pipeline: typeof pipeline.ToolExecutionPipeline.prototype
  }
}
type Tools = Record<string, PtcBindingFunction>
type Run = (tools: Tools, spec: Spec) => Promise<{
  output: ContentBlock[]; error?: { kind: string; message: string }; outputTruncated?: boolean
}>
interface Receipt { rootCallId: string; parentCallId: string; subCallId: string; name: string; arguments: unknown; isError?: boolean; content?: ContentBlock[]; error?: { code: string } }
function tool(name: string, execute: (args: { label: string }, exec: ToolRunContext) => Promise<string>, parallel = false) {
  return defineTool({ name, description: `Fictional ${name} tool.`, parameters: { label: { type: 'string', required: true } },
    output: { schema: { type: 'string' }, render: (_args, value) => [text(value)] },
    isConcurrencySafe: () => parallel, execute,
  })
}

async function fixture(t: TestContext, config: Partial<RegistryLimits> = {}) {
  const { Context } = await import('@deepseek-ai/cordis')
  const { default: Projections } = await import('@deepseek-ai/dsh-session-projection')
  const { default: SystemPrompt } = await import('@deepseek-ai/dsh-system-prompt')
  const { default: ToolsService } = await import('@deepseek-ai/dsh-tools')
  const { default: plugin } = await import('../src/python-registry.ts')
  const ctx = new Context()
  t.after(() => ctx.fiber.dispose())
  const events: { type: string; data: Receipt }[] = []
  const agent = { id: 'example-agent', session: { id: 'example-session', append(type: string, data: Receipt) { events.push({ type, data }) } } }
  const runtime = {
    language: 'python', executionInstructions: 'Display the final Python expression.', timeout: { defaultMs: 60_000, maxMs: 120_000 },
    renderPythonSdk: (owner: object, schemas: Spec['pythonToolScope']['schemas']) => {
      assert.equal(owner, agent)
      return schemas.map(s => s.name).join(', ')
    },
    resolve(request: PtcRunSpec) { return { ...request, timeoutMs: Math.min(request.timeoutMs ?? this.timeout.defaultMs, this.timeout.maxMs) } },
    run: (spec: Spec) => run(spec.bindings[0]!.functions, spec),
  }
  let run: Run = async () => output('empty')
  ctx.provide('ptcRuntime', runtime as never)
  ctx.provide('workingDirectory' as never, { ensure: async (owner: object) => { assert.equal(owner, agent); return '/example/workspace' } } as never)
  await ctx.plugin(Projections)
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolsService)
  const scope = ctx.get('tools')! as unknown as {
    register(tool: ToolDefinition): () => void
    getAll(agent: object): ToolDefinition[]
    guard(check: (exec: ToolRunContext) => string | undefined): () => void
    execute(input: unknown): Promise<{ results: { result: ToolExecutionResult }[]; additionalContexts: { content: ContentBlock[] }[]; concluded: boolean }>
  }
  await ctx.plugin(plugin as never, config as never)
  await ctx.fiber.await()
  const declare = async () => {
    const { ToolStep } = pipeline as unknown as { ToolStep: { capture(registry: object, agent: object): ModelStep } }
    const step = ToolStep.capture(scope, agent)
    const prompt = await ctx.get('systemPrompt')!.assemble({ scope: agent, toolStep: step } as never)
    return { step, sections: prompt.sections }
  }
  let id = 0
  async function call(step?: ModelStep, options: { signal?: AbortSignal; name?: string; args?: Record<string, unknown> } = {}) {
    const batch = await scope.execute({
      calls: [{ type: 'tool-call', id: `example-call-${++id}`, name: options.name ?? 'run_code', arguments: JSON.stringify({ code: 'example()', description: 'Run the example', ...options.args }) }],
      signal: options.signal ?? new AbortController().signal, agent, toolStep: step,
    })
    return { result: batch.results[0]!.result, contexts: batch.additionalContexts, concluded: batch.concluded }
  }
  return { ctx, scope, agent, events, declare, call, setRun(fn: Run) { run = fn } }
}

it('loads the earlier Python plugin with the composable registry unavailable', { skip: composable }, async () => {
  const hooks = registerHooks({ resolve(id, context, next) {
    assert.ok(!id.startsWith('@deepseek-ai/dsh-tool-registry-ptc') && id !== 'dsh-python-repl/registry'
      && !/(?:^|\/)python-registry(?:-calls)?\.[jt]s$/.test(id), `The earlier host loaded ${id}`)
    return next(id, context)
  } })
  try {
    const plugin = await import('../src/index.ts' as string)
    assert.equal(typeof plugin.apply, 'function')
  } finally { hooks.deregister() }
})

describe('Python composable root', { skip: composable ? false : 'This host uses the earlier PTC executor.' }, () => {
  it('pins definitions and schemas together, checks live visibility, and refuses direct binding calls', async t => {
    const f = await fixture(t)
    const drop = f.scope.register(tool('lookup', async () => 'first'))
    const { step, sections } = await f.declare()
    assert.deepEqual(f.scope.getAll(f.agent).map(d => d.name), ['run_code'])
    assert.equal(sections.find(s => s.name === 'tools:sdk')?.text, 'lookup')
    assert.match(f.scope.getAll(f.agent)[0]!.description, /Python/)
    drop()
    f.scope.register(tool('lookup', async () => 'replacement'))
    f.scope.register(tool('extra', async () => 'new'))
    const foreign = await f.call(step, { name: 'lookup' })
    assert.equal(foreign.result.error?.info?.code, 'UNKNOWN_TOOL')
    f.setRun(async (tools, spec) => {
      assert.equal(spec.stateOwner, f.agent)
      assert.equal(spec.cwd, '/example/workspace')
      assert.deepEqual(Object.keys(tools), ['lookup'])
      assert.ok(Object.isFrozen(spec.pythonToolScope.schemas))
      assert.ok(Object.isFrozen(spec.pythonToolScope.schemas[0]!.output))
      await assert.rejects(tools.lookup!({ label: 'old' }), /unknown tool|not found|unavailable/i)
      return output('old step')
    })
    assert.equal((await f.call(step)).result.isError, false)
    const fresh = await f.declare()
    assert.equal(fresh.sections.find(s => s.name === 'tools:sdk')?.text, 'lookup, extra')
    f.setRun(async (tools, spec) => {
      assert.equal(await tools.lookup!({ label: 'fresh' }), 'replacement')
      const p = spec.pythonToolScope.pipeline
      for (const ownership of [{ agent: {}, toolStep: fresh.step }, { agent: f.agent, toolStep: step }]) {
        const other = await p.prepare({ callId: 'wrong-owner-or-step', name: 'lookup', arguments: { label: 'example' }, ...ownership, signal: new AbortController().signal } as never)
        const end = other.kind === 'dispatch' ? await p.dispatch(other.exec) : other
        assert.equal((await p.complete(other.exec, end)).error?.info?.code, 'UNKNOWN_TOOL')
      }
      return output('fresh step')
    })
    assert.equal((await f.call(fresh.step)).result.isError, false)
  })

  it('honors an agent restriction applied after SDK rendering and the effective guard after it is lifted', async t => {
    const f = await fixture(t)
    const { createScope } = await import('@deepseek-ai/dsh-scope')
    const owner = createScope(f.ctx, f.agent)
    let bodies = 0
    f.scope.register(tool('lookup', async () => { bodies++; return 'used' }))
    const visible = (await f.declare()).step
    const lift = owner.ctx.get('tools')!.restrict({ deny: ['lookup'] })
    const hidden = (await f.declare()).step
    f.setRun(async tools => {
      await assert.rejects(tools.lookup!({ label: 'withdrawn' }), /unknown tool|not found|unavailable/i)
      return output('withdrawn')
    })
    assert.equal((await f.call(visible)).result.isError, false)
    lift()
    f.setRun(async tools => { assert.deepEqual(Object.keys(tools), []); return output('hidden earlier') })
    assert.equal((await f.call(hidden)).result.isError, false)
    const unguard = f.scope.guard(exec => exec.name === 'lookup' ? 'Example guard denied this call' : undefined)
    f.setRun(async tools => {
      await assert.rejects(tools.lookup!({ label: 'restored' }), /Example guard denied/)
      return output('denied')
    })
    assert.equal((await f.call((await f.declare()).step)).result.isError, false)
    assert.equal(bodies, 0)
    unguard()
  })

  it('checks the original definition again after an approval and records the resulting refusal', async t => {
    const f = await fixture(t)
    const asked = Promise.withResolvers<void>()
    const approval = Promise.withResolvers<string>()
    f.ctx.provide('approval' as never, { request: (request: { agent: object; toolName: string }) => {
      assert.equal(request.agent, f.agent); assert.equal(request.toolName, 'change_label'); asked.resolve(); return approval.promise
    } } as never)
    f.ctx.on('tools/pre-execute', async (exec, next) => exec.name === 'change_label' ? { kind: 'ask', reason: 'Approve example?' } : next())
    let bodies = 0
    const change = () => tool('change_label', async () => { bodies++; return 'changed' })
    const drop = f.scope.register(change())
    const step = (await f.declare()).step
    f.setRun(async tools => {
      await assert.rejects(tools.change_label!({ label: 'red' }), /unknown tool|not found|unavailable/i)
      return output('refused')
    })
    const result = f.call(step)
    await asked.promise
    drop(); f.scope.register(change()); approval.resolve('allowed-once')
    assert.equal((await result).result.isError, false)
    assert.equal(bodies, 0)
    const receipts = f.events.filter(e => e.type.startsWith('tool/ptc-dispatch'))
    assert.deepEqual(receipts.map(e => e.type), ['tool/ptc-dispatch-start', 'tool/ptc-dispatch'])
    assert.equal(receipts[0]!.data.subCallId, receipts[1]!.data.subCallId)
    assert.equal(receipts[1]!.data.error?.code, 'UNKNOWN_TOOL')
    assert.deepEqual(receipts[1]!.data.arguments, { label: 'red' })
  })

  it('returns canonical JSON to Python, logs the shaped receipt, and carries final images and turn completion', async t => {
    const f = await fixture(t)
    f.scope.register(defineTool({
      name: 'illustrate', description: 'An example image.', parameters: {},
      output: { schema: { type: 'string' }, render: () => [text('caption'), image] },
      async execute(_args, exec) { exec.concludeTurn(); return 'original value' },
    }))
    f.ctx.on('tools/ptc-dispatch-log' as never, (async () => [text('log preview')]) as never)
    f.setRun(async (tools, spec) => {
      assert.equal(await tools.illustrate!({}), 'original value')
      assert.equal(spec.pythonToolScope.agent, f.agent)
      return { output: [text('a'), text('b'), image, text('c')], outputTruncated: true }
    })
    const { result, contexts, concluded } = await f.call((await f.declare()).step)
    assert.deepEqual(result.value, { logs: ['a', 'b', 'c'], outputTruncated: true })
    assert.deepEqual(result.content, [text('ab'), image, text('c'), text('Output was truncated.')])
    assert.deepEqual(contexts.map(c => c.content), [[text('caption'), image]])
    assert.deepEqual(f.events.at(-1)?.data.content, [text('log preview')])
    assert.ok(concluded)
    f.ctx.on('tools/post-execute', async (exec, _result, next) => exec.name === 'illustrate' ? { kind: 'accept', content: [text('filtered')] } : next())
    assert.deepEqual((await f.call((await f.declare()).step)).contexts, [])
  })

  it('preserves failure output and images while honoring outer post-execute redaction', async t => {
    const f = await fixture(t)
    f.setRun(async () => ({ error: { kind: 'exception', message: 'example failure' }, output: [text('before'), image, text('after')] }))
    const withImage = (await f.call()).result
    assert.equal(withImage.error?.info?.code, 'CODE_RUN_FAILED')
    assert.deepEqual(withImage.content.slice(1), [text('before'), image, text('after')])
    f.setRun(async () => ({ error: { kind: 'timeout', message: 'example deadline' }, output: [text('progress')], outputTruncated: true }))
    const timeout = (await f.call()).result
    assert.match(timeout.error!.message, /timeout.*example deadline[\s\S]*Captured output:\nprogress[\s\S]*truncated/i)
    f.ctx.on('tools/post-execute', async (_exec, _result, _next) => ({ kind: 'block', feedback: [text('withheld')] }))
    f.setRun(async () => ({ output: [image] }))
    assert.deepEqual((await f.call()).result.content, [text('withheld')])
  })

  it('applies timeout-derived attempt limits even when Python catches a failed call', async t => {
    const f = await fixture(t, { maxSubCallsPerMinute: 1 })
    let bodies = 0
    f.scope.register(tool('lookup', async () => { bodies++; return 'used' }))
    f.setRun(async tools => {
      await assert.rejects(tools.lookup!({}), /label/)
      await assert.rejects(tools.lookup!({ label: 'second' }), /limit of 1/)
      return output('caught')
    })
    const { result } = await f.call()
    assert.equal(bodies, 0)
    assert.equal(result.error?.info?.code, 'CODE_RUN_FAILED')
    assert.match(result.error!.message, /call 2 was not dispatched/)
    assert.equal(f.events.filter(e => e.type === 'tool/ptc-dispatch-start').length, 1)
    assert.equal((await f.call(undefined, { args: { timeoutMs: 0 } })).result.error?.info?.code, 'INVALID_ARGS')
    assert.equal((await f.call(undefined, { args: { sandbox_permissions: 'danger-full-access' } })).result.error?.info?.code, 'INVALID_ARGS')
  })

  it('overlaps only parallel bodies, preserves submission order at post-execute, and drains cancellation', async t => {
    const f = await fixture(t, { maxParallelSubCalls: 2 })
    const gates = Array.from({ length: 5 }, () => ({ start: Promise.withResolvers<void>(), finish: Promise.withResolvers<void>() }))
    const started: string[] = [], committed: string[] = []
    const body = async ({ label }: { label: string }) => {
      const gate = gates[Number(label)]!
      started.push(label); gate.start.resolve(); await gate.finish.promise; return label
    }
    f.scope.register(tool('lookup', body, true)); f.scope.register(tool('change', body))
    f.ctx.on('tools/post-execute', async (exec, _result, next) => { if (exec.parent) committed.push((exec.arguments as { label: string }).label); return next() })
    f.setRun(async tools => {
      const values = await Promise.all(['lookup', 'lookup', 'lookup', 'change', 'lookup'].map((key, i) => tools[key]!({ label: String(i) })))
      return output(values.join(','))
    })
    const batch = f.call()
    await gates[1]!.start.promise; assert.deepEqual(started, ['0', '1'])
    gates[1]!.finish.resolve(); await gates[2]!.start.promise
    gates[2]!.finish.resolve(); assert.deepEqual(committed, [])
    gates[0]!.finish.resolve(); await gates[3]!.start.promise
    assert.deepEqual(committed, ['0', '1', '2']); assert.deepEqual(started, ['0', '1', '2', '3'])
    gates[3]!.finish.resolve(); await gates[4]!.start.promise; gates[4]!.finish.resolve()
    assert.deepEqual((await batch).result.value, { logs: ['0,1,2,3,4'] })
    const entered = Promise.withResolvers<void>(), abortSeen = Promise.withResolvers<void>(), cleanup = Promise.withResolvers<void>()
    f.scope.register(tool('wait_for_example', async (_args, exec) => {
      entered.resolve(); exec.signal.addEventListener('abort', () => abortSeen.resolve(), { once: true }); await cleanup.promise; return 'settled'
    }))
    let late!: PtcBindingFunction
    f.setRun(async tools => {
      late = tools.change!
      await assert.rejects(tools.wait_for_example!({ label: 'waiting' }), { name: 'AbortError' })
      return { output: [], error: { kind: 'abort', message: 'stopped, previous effects retained' } }
    })
    const controller = new AbortController()
    const cancelled = f.call(undefined, { signal: controller.signal })
    await entered.promise; controller.abort(); await abortSeen.promise; cleanup.resolve()
    assert.equal((await cancelled).result.error?.info?.code, 'ABORTED')
    await assert.rejects(late({ label: 'extra' }), { name: 'AbortError' })
    assert.equal(f.events.at(-1)?.data.error?.code, 'ABORTED')
  })
})
