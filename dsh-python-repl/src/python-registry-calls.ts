/** Nested calls from one Python cell in a composable tool registry. */
import { scopeTarget } from '@deepseek-ai/dsh-scope'
import { deepFreeze, snapshotJsonValue } from '@deepseek-ai/dsh-util-values'
import type { Context } from '@deepseek-ai/cordis'
import { createUserMessage, type ContentBlock, type ToolSchema } from '@deepseek-ai/dsh-llm'
import type { PtcJsonValue } from '@deepseek-ai/dsh-ptc-runtime'
import type { ToolDefinition, ToolExecutionInput, ToolExecutionResult, ToolRunContext } from '@deepseek-ai/dsh-tools'
import { ToolExecutionPipeline, toolErrorMessage } from '@deepseek-ai/dsh-tools/pipeline'

// Both host PTC packages declare this message source under their respective package names.
declare module '@deepseek-ai/dsh-llm' {
  interface MessageSourceMap { 'ptc-mode': { kind: 'ptc-mode' } }
}

export interface RegistryLimits {
  maxSubCallsPerMinute: number
  maxParallelSubCalls: number
}

export interface ModelStep {
  readonly agent: NonNullable<ToolRunContext['agent']>
  declares(definition: ToolDefinition): boolean
}

export type CellExecution = ToolRunContext & { agent: NonNullable<ToolRunContext['agent']>; toolStep?: ModelStep }
type Input = ToolExecutionInput & { toolStep?: ModelStep }
interface DispatchEvent {
  rootCallId: CellExecution['rootCallId']
  parentCallId: CellExecution['callId']
  subCallId: Input['callId']
  name: string
  arguments: unknown
}
interface DispatchLog {
  append(type: 'tool/ptc-dispatch-start', event: DispatchEvent): void
  append(type: 'tool/ptc-dispatch', event: DispatchEvent & {
    isError: boolean; content: ContentBlock[]; error?: { name: string; code: string }; meta?: PtcJsonValue
  }): void
}
interface Pending {
  input: Input
  reply: PromiseWithResolvers<PtcJsonValue>
}
interface Running extends Pending {
  exclusive: boolean
  commit?: () => Promise<ToolExecutionResult>
}

/** A Python binding receives JSON. Images and notices stay with the host's final, policy-filtered result. */
export class CellToolCalls {
  readonly signal: AbortSignal
  private readonly controller = new AbortController()
  limitError?: Error
  private readonly ctx: Context
  private readonly parent: CellExecution
  private readonly pipeline: ToolExecutionPipeline
  private readonly limits: RegistryLimits
  private readonly session: DispatchLog
  private readonly carrier: object
  private readonly queued: Pending[] = []
  private readonly active: Running[] = []
  private readonly replies = new Set<Promise<PtcJsonValue>>()
  private readonly receipts = new Set<Promise<void>>()
  private receiptFailure?: Error
  private driving = false
  private runningBodies = 0
  private attempts = 0
  private allowance = 0

  constructor(ctx: Context, parent: CellExecution, pipeline: ToolExecutionPipeline, limits: RegistryLimits, signal: AbortSignal) {
    this.ctx = ctx
    this.parent = parent
    this.pipeline = pipeline
    this.limits = limits
    this.session = parent.agent.session as unknown as DispatchLog
    this.carrier = scopeTarget(ctx.tools, parent.agent)
    this.signal = AbortSignal.any([signal, this.controller.signal])
  }

  setTimeoutBudget(timeoutMs: number | null): void {
    this.allowance = timeoutMs === null ? Infinity : Math.floor(timeoutMs / 60_000 * this.limits.maxSubCallsPerMinute)
  }

  async call(schema: ToolSchema, args: unknown): Promise<PtcJsonValue> {
    if (this.signal.aborted) throw this.abortError()
    const attempt = ++this.attempts
    if (attempt > this.allowance) {
      this.limitError = new Error(`run_code exceeded its limit of ${this.allowance} tool calls (${this.limits.maxSubCallsPerMinute} per minute of its timeout); call ${attempt} was not dispatched.`)
      this.controller.abort(this.limitError)
      throw this.limitError
    }
    const detached = snapshotJsonValue(args)
    if (detached === undefined) throw new Error('tool arguments must be lossless JSON')
    const parent = this.parent
    const input: Input = {
      callId: `${parent.callId}:ptc:${attempt}` as typeof parent.callId,
      rootCallId: parent.rootCallId, parent: parent.token, agent: parent.agent,
      ...(parent.toolStep === undefined ? {} : { toolStep: parent.toolStep }),
      name: schema.name, schema, arguments: deepFreeze(detached), signal: this.signal,
    }
    const reply = Promise.withResolvers<PtcJsonValue>()
    this.replies.add(reply.promise)
    this.queued.push({ input, reply })
    void this.drive()
    try { return await reply.promise } finally { this.replies.delete(reply.promise) }
  }

  /** Cancel unstarted and in-flight calls, then finish their host receipts before the outer call closes. */
  async close(): Promise<void> {
    this.controller.abort(new Error('run_code settled'))
    for (const { reply } of this.queued.splice(0)) reply.reject(this.abortError())
    await Promise.allSettled(this.replies)
    await Promise.all(this.receipts)
    if (this.receiptFailure) throw this.receiptFailure
  }

  private abortError(): Error {
    const error = new Error(`run_code is over (${toolErrorMessage(this.signal.reason)})`)
    error.name = 'AbortError'
    return error
  }

  /** One ordered lane for policy and settlement. Only tool bodies classified as parallel can overlap. */
  private async drive(): Promise<void> {
    if (this.driving) return
    this.driving = true
    try {
      for (;;) {
        const first = this.active[0]
        if (first?.commit) {
          try { await this.deliver(first, await first.commit()) } catch (error) { first.reply.reject(error) }
          this.active.shift()
          continue
        }
        const next = this.queued[0]
        if (!next) return
        if (this.signal.aborted) {
          this.queued.shift()
          next.reply.reject(this.abortError())
          continue
        }
        if (first?.exclusive || this.runningBodies >= this.limits.maxParallelSubCalls) return
        const exclusive = this.pipeline.executionMode(next.input).kind !== 'parallel'
        if (exclusive && first) return
        this.queued.shift()
        const slot: Running = { ...next, exclusive }
        this.active.push(slot)
        this.runningBodies++
        await this.start(slot)
      }
    } finally { this.driving = false }
  }

  private event(input: Input) {
    return {
      rootCallId: this.parent.rootCallId, parentCallId: this.parent.callId,
      subCallId: input.callId, name: input.name, arguments: input.arguments,
    }
  }

  private ready(slot: Running, commit: () => Promise<ToolExecutionResult>): void {
    slot.commit = commit
    this.runningBodies--
    void this.drive()
  }

  private async start(slot: Running): Promise<void> {
    try {
      this.session.append('tool/ptc-dispatch-start', this.event(slot.input))
      const prepared = await this.pipeline.prepare(slot.input)
      if (prepared.kind !== 'dispatch') {
        this.ready(slot, () => this.pipeline.complete(prepared.exec, prepared))
        return
      }
      void this.pipeline.dispatch(prepared.exec).then(
        outcome => this.ready(slot, () => this.pipeline.complete(prepared.exec, outcome)),
        error => this.ready(slot, () => Promise.reject(error)),
      )
    } catch (error) { this.ready(slot, () => Promise.reject(error)) }
  }

  private async deliver(slot: Running, result: ToolExecutionResult): Promise<void> {
    if (!result.isError && result.content.some(block => block.type === 'image')) {
      this.parent.deferContext(createUserMessage({ content: result.content, source: { kind: 'ptc-mode' } }))
    }
    for (const context of result.additionalContexts ?? []) this.parent.deferContext(context)
    if (result.concludesTurn) this.parent.concludeTurn()

    // A spill listener can take time. The cell gets the full result immediately, while the log keeps its own projection.
    const receipt = this.record(slot.input, result).catch(error => {
      this.receiptFailure ??= new Error(`Could not record Python tool result: ${toolErrorMessage(error)}`, { cause: error })
    }).finally(() => { this.receipts.delete(receipt) })
    this.receipts.add(receipt)
    if (this.signal.aborted) slot.reply.reject(this.abortError())
    else if (result.isError) {
      const error = new Error(result.error.message)
      if (result.error.info?.name === 'AbortError' || result.error.info?.code === 'APPROVAL_CANCELLED') error.name = 'AbortError'
      slot.reply.reject(error)
    } else slot.reply.resolve(result.value)
    if (this.receipts.size > this.limits.maxParallelSubCalls) await Promise.race(this.receipts)
  }

  private async record(input: Input, result: ToolExecutionResult): Promise<void> {
    const dispatch = {
      exec: this.parent, agent: this.parent.agent, subCallId: input.callId,
      name: input.name, isError: result.isError, content: result.content,
    }
    let content: ContentBlock[] = result.content
    try {
      content = await this.ctx.waterfall(this.carrier as never, 'tools/ptc-dispatch-log', dispatch, async () => result.content)
    } catch (error) {
      this.ctx.logger.warn(`Could not shape Python tool log for ${input.name}: ${toolErrorMessage(error)}`)
    }
    this.session.append('tool/ptc-dispatch', {
      ...this.event(input), isError: result.isError, content,
      ...(result.error?.info === undefined ? {} : { error: result.error.info }),
      ...(result.meta === undefined ? {} : { meta: result.meta }),
    })
  }
}
