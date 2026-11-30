import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { test } from 'node:test'
import { Context } from '@deepseek-ai/cordis'
import type { Agent } from '@deepseek-ai/dsh-agent'
import { executeOne, loadFirstAvailable, mountAgents, mountNativeTools, mountSearchProvider } from './host.ts'
import { LocalSubprocessRuntime } from '@deepseek-ai/dsh-subprocess-local'
import { createScope } from '@deepseek-ai/dsh-scope'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import { projectToolSchema, type ToolDefinition } from '@deepseek-ai/dsh-tools'
import { fakeWorkingDirectory } from './working-directory.ts'
import { apply } from '../src/index.ts'

const tick = () => new Promise<void>(resolve => setImmediate(resolve))

test('provider registration respects later restrictions, reaches the program SDK and restores on unload', async () => {
  const ctx = new Context()
  await mountAgents(ctx)
  await ctx.plugin(SystemPrompt)
  await mountNativeTools(ctx)
  await ctx.plugin(LocalSubprocessRuntime)
  const moved = new Map<string, string>()
  ctx.provide('workingDirectory', fakeWorkingDirectory(moved) as never)
  await tick()
  assert.ok(ctx.get('subprocess'))
  const ancestor = { id: 'preset' }
  const ancestorScope = createScope(ctx, ancestor)
  const dir = mkdtempSync(join(tmpdir(), 'grep-scope-integration-'))
  mkdirSync(join(dir, '.hidden'))
  writeFileSync(join(dir, 'visible.txt'), 'needle_here\n')
  writeFileSync(join(dir, '.hidden', 'hidden.txt'), 'needle_here\n')
  const agent = { id: 'grep-agent', sessionId: 'grep-agent' } as unknown as Agent
  const agentScope = createScope(ctx, agent, { parent: ancestor })
  Object.defineProperty(agent, 'ctx', { value: agentScope.ctx })
  Object.defineProperty(agent, 'session', { value: { id: 'grep-agent', header: { id: 'grep-agent', cwd: dir } } })
  const registry = ctx.get('tools')!
  const stop = ctx.agents.register(agent)
  const plugin = await ctx.plugin({ apply })
  assert.equal(registry.get('grep', agent), undefined, 'the extension alone grants no search tools')
  const provider = await mountSearchProvider(ancestorScope.ctx)
  try {
    const replacement = registry.get('grep', agent)
    assert.ok(replacement)
    assert.equal(registry.get('grep', ancestor), replacement)
    const lift = agent.ctx.get('tools')!.restrict({ deny: ['grep'] })
    assert.equal(registry.get('grep', agent), undefined, 'a later restriction also hides the replacement')
    assert.ok(registry.get('glob', agent))
    lift()
    // rc 的执行器直接列可见定义；alpha 改从原生根注册表读取，再生成对应语言的程序接口。
    const scopedRegistry = registry as unknown as {
      setRoot?: unknown
      getAll(scope: unknown): readonly ToolDefinition[]
      definitions(scope: unknown): readonly ToolDefinition[]
    }
    const rows = typeof scopedRegistry.setRoot === 'function'
      ? scopedRegistry.getAll(agent)
      : scopedRegistry.definitions(agent)
    const schema = rows.filter(row => row.name === 'grep').map(row => ({ ...projectToolSchema(row, false), output: row.output.schema }))[0]
    assert.ok(schema)
    assert.ok('scope' in (schema.parameters as { properties: Record<string, unknown> }).properties)
    const ptc = await loadFirstAvailable([
      '@deepseek-ai/dsh-tool-registry-ptc',
      '@deepseek-ai/dsh-tool-executor-ptc',
    ])
    const typescript = 'renderToolsSdk' in ptc
    const sdk = typescript ? ptc['renderToolsSdk']([schema]) : ptc['renderToolsSdkPy']!([schema])
    assert.match(sdk, /scope/)
    assert.match(sdk, typescript ? /unreadable\?:/ : /unreadable: NotRequired\[/, 'the partial-result field is optional so the official {matches} shape stays valid')
    assert.match(replacement.description, /scope all includes hidden and ignored/)
    const call = async (scope: 'normal' | 'all') => executeOne(registry, {
      callId: `grep-${scope}` as never, name: 'grep', arguments: { pattern: 'needle_here', scope },
      agent, signal: new AbortController().signal,
    })
    const normal = await call('normal')
    assert.equal(normal.isError, false, JSON.stringify(normal))
    assert.equal((normal.value as { matches: unknown[] }).matches.length, 1)
    const all = await call('all')
    assert.equal(all.isError, false, JSON.stringify(all))
    assert.equal((all.value as { matches: unknown[] }).matches.length, 2)
    const elsewhere = join(dir, 'elsewhere')
    mkdirSync(elsewhere)
    moved.set('grep-agent', elsewhere)
    const afterCd = await executeOne(registry, {
      callId: 'grep-after-cd' as never, name: 'grep', arguments: { pattern: 'needle_here', path: 'missing' },
      agent, signal: new AbortController().signal,
    })
    assert.equal(afterCd.isError, true)
    assert.match(JSON.stringify(afterCd), new RegExp(`相对路径按工作区 ${elsewhere.replace(/[/.]/g, '\\$&')} 解析`), 'paths resolve against the current working directory, not the starting one')
    moved.delete('grep-agent')
    await plugin.dispose()
    const restored = registry.get('grep', agent)
    assert.ok(restored)
    assert.notEqual(restored, replacement)
    assert.equal(Object.hasOwn((restored.parameters as { properties: object }).properties, 'scope'), false)
  } finally {
    await plugin.dispose()
    await provider.dispose()
    stop()
    assert.equal(registry.get('grep', agent), undefined)
    await agentScope.dispose()
    await ancestorScope.dispose()
    rmSync(dir, { recursive: true, force: true })
  }
})
