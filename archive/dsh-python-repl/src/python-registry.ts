/** Python root for hosts with composable tool registries. The earlier executor loads its own entry. */
import { createRequire } from 'node:module'
import { isDeepStrictEqual } from 'node:util'
import type { Context } from '@deepseek-ai/cordis'
import { HarnessError, type ContentBlock, type ToolSchema } from '@deepseek-ai/dsh-llm'
import type { PtcBindingFunction, PtcRunFailure, PtcRunRequest, PtcRunSpec } from '@deepseek-ai/dsh-ptc-runtime'
import { defineTool, parameterSchemaSpecToJsonSchema, projectToolSchema, RUN_CODE_NAME, TOOL_ABORTED,
  ToolArgsError, ToolContextUnavailableError, type ToolDefinition, type ToolExecution } from '@deepseek-ai/dsh-tools'
import * as hostPipeline from '@deepseek-ai/dsh-tools/pipeline'
import { deepFreeze } from '@deepseek-ai/dsh-util-values'
import type { PythonToolScope } from './background-tools.ts'
import { CellToolCalls, type CellExecution, type ModelStep, type RegistryLimits } from './python-registry-calls.ts'

// Only this mode subpath loads the newer host packages. The plugin's main entry also runs against the earlier API.
const require = createRequire(import.meta.url)
const ptc = require('@deepseek-ai/dsh-tool-registry-ptc') as {
  Config: (config: Partial<RegistryLimits>) => RegistryLimits
  CodeRunFailedError: new (message: string, code?: 'CODE_RUN_FAILED' | 'CODE_RUN_UNAVAILABLE', options?: ErrorOptions) => HarnessError
}
export const Config = ptc.Config
export const name = 'python-tool-registry'
export const inject = ['tools', 'systemPrompt', 'ptcRuntime']

type EntrySource = {
  get(name: string, scope?: object): ToolDefinition | undefined
  getAll(scope?: object): readonly ToolDefinition[]
}
interface Entries extends EntrySource {
  register(definition: ToolDefinition): () => void
  include(source: EntrySource): () => void
  resolveAll(scope?: object): readonly ToolDefinition[]
}
const { ToolEntries } = hostPipeline as unknown as { ToolEntries: new (name: string) => Entries }

type Schema = ToolSchema & { output: ToolDefinition['output']['schema'] }
type OutputBlock = Extract<ContentBlock, { type: 'text' | 'image' }>
interface RunResult { output: OutputBlock[]; outputTruncated?: boolean; error?: PtcRunFailure }
interface PythonRuntime {
  language: string
  executionInstructions: string
  timeout: { defaultMs: number; maxMs: number }
  sandboxMode?: string
  resolve(request: PtcRunRequest & { discardCompletion: true }): PtcRunSpec
  run(spec: PtcRunSpec & { pythonToolScope: PythonToolScope }): Promise<RunResult>
  renderPythonSdk(agent: object, schemas: readonly Schema[]): string
}
interface Declaration {
  definitions: ReadonlyMap<string, ToolDefinition>
  schemas: readonly Schema[]
}

function runtimeOf(ctx: Context): PythonRuntime {
  const runtime = ctx.get('ptcRuntime') as unknown as PythonRuntime | undefined
  if (runtime?.language !== 'python' || typeof runtime.renderPythonSdk !== 'function' || runtime.sandboxMode !== undefined) {
    throw new ToolContextUnavailableError('This Python tool registry requires the dsh-python-repl runtime.')
  }
  return runtime
}

function parameters(runtime: PythonRuntime) {
  return {
    code: { type: 'string', required: true, description: 'Python code to execute in this persistent cell.' },
    description: { type: 'string', required: true, description: 'Short summary of this cell in active voice, shown in the UI.' },
    timeoutMs: { type: 'number', description: `Positive elapsed-time budget in milliseconds, including tool and approval waits. Default ${runtime.timeout.defaultMs}; capped at ${runtime.timeout.maxMs}.` },
  } as const
}

interface CellValue { logs: string[]; outputTruncated?: boolean }
function renderOutput(value: CellValue, blocks: OutputBlock[] = value.logs.map(text => ({ type: 'text', text }))): ContentBlock[] {
  const content: OutputBlock[] = []
  for (const block of blocks) {
    const last = content.at(-1)
    if (block.type === 'image') content.push(block)
    else if (last?.type === 'text') last.text += block.text
    else if (block.text) content.push({ type: 'text', text: block.text })
  }
  if (value.outputTruncated) content.push({ type: 'text', text: 'Output was truncated.' })
  return content.length ? content : [{ type: 'text', text: '(run_code completed with no output)' }]
}

/** The scope contributes its registrations through include(). A model step pins their identities and SDK together. */
export class PythonToolRegistry {
  private readonly entries = new ToolEntries('the Python tool registry')
  private readonly steps = new WeakMap<ModelStep, Declaration>()
  private readonly entry: ToolDefinition
  private readonly ctx: Context
  private readonly limits: RegistryLimits
  private readonly lifetime = new AbortController()
  private readonly runs = new Set<Promise<CellValue>>()
  private readonly images = new WeakMap<ToolExecution, { value?: CellValue; error?: HarnessError; blocks: OutputBlock[] }>()

  constructor(ctx: Context, config: Partial<RegistryLimits> = {}) {
    this.ctx = ctx
    this.limits = Config(config)
    this.entry = this.createEntry()
  }

  register(definition: ToolDefinition): () => void { return this.entries.register(definition) }
  include(source: EntrySource): () => void { return this.entries.include(source) }
  get(name: string): ToolDefinition | undefined { return name === RUN_CODE_NAME ? this.entry : undefined }
  getAll(): readonly ToolDefinition[] { return [this.entry] }

  private declarationFor(agent: CellExecution['agent'], step?: ModelStep): Declaration {
    if (step && (step.agent !== agent || !step.declares(this.entry))) {
      throw new ToolContextUnavailableError('This step did not declare the Python run_code entry for the calling agent.')
    }
    const cached = step && this.steps.get(step)
    if (cached) return cached
    const tools = this.entries.resolveAll(agent)
    const declaration = {
      definitions: new Map(tools.map(tool => [tool.name, tool])),
      schemas: deepFreeze(tools.map(tool => ({ ...projectToolSchema(tool, true), output: structuredClone(tool.output.schema) }))),
    }
    if (step) this.steps.set(step, declaration)
    return declaration
  }

  mountRoot(): void {
    const { ctx } = this
    const registry = this
    ctx.effect(function* () {
      yield (ctx.tools as unknown as { setRoot(root: PythonToolRegistry): () => void }).setRoot(registry)
      yield ctx.systemPrompt.section({
        name: 'tools:ptc-only', order: ctx.systemPrompt.getSectionOrder('PTC_ONLY'), interpolate: false,
        text: (context) => (context as { toolStep?: ModelStep }).toolStep?.declares(registry.entry)
          ? '`run_code` is the only directly callable tool. Use the Python bindings below inside a cell.' : '',
      })
      yield ctx.systemPrompt.section({
        name: 'tools:sdk', order: ctx.systemPrompt.getSectionOrder('TOOLS_SDK'), interpolate: false,
        text: (context) => {
          const step = (context as { toolStep?: ModelStep }).toolStep
          if (!step?.declares(registry.entry)) return ''
          return runtimeOf(ctx).renderPythonSdk(step.agent, registry.declarationFor(step.agent, step).schemas)
        },
      })
      yield () => registry.dispose()
    }, 'Python tool registry')
  }

  private async dispose(): Promise<void> {
    this.lifetime.abort(new Error('Python tool registry disposed'))
    await Promise.allSettled(this.runs)
  }

  private createEntry(): ToolDefinition {
    const definition = defineTool({
      name: RUN_CODE_NAME, description: 'Execute a persistent Python cell.', parameters: parameters(runtimeOf(this.ctx)),
      output: {
        schema: { type: 'object', additionalProperties: false, properties: {
          logs: { type: 'array', required: true, items: { type: 'string' } }, outputTruncated: { type: 'boolean' },
        } },
        render: (_args, value) => renderOutput(value),
      },
      presentCall: args => ({ card: 'generic', title: args.description, kind: 'execute', rawInput: args.code }),
      execute: async (args, exec) => {
        if (!args.description.trim()) throw new ToolArgsError(['description must not be empty'])
        if (args.timeoutMs !== undefined && !(Number.isFinite(args.timeoutMs) && args.timeoutMs > 0)) throw new ToolArgsError(['timeoutMs must be positive and finite'])
        if ('sandbox_permissions' in args || 'justification' in args) throw new ToolArgsError(['This Python runtime does not support sandbox escalation.'])
        if (!exec.agent) throw new ToolContextUnavailableError('A persistent Python cell requires an owning agent.')
        if (this.lifetime.signal.aborted) throw new ptc.CodeRunFailedError('Python tool registry disposed', 'CODE_RUN_UNAVAILABLE')
        const pending = this.run(args.code, args.timeoutMs, exec as CellExecution)
        this.runs.add(pending)
        try { return await pending } finally { this.runs.delete(pending) }
      },
      projectContent: (exec, result) => {
        const selected = this.images.get(exec)
        this.images.delete(exec)
        if (!selected) return undefined
        if (result.isError) {
          const error = selected.error
          if (!error || !isDeepStrictEqual(result.error, { message: error.message, info: { name: error.name, code: error.code } })
            || !isDeepStrictEqual(result.content, [{ type: 'text', text: `Error: ${error.message}` }])) return undefined
          return [...result.content, ...renderOutput({ logs: [] }, selected.blocks)]
        }
        if (!selected.value || !isDeepStrictEqual(result.value, selected.value) || !isDeepStrictEqual(result.content, renderOutput(selected.value))) return undefined
        return renderOutput(selected.value, selected.blocks)
      },
    })
    Object.defineProperties(definition, {
      description: { enumerable: true, get: () => `Execute a Python cell with the available tools. ${runtimeOf(this.ctx).executionInstructions}` },
      parameters: { enumerable: true, get: () => parameterSchemaSpecToJsonSchema(parameters(runtimeOf(this.ctx))) },
    })
    return definition
  }

  private async run(program: string, timeoutMs: number | undefined, exec: CellExecution): Promise<CellValue> {
    const runtime = runtimeOf(this.ctx)
    const { agent, toolStep } = exec
    const declared = this.declarationFor(agent, toolStep)
    const pipeline = new hostPipeline.ToolExecutionPipeline(this.ctx, {
      get: (name, scope, requestedStep: unknown) => {
        if (scope !== agent || requestedStep !== toolStep || this.lifetime.signal.aborted) return undefined
        const definition = declared.definitions.get(name)
        return definition && this.entries.get(name, scope) === definition ? definition : undefined
      },
    })
    const signal = AbortSignal.any([exec.signal, this.lifetime.signal])
    const calls = new CellToolCalls(this.ctx, exec, pipeline, this.limits, signal)
    const functions: Record<string, PtcBindingFunction> = Object.create(null)
    for (const schema of declared.schemas) functions[schema.name] = args => calls.call(schema, args)
    let result: RunResult
    try {
      const directories = this.ctx.get('workingDirectory' as never) as { ensure(agent: object, signal: AbortSignal): Promise<string> } | undefined
      if (!directories) throw new ToolContextUnavailableError('Python run_code requires workingDirectory.')
      const cwd = await directories.ensure(agent, calls.signal)
      calls.signal.throwIfAborted()
      const spec = runtime.resolve({
        program, cwd, stateOwner: agent, signal: calls.signal, discardCompletion: true,
        bindings: [{ global: 'tools', functions, errorClass: { name: 'ToolCallError', memberNameProperty: 'toolName' } }],
        ...(timeoutMs === undefined ? {} : { timeoutMs }),
      })
      calls.setTimeoutBudget(spec.timeoutMs)
      result = await runtime.run({ ...spec, pythonToolScope: {
        agent, rootCallId: exec.rootCallId, parent: exec.token, ...(toolStep === undefined ? {} : { toolStep }),
        schemas: declared.schemas, pipeline,
      } })
    } catch (error) {
      if (error instanceof HarnessError || (signal.aborted && (error === signal.reason || (error instanceof Error && error.name === 'AbortError')))) throw error
      throw new ptc.CodeRunFailedError(`code run failed: ${hostPipeline.toolErrorMessage(error)}`, 'CODE_RUN_FAILED', { cause: error })
    } finally { await calls.close() }
    const blocks = result.output
    const logs = blocks.flatMap(block => block.type === 'text' ? [block.text] : [])
    const hasImages = blocks.some(block => block.type === 'image')
    if (result.error || calls.limitError) {
      const failure = result.error
      const detail = [...new Set([calls.limitError?.message, failure?.message].filter(Boolean))].join('\n')
      const captured = !hasImages && logs.length ? `\nCaptured output:\n${logs.join('')}` : ''
      const message = `${detail}${captured}${result.outputTruncated ? '\nOutput was truncated.' : ''}`
      let error: HarnessError
      if (failure?.kind === 'abort' && exec.signal.aborted && !calls.limitError) {
        error = new HarnessError(`tool call aborted: ${message}`, TOOL_ABORTED)
        error.name = 'AbortError'
      } else {
        error = new ptc.CodeRunFailedError(`code run failed (${failure?.kind ?? 'exception'}): ${message}`)
      }
      if (hasImages) this.images.set(exec, { error, blocks })
      throw error
    }
    const value = { logs, ...(result.outputTruncated ? { outputTruncated: true } : {}) }
    if (hasImages) this.images.set(exec, { value, blocks })
    return value
  }
}

export function apply(ctx: Context, config: Partial<RegistryLimits>): void { new PythonToolRegistry(ctx, config).mountRoot() }
export default { name, inject, Config, apply }
