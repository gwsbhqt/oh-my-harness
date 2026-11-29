import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { it } from 'node:test'
import { createAssistantMessage, createToolResultMessage, createUserMessage, ToolCallId, type ContentBlock, type FinishReason, type UserMessage } from '@deepseek-ai/dsh-llm'
import type { SessionEventNotification } from '@deepseek-ai/dsh-sdk-protocol'
import type {} from '@deepseek-ai/dsh-agent'

type SessionEvent = SessionEventNotification['event']
type Draft<E = SessionEvent> = E extends SessionEvent ? Omit<E, 'seq' | 'time'> : never
type Settlement = Extract<SessionEvent, { type: 'assistant/message' }>['data']
const { apply } = await import(new URL('../scripts/benchmark-final-format.mjs', import.meta.url).href) as {
  apply(ctx: EventEmitter): void
}
const opening = '使用当前专用工作区。最终答复仅提交题面要求的 JSON 对象。'
const prompt = `${opening}\r\n统计虚构样本中的条目。`
const prefix = '[benchmark-final-format]'
const text = (value: string) => ({ type: 'text' as const, text: value })
const human = (value: string) => createUserMessage({ source: { kind: 'user' }, content: [text(value)] })
const route = { provider: 'example-provider', model: 'example-model' }
const failure = { code: 'UNKNOWN' as const, message: 'fixture failure' }

function host() {
  const ctx = new EventEmitter()
  apply(ctx)
  return ctx
}

function lane(ctx = host(), header: { origin?: 'subagent', delegationDepth?: number } = {}) {
  const session = { header }
  const trace: SessionEvent[] = []
  const nextStep: UserMessage[] = []
  let turn = 0, step = 0

  function append(draft: Draft) {
    const event = { ...draft, seq: trace.length as SessionEvent['seq'], time: 1 }
    trace.push(event)
    ctx.emit('session/event', session, event)
    return event
  }
  const agent = { session, inbox: { nextStep, prepend(target: 'next-step', message: UserMessage) {
    assert.equal(target, 'next-step')
    nextStep.unshift(message)
    append({ type: 'agent/inbox/spliced', data: { target, start: 0, inserted: [message] } })
  } } }
  function admit(message: UserMessage) {
    append({ type: 'user/message', surfaceOp: 'append', data: message })
  }
  function enter() {
    const claimed = nextStep.splice(0)
    if (claimed.length) append({ type: 'agent/inbox/spliced', data: { target: 'next-step', start: 0, removedCount: claimed.length, inserted: [] } })
    append({ type: 'step/start', data: { turn, step: ++step } })
    claimed.forEach(admit)
  }
  function open(input?: string) {
    const message = input === undefined ? undefined : human(input)
    if (message) append({ type: 'agent/inbox/spliced', data: { target: 'next-turn', start: 0, inserted: [message] } })
    append({ type: 'turn/start', data: { turn: ++turn } })
    if (message) append({ type: 'agent/inbox/spliced', data: { target: 'next-turn', start: 0, removedCount: 1, inserted: [] } })
    step = 0
    enter()
    if (message) admit(message)
  }
  function reply(content: ContentBlock[], finish?: FinishReason, details: Partial<Settlement> = {}) {
    const stream: Settlement['stream'] = []
    for (const [index, block] of content.entries()) {
      stream.push({ type: 'chunk', time: 1, chunk: { type: 'block-end', index, block } })
    }
    if (finish) stream.push({ type: 'chunk', time: 1, chunk: { type: 'finish', reason: finish } })
    const message = createAssistantMessage({ source: route, content })
    append({ type: 'assistant/message', surfaceOp: 'append', data: { turn, step, message, stream, ...details } })
    return message
  }
  function closeStep() { append({ type: 'step/end', data: { turn, step } }) }
  function stopping(signal = new AbortController().signal, atTurn = turn) {
    ctx.emit('agent/turn-stopping', { agent, turn: atTurn, signal })
  }
  function tool(name: string) {
    const call = { type: 'tool-call' as const, id: ToolCallId(`fixture-${turn}`), name, arguments: '{}' }
    reply([text('先执行操作'), call], { kind: 'stop' })
    const { seq } = append({ type: 'tool/call', data: { turn, step, callId: call.id, name, arguments: '{}' } })
    const message = createToolResultMessage({ callId: call.id, content: [text('虚构结果')], isError: false })
    append({ type: 'tool/result', surfaceOp: 'append', sourceEventSeqs: [seq], data: { turn, step, message } })
  }
  function finish() {
    closeStep()
    stopping()
  }
  function close(reason: Extract<SessionEvent, { type: 'turn/end' }>['data']['reason'] = { kind: 'completed' }) {
    append({ type: 'turn/end', data: { turn, reason } })
  }
  const inject = (message: UserMessage) => agent.inbox.prepend('next-step', message)
  return { open, enter, admit, reply, tool, closeStep, stopping, finish, close, append, inject, nextStep, trace }
}

it('接受公开首轮能读取的整条答复，包括单一围栏、分块文本和宽松数字', () => {
  const accepted = [
    '{}', ' \n\t{"empty":[]}\r\n', JSON.stringify({ note: ' `NaN` \u0000' }),
    '```\n{}\n```', ' \r\n```JsOn \t\r\n{"a":1}\r\n```\n',
    '\u0085\u001c```json\n\n{"a": 1, "a": 2}\n```\u0085',
    '{"n":[NaN,Infinity,-Infinity],"Infinity":"\\\"NaN","other":1e400}',
  ]
  const s = lane()
  for (const value of accepted) {
    s.open(prompt)
    s.reply([text(value.slice(0, 2)), { type: 'reasoning', text: '中间想法' }, text(value.slice(2))])
    s.finish()
    assert.equal(s.nextStep.length, 0, value)
    s.close()
  }
})

it('对整条读不成对象的答复纠正一次，不从说明或多个围栏里抽取', () => {
  for (const value of [
    '完成\n{"n":1}', '{"n":1}\n完成', '{} {}', '[]', 'null', 'true', '2', '"{}"', '{"n":}', '{}.',
    '```json\n{}\n```\n```json\n{}\n```', '```js\n{}\n```', '```json {} ```', '```json\n{}',
    '{"n":-NaN}', '{"n":1NaN}', '{"n":+Infinity}', '\ufeff{}',
  ]) {
    const s = lane()
    s.open(prompt)
    s.reply([text(value)], { kind: 'stop' })
    s.finish()
    assert.equal(s.nextStep.length, 1, value)
  }
})

it('仅接受第一步主持人首行明确委托，排队、引用、后续转向和子任务不能开启', () => {
  const context = createUserMessage({ source: { kind: 'tool', callId: ToolCallId('fixture-tool') }, content: [text(prompt)] })
  const s = lane()
  for (const input of [undefined, '只需回答', `转述\n${opening}`, ` ${opening}`, `${opening} 另加一句`]) {
    s.open(input)
    s.append({ type: 'agent/inbox/spliced', data: { target: 'next-turn', start: 0, inserted: [human(prompt)] } })
    s.admit(context)
    s.reply([text('普通回答')])
    s.finish()
    assert.equal(s.nextStep.length, 0, input)
    s.close()
  }
  for (const laterStep of [false, true]) {
    s.open('普通问题')
    if (laterStep) {
      s.closeStep()
      s.enter()
    }
    s.admit(human(prompt))
    s.reply([text('普通回答')])
    s.finish()
    assert.equal(s.nextStep.length, 0)
    s.close()
  }
  for (const header of [{ origin: 'subagent' as const }, { delegationDepth: 1 }]) {
    const child = lane(host(), header)
    child.open(prompt)
    child.reply([text('模型转述的委托')])
    child.finish()
    assert.equal(child.nextStep.length, 0)
  }
  s.open()
  s.admit(context)
  s.admit(human(opening))
  s.reply([text('这里确有主持人委托')])
  s.finish()
  assert.equal(s.nextStep.length, 1)
})

it('保留首次、带固定标记的纠正以及最终答复，同一回合用尽机会后再停也不重发', () => {
  const s = lane()
  s.open(prompt)
  const first = s.reply([text('提交结果\n{"fixture_secret":7}')], { kind: 'stop' })
  s.finish()
  s.stopping()
  const [notice] = s.nextStep
  assert.equal(s.nextStep.length, 1)
  assert.ok(notice)
  assert.equal(notice.role, 'user')
  assert.equal(notice.source.kind, 'benchmark-final-format')
  assert.match(notice.id, /^[\da-f-]{36}$/i)
  const block = notice.content[0]
  assert.ok(notice.content.length === 1 && block?.type === 'text' && block.text.startsWith(prefix))
  assert.match(block.text, /只重新提交最终文本/)
  assert.match(block.text, /不要调用工具、重做任务或重复执行任何操作/)
  assert.doesNotMatch(block.text, /fixture_secret|虚构样本|7/)

  s.enter()
  const final = s.reply([text('仍然格式有误')], { kind: 'stop' })
  s.finish()
  s.close()
  s.stopping()
  assert.equal(s.nextStep.length, 0)
  const visible = s.trace.flatMap<UserMessage | typeof first>(e => {
    if (e.type === 'assistant/message') return [e.data.message]
    return e.type === 'user/message' && e.data.id === notice.id ? [e.data] : []
  })
  assert.deepEqual(visible, [first, notice, final])
  assert.deepEqual(s.trace.flatMap(e => e.type === 'agent/inbox/spliced' && e.data.target === 'next-step' ? e.data.inserted : []), [notice])

  s.open('普通问题')
  s.reply([text('普通回答')])
  s.finish()
  s.close()
  assert.equal(s.nextStep.length, 0)
  s.open(prompt)
  s.reply([text('另一轮答卷')])
  s.finish()
  assert.equal(s.nextStep.length, 1)
  assert.notEqual(s.nextStep[0]?.id, notice.id)
})

it('两种模式的工具都可直接结束回合，也可在工具步骤后提交最终文本', () => {
  for (const name of ['read', 'run_code']) {
    const s = lane()
    s.open(prompt)
    s.tool(name)
    s.finish() // 工具自己结束回合，前言没有构成答卷。
    assert.equal(s.nextStep.length, 0, name)
    s.close()

    s.open(prompt)
    s.tool(name)
    s.closeStep()
    s.enter()
    s.reply([text('已完成操作')])
    s.finish()
    assert.equal(s.nextStep.length, 1, name)
    s.enter()
    s.reply([text('{"n":2}')])
    s.finish()
    s.close()
    assert.equal(s.nextStep.length, 0)
    assert.equal(s.trace.filter(e => e.type === 'tool/call' && e.data.turn === 2).length, 1)
  }
})

it('无终答、出错、取消、中断、工具结束标记和达到输出上限时均不纠正', () => {
  const scenarios: Array<[string, (s: ReturnType<typeof lane>) => void]> = [
    ['没有助手消息', () => {}],
    ['没有内容', s => s.reply([])],
    ['只有空白', s => s.reply([text(' \t\r\n')])],
    ['只有推理', s => s.reply([{ type: 'reasoning', text: '分析过程' }])],
    ['中断前的文本', s => s.reply([text('部分结果')], undefined, { interrupted: true })],
    ['结束于工具请求', s => s.reply([text('工具前言')], { kind: 'tool-calls' })],
    ['输出达到上限', s => s.reply([text('截断')], { kind: 'max-tokens' })],
    ['达到上限后又有新步骤', s => {
      s.reply([text('截断')], { kind: 'max-tokens' })
      s.closeStep()
      s.enter()
      s.reply([text('后续文本')])
    }],
    ['新步骤没有最终答复', s => {
      s.reply([text('旧答复')])
      s.closeStep()
      s.enter()
    }],
  ]
  for (const kind of ['error', 'aborted'] as const) {
    scenarios.push([kind, s => s.append({ type: 'assistant/attempt', data: { turn: 1, step: 1, stream: [
      { type: 'chunk', time: 1, chunk: { type: 'finish', reason: { kind, failure } } },
    ] } })])
  }
  for (const [label, setup] of scenarios) {
    const s = lane()
    s.open(prompt)
    setup(s)
    s.finish()
    assert.equal(s.nextStep.length, 0, label)
  }
  const s = lane()
  s.open(prompt)
  s.reply([text('残留文本')])
  s.closeStep()
  s.stopping(AbortSignal.abort())
  assert.equal(s.nextStep.length, 0)
  s.close({ kind: 'aborted', reason: { kind: 'user' } })
  s.stopping()
  assert.equal(s.nextStep.length, 0)
})

it('交错的会话和回合互不串用，已有同一步的消息时等宿主继续', () => {
  const ctx = host()
  const a = lane(ctx), b = lane(ctx)
  a.open(prompt)
  b.open('普通问题')
  a.reply([text('旧草稿')])
  b.reply([text('普通回答')])
  a.closeStep()
  b.finish()
  a.stopping(undefined, 2)
  assert.equal(a.nextStep.length, 0)
  assert.equal(b.nextStep.length, 0)
  a.inject(human('现在只需普通回答'))
  a.stopping()
  assert.equal(a.nextStep.length, 1)
  a.enter()
  a.reply([text('已按新要求回答')])
  a.finish()
  a.close()
  assert.equal(a.nextStep.length, 0)
  b.close()
  b.open(prompt)
  b.reply([text('其他回合的答复')], undefined, { turn: 1 })
  b.reply([text('其他步骤的答复')], undefined, { step: 2 })
  b.finish()
  assert.equal(b.nextStep.length, 0)
})
