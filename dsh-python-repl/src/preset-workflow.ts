/**
 * Configure presets for the Host Python runtime.
 *
 * This plugin replaces the Host-level `ptcRuntime` with the Python kernel, and
 * `@deepseek-ai/dsh-workflow-ptc` throws while loading under any runtime whose
 * language is not `typescript`. The `cordis` and `standard` presets mount it in
 * their `delegation` group, so the whole preset would fail to load. Python
 * cells provide subagent orchestration here; switch off each enabled workflow
 * row, as the shipped PTC preset does, without retaining a TypeScript runtime.
 * The Host-level rows are switched off in this plugin's cordis.patch.yml.
 * The PTC preset also needs a Python root when its declared registry only accepts TypeScript.
 *
 * A profile patch cannot reach rows inside a preset declaration. So the rewrite
 * happens on the preset registry's own records, and each record is remounted
 * with the registry's own generation semantics.
 *
 * @module
 */

import type { Context } from '@deepseek-ai/cordis'
import { updateWorkflowGuard } from '../../tooling/runtime/workflow-guard.mjs'
import { PTC_ID, updatePtcRegistry } from './preset-ptc.ts'

/** Structural view of `AgentPresetRegistry`. */
export interface PresetDefinition {
  readonly id: string
  readonly plugins: readonly unknown[]
  readonly [key: string]: unknown
}

export interface PresetGeneration {
  users: number
  retired: boolean
}

export interface PresetRecord {
  config: PresetDefinition
  ready: Promise<void>
  generation?: PresetGeneration
  broken?: string
}

export interface PresetRegistry {
  readonly definitions: Map<string, PresetRecord>
  register(definition: PresetDefinition): Promise<unknown>
  activate(record: PresetRecord): Promise<void>
  collect(generation: PresetGeneration): Promise<void>
}

/** Switch off workflow rows while this plugin is active. */
export function withoutWorkflow(rows: readonly unknown[]): unknown[] | undefined {
  return updateWorkflowGuard(rows, 'python-repl', true)
}

/** Remove only this plugin's reason for disabling each workflow row. */
export function withWorkflowRestored(rows: readonly unknown[]): unknown[] | undefined {
  return updateWorkflowGuard(rows, 'python-repl', false)
}

function updatePreset(id: string, rows: readonly unknown[], enabled: boolean): unknown[] | undefined {
  const workflows = enabled ? withoutWorkflow(rows) : withWorkflowRestored(rows)
  if (id !== PTC_ID) return workflows
  return updatePtcRegistry(workflows ?? rows, enabled) ?? workflows
}

/**
 * Rewrite one registered record and remount it the way the registry would.
 *
 * Chained on `record.ready`, because other plugins may remount the same record
 * and `unregister` waits for `ready` before retiring. The rewrite reads the
 * config at its turn in that chain, not when it is queued. On success the new
 * generation takes over and the old one is retired. Agents still holding the
 * old one keep it until `collect` sees its user count drop to zero. On failure
 * the record shows the diagnostic, as a failed first registration would.
 */
export function remount(
  registry: PresetRegistry,
  record: PresetRecord,
  rewrite: (rows: readonly unknown[]) => unknown[] | undefined,
  onError: (error: unknown) => void,
): Promise<boolean> {
  const run = async (): Promise<boolean> => {
    if (registry.definitions.get(record.config.id) !== record) return false
    const plugins = rewrite(record.config.plugins)
    if (plugins === undefined) return false
    const previous = record.generation
    record.config = { ...record.config, plugins }
    await registry.activate(record)
    if (record.generation === previous) delete record.generation
    else delete record.broken
    if (previous !== undefined) {
      previous.retired = true
      await registry.collect(previous)
    }
    return true
  }
  const turn = record.ready.then(run, run).catch((error: unknown) => {
    onError(error)
    return false
  })
  // The host's diagnostic, retain and unregister all await `ready`; it must never reject.
  record.ready = turn.then(() => undefined)
  return turn
}

/** Own method on the instance, or the prototype's. Read by descriptor: the cordis service proxy re-wraps every method read. */
export function ownOrInherited(target: object, key: string): PropertyDescriptor | undefined {
  for (let at: object | null = target; at !== null; at = Object.getPrototypeOf(at)) {
    const found = Object.getOwnPropertyDescriptor(at, key)
    if (found !== undefined) return found
  }
  return undefined
}

/**
 * Install the rewrite on the preset registry: records already registered are
 * remounted now, and later registrations are rewritten before they mount.
 *
 * @returns A disposer that stops rewriting and remounts every record still
 *   carrying our edits without them.
 */
export function installPresetWorkflowOff(
  registry: PresetRegistry,
  logger: { info(message: string): void; warn(message: string): void },
): () => Promise<void> {
  let active = true
  const warn = (error: unknown) => logger.warn(`python-repl: preset remount failed: ${error instanceof Error ? error.message : String(error)}`)

  const previous = Object.getOwnPropertyDescriptor(registry, 'register')
  const original = ownOrInherited(registry, 'register')?.value as PresetRegistry['register']
  function register(this: unknown, definition: PresetDefinition): Promise<unknown> {
    const plugins = active ? updatePreset(definition.id, definition.plugins, true) : undefined
    if (plugins !== undefined) logger.info(`python-repl: adapted preset ${definition.id}`)
    return original.call(this, plugins === undefined ? definition : { ...definition, plugins })
  }
  Object.defineProperty(registry, 'register', { value: register, writable: true, configurable: true, enumerable: false })

  for (const record of registry.definitions.values()) {
    void remount(registry, record, rows => updatePreset(record.config.id, rows, true), warn).then((done) => {
      if (!done) return
      if (record.broken === undefined) logger.info(`python-repl: remounted preset ${record.config.id}`)
      else logger.warn(`python-repl: preset ${record.config.id} still fails: ${record.broken}`)
    })
  }

  return async () => {
    active = false
    // Another plugin may have wrapped ours since; then ours stays in its chain as a pass-through.
    if (Object.getOwnPropertyDescriptor(registry, 'register')?.value === register) {
      if (previous === undefined) delete (registry as { register?: unknown }).register
      else Object.defineProperty(registry, 'register', previous)
    }
    await Promise.all([...registry.definitions.values()].map((record) => remount(registry, record, rows => updatePreset(record.config.id, rows, false), warn)))
  }
}

/** Plugin half: follow the registry's lifetime through `inject`. */
export function applyPresetWorkflowOff(ctx: Context): void {
  ctx.inject(['agentPresets'], (scoped: Context) => {
    const registry = scoped.get('agentPresets') as unknown as PresetRegistry | undefined
    if (registry === undefined || !(registry.definitions instanceof Map) || typeof registry.activate !== 'function' || typeof registry.collect !== 'function') {
      scoped.logger('python-repl').warn('python-repl: agentPresets lacks definitions/activate/collect; presets with workflow-ptc keep failing')
      return
    }
    const logger = scoped.logger('python-repl')
    scoped.effect(() => installPresetWorkflowOff(registry, logger), 'python-repl preset workflows off')
  })
}
