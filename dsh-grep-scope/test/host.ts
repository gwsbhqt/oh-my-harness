/** 0.2.2-rc.1 起的宿主测试搭法：AgentRegistry 依赖会话投影，工具执行改由执行器插件按批处理。 */
import type { Context } from '@deepseek-ai/cordis'
import { AgentRegistry } from '@deepseek-ai/dsh-agent'
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection'
import { ToolRuntime, type ToolExecutionResult } from '@deepseek-ai/dsh-tools'
import * as SearchProvider from '@deepseek-ai/dsh-tool-fs-search'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const require = createRequire(import.meta.url)

/** alpha 使用根注册表新包名；rc 开发依赖仍提供旧执行器包名。 */
export async function loadFirstAvailable(names: string[]): Promise<Record<string, any>> {
  for (const name of names) {
    try {
      return await import(pathToFileURL(require.resolve(name)).href)
    } catch (error) {
      if ((error as { code?: unknown }).code !== 'MODULE_NOT_FOUND') throw error
    }
  }
  throw new Error(`找不到测试宿主模块：${names.join(' 或 ')}`)
}

export async function mountAgents(ctx: Context): Promise<void> {
  if ((ctx as unknown as { get(name: string): unknown }).get('sessionProjections') === undefined) await ctx.plugin(SessionProjectionRegistry as never, {} as never)
  await ctx.plugin(AgentRegistry)
}

export async function mountSearchProvider(ctx: Context) {
  return ctx.plugin(SearchProvider, { sampleOverCapGlobResults: false })
}

export async function mountNativeTools(ctx: Context): Promise<void> {
  await ctx.plugin(ToolRuntime)
  const NativeRegistry = await loadFirstAvailable([
    '@deepseek-ai/dsh-tool-registry-native',
    '@deepseek-ai/dsh-tool-executor-native',
  ])
  await ctx.plugin(NativeRegistry as any)
}

interface Call { callId: string; name: string; arguments: Record<string, unknown>; agent?: unknown; signal: AbortSignal }
interface Batch { execute(input: unknown): Promise<{ results: readonly { result: ToolExecutionResult }[] }> }

/** 单次调用包成一批：模型原样的调用块进去，取回这一条的结果。 */
export async function executeOne(registry: unknown, call: Call): Promise<ToolExecutionResult> {
  const batch = await (registry as Batch).execute({
    calls: [{ type: 'tool-call', id: call.callId, name: call.name, arguments: JSON.stringify(call.arguments) }],
    signal: call.signal,
    ...(call.agent === undefined ? {} : { agent: call.agent }),
  })
  return batch.results[0]!.result
}
