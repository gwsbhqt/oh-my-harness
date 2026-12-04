import { randomUUID } from 'node:crypto'

/**
 * 两种模式的隔离宿主 profile 使用相同的配置。把本模块放在 cordis.patch.yml 旁，
 * 并在该补丁的顶层加入以下条目。模块、补丁及其父目录均须在模型可写范围外。
 *
 * - insert:
 *     - id: benchmark-final-format
 *       name: ./benchmark-final-format.mjs
 */
const opening = '使用当前专用工作区。最终答复仅提交题面要求的 JSON 对象。'
const source = 'benchmark-final-format'
const notice = `[${source}] 请沿用已有结果，只重新提交最终文本。整条答复仅写一个 JSON 对象。不要调用工具、重做任务或重复执行任何操作。`

function visibleText(message) {
  return message.content.filter(block => block.type === 'text').map(block => block.text).join('')
}

// 首轮阅卷器使用 Python str.strip()，其空白字符集合与 JS trim() 有差别。
const whitespace = /[\p{White_Space}\u001c-\u001f]/u
function strip(text) {
  let start = 0, end = text.length
  while (start < end && whitespace.test(text[start])) start++
  while (start < end && whitespace.test(text[end - 1])) end--
  return text.slice(start, end)
}

function readableObject(text) {
  const fence = /^```(?:json)?[\p{White_Space}\u001c-\u001f]*\n([\s\S]*?)\n```$/iu.exec(text)
  const body = fence ? strip(fence[1]) : text
  if (!body.startsWith('{')) return false
  // 首轮 DSH 的 json.loads 也接受这三个常量。仅在语法检查副本里替换，保留引号内原文。
  const json = /NaN|Infinity/.test(body)
    ? body.replace(/"[^"\\]*(?:\\[\s\S][^"\\]*)*"|-?Infinity|NaN/g, token => token.startsWith('"') ? token : 'null')
    : body
  try {
    JSON.parse(json)
    return true
  } catch {
    return false
  }
}

export function apply(ctx) {
  const turns = new WeakMap()

  ctx.on('session/event', (session, { type, data, surfaceOp }) => {
    if (type === 'turn/start') {
      if (session.header.origin === 'subagent' || session.header.delegationDepth > 0) return
      turns.set(session, { turn: data.turn, step: 0, enabled: false, reply: undefined })
      return
    }
    const state = turns.get(session)
    if (!state) return
    if (type === 'user/message') {
      if (surfaceOp !== 'append' || data.role !== 'user') return
      if (data.source.kind === source) turns.delete(session)
      if (data.source.kind !== 'user') return
      if (!state.enabled && state.step === 1 && visibleText(data).split(/\r?\n/, 1)[0] === opening) {
        state.enabled = true
      } else {
        turns.delete(session)
      }
      return
    }
    if (data?.turn !== state.turn) return
    if (type === 'turn/end') {
      turns.delete(session)
      return
    }
    if (type === 'step/start') {
      state.step = data.step
      state.reply = undefined
      return
    }
    if (!state.enabled || data.step !== state.step) return
    if (type === 'assistant/attempt') state.reply = undefined
    if (type !== 'assistant/message' || surfaceOp !== 'append') return

    state.reply = undefined
    const finish = data.stream.findLast(record => record.type === 'chunk' && record.chunk.type === 'finish')
    const reason = finish?.chunk.reason.kind ?? 'stop' // 宿主在流未给出 finish 时按正常停止处理。
    if (reason === 'max-tokens') {
      turns.delete(session) // 后续步骤即使正常停止，宿主仍保留本回合的输出上限标记。
      return
    }
    if (reason !== 'stop' || data.interrupted) return
    const message = data.message
    if (message.role === 'assistant' && message.source.kind === 'model' && !message.content.some(block => block.type === 'tool-call')) {
      state.reply = message
    }
  })

  ctx.on('agent/turn-stopping', ({ agent, turn, signal }) => {
    const state = turns.get(agent.session)
    if (!state?.reply || state.turn !== turn || signal.aborted || agent.inbox.nextStep.length) return
    const text = strip(visibleText(state.reply))
    if (!text || readableObject(text)) return

    turns.delete(agent.session) // prepend 同步发布收件箱事件，先消耗本回合唯一一次纠正机会。
    agent.inbox.prepend('next-step', {
      id: randomUUID(),
      role: 'user',
      source: { kind: source, form: 'notice', summary: '请重新提交 JSON 格式的最终答复' },
      content: [{ type: 'text', text: notice }],
    })
  })
}
