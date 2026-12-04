import { strict as assert } from 'node:assert'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { test } from 'node:test'
import { setImmediate as flush } from 'node:timers/promises'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { runInNewContext } from 'node:vm'
import { Context } from '@deepseek-ai/cordis'
import type { SlotRegistry } from '@deepseek-ai/dsh-client-ui-renderer/client'
import type { StoredEntry } from '@deepseek-ai/dsh-client-ui-slots'
import type { ReactElement } from 'react'
import ts from 'typescript'
import {
  CATALOG_FOOTER, FILTERED_CATALOG_FOOTER, JOB_LIST_ID, JOBS_SECTION_ID, LINEAGE_SLOT,
  PANEL_SECTION, PANEL_SECTION_ACTIONS, SLOT, SUBAGENT_CATALOG_ID, SUBAGENTS_SECTION_ID,
} from '../../src/client/hide-finished/ids.ts'

test('官方入口随宿主加载和卸载，列表与进度只读运行项，原有操作可继续使用', async (t) => {
  const dir = await mkdtemp(join(dirname(fileURLToPath(import.meta.url)), '.catalog-test-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  const sourceUrl = new URL('../../src/client/hide-finished/index.tsx', import.meta.url)
  const compiled = ts.transpileModule(await readFile(sourceUrl, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX },
  }).outputText.replaceAll(/'\.\/(\w+\.ts)'/g, (_match, file: string) => JSON.stringify(new URL(file, sourceUrl).href))
  const target = join(dir, 'client.mjs')
  await writeFile(target, compiled)
  const { apply } = await import(pathToFileURL(target).href) as { apply: (ctx: Context) => void }

  const require = createRequire(import.meta.url)
  type RequireModule = (specifier: string) => unknown
  let slotModule: unknown
  let slotsClient: string | undefined
  try {
    slotsClient = require.resolve('@deepseek-ai/dsh-client-ui-slots/client')
  } catch (error) {
    if (!['MODULE_NOT_FOUND', 'ERR_PACKAGE_PATH_NOT_EXPORTED'].includes(String((error as { code?: unknown }).code))) throw error
  }
  if (slotsClient !== undefined) {
    runInNewContext(await readFile(slotsClient, 'utf8'), {
      queueMicrotask,
      window: { __ModuleLoader__: { load: (mod: { factory: (get: RequireModule) => unknown }) => {
        slotModule = mod.factory(require)
      } } },
    })
  }
  const browserRequire: RequireModule = specifier => specifier === '@deepseek-ai/dsh-client-ui-slots/client' ? slotModule : require(specifier)
  let Registry!: typeof SlotRegistry
  runInNewContext(await readFile(require.resolve('@deepseek-ai/dsh-client-ui-renderer/client'), 'utf8'), {
    queueMicrotask,
    window: { __ModuleLoader__: { load: (mod: { factory: (get: RequireModule) => { SlotRegistry: typeof SlotRegistry } }) => {
      Registry = mod.factory(browserRequire).SlotRegistry
    } } },
  })
  const ctx = new Context()
  const registry = ctx.plugin(Registry)
  t.after(() => registry.dispose())
  await flush()
  const register = (options: object, component: unknown) => ctx.slots.register(options as never, component as never)
  const winner = (name: string, cell?: string) => ctx.slots.entriesOfSlot(name as typeof SLOT)
    .find(({ options }) => (options.id ?? options.key) === cell)
  const list = { kind: 'list', scope: 'session' }
  register({ name: 'root', children: {
    [SLOT]: list, [LINEAGE_SLOT]: { ...list, kind: 'single' }, [PANEL_SECTION]: list,
    [PANEL_SECTION_ACTIONS]: { ...list, kind: 'keyed' }, 'sample.utilities': list,
  } }, () => null)
  const feature = ctx.plugin({ apply, inject: ['slots'] })
  await feature
  assert.equal(winner(SLOT, JOB_LIST_ID), undefined)
  assert.equal(winner(PANEL_SECTION, JOBS_SECTION_ID), undefined)
  const Host = () => null
  const label = () => 'Sample jobs'
  const store = { init: () => ({ unfolded: false }) }
  const injected = () => ({ watchRows() {}, observe() {}, killJob() {}, openChild() {}, prepareCatalog() {} })
  const action = injected()
  const mountJobs = () => register({ name: PANEL_SECTION, id: JOBS_SECTION_ID, order: 300, label, store, locale: 'job', inject: injected }, Host)
  const unmountJobs = mountJobs()
  register({ name: PANEL_SECTION, id: SUBAGENTS_SECTION_ID, locale: 'subagent', store, inject: injected }, Host)
  register({ name: PANEL_SECTION_ACTIONS, key: SUBAGENTS_SECTION_ID, locale: 'subagent' }, Host)
  register({ name: LINEAGE_SLOT, locale: 'subagent', inject: injected }, Host)
  register({ name: SLOT, id: SUBAGENT_CATALOG_ID, inject: injected, children: { [CATALOG_FOOTER]: list } }, Host)
  register({ name: CATALOG_FOOTER, id: 'agent-team', locale: 'agent-team' }, Host)
  register({ name: 'sample.utilities', id: 'session-panel' }, Host)
  await flush()
  const jobsEntry = winner(PANEL_SECTION, JOBS_SECTION_ID)!
  assert.equal(jobsEntry.options.label, label)
  assert.equal(jobsEntry.options.order, 300)
  assert.equal(jobsEntry.store, store)
  assert.equal(jobsEntry.inject, injected)
  assert.equal(jobsEntry.locale, 'job')
  const observed = { task: 'Sample output' }
  const jobs = { rows: { root: [{ status: 'completed' }, { status: 'running' }, { status: 'stopping' }] }, observed }
  const sessionState = {
    byId: { finished: { running: true }, active: { running: false } },
    projectionsBySession: { root: { state: 'ready', values: { subagentCatalog: [{ id: 'finished' }, { id: 'active' }] } } },
  }
  const statuses = new Map([['active', { running: true }], ['finished', { running: false }]])
  const selectFrom = <S>(state: S) => <R>(select: (value: S) => R) => select(state)
  const props = { ...action, sessionId: 'root', useJobs: selectFrom(jobs), useSessions: selectFrom(sessionState), useSessionStatus: selectFrom(statuses) }
  const wrapped = <P extends Record<string, unknown>>(entry: StoredEntry, input: P) => {
    assert.notEqual(entry.component, Host)
    return (entry.component as (value: P) => ReactElement<P> | null)(input)
  }
  const jobList = wrapped(jobsEntry, props)!
  assert.equal(jobList.type, Host)
  assert.deepEqual(jobList.props.useJobs(s => s.rows.root.map(j => j.status)), ['running', 'stopping'])
  assert.equal(jobList.props.useJobs(s => s.observed), observed)
  assert.equal(jobList.props.watchRows, action.watchRows)
  assert.equal(jobList.props.observe, action.observe)
  assert.equal(jobList.props.killJob, action.killJob)
  const ids = (s: typeof sessionState) => s.projectionsBySession.root.values.subagentCatalog.map(c => c.id)
  for (const slot of [PANEL_SECTION, PANEL_SECTION_ACTIONS]) {
    const rendered = wrapped(winner(slot, SUBAGENTS_SECTION_ID)!, props)!
    assert.equal(rendered.type, Host)
    assert.deepEqual(rendered.props.useSessions(ids), ['active'])
    assert.equal(rendered.props.openChild, action.openChild)
    assert.equal(rendered.props.prepareCatalog, action.prepareCatalog)
  }
  const lineage = wrapped(winner(LINEAGE_SLOT)!, { ...props, lineageSessionId: 'finished' })!
  assert.deepEqual(lineage.props.useSessions(ids), ['finished', 'active'])
  assert.equal(winner('sample.utilities', 'session-panel')?.component, Host)

  const catalog = winner(SLOT, SUBAGENT_CATALOG_ID)!
  const footerSlots: string[] = []
  const footerProps = { renderSlot: (slot: string) => { footerSlots.push(slot) } }
  const legacy = wrapped(catalog, { ...props, ...footerProps })!
  ;(legacy.props as unknown as typeof footerProps).renderSlot(CATALOG_FOOTER)
  assert.deepEqual(footerSlots, [FILTERED_CATALOG_FOOTER])
  assert.equal(winner(FILTERED_CATALOG_FOOTER, 'agent-team')?.component, Host)
  const error = { message: 'Sample catalog unavailable' }
  const failed = { ...sessionState, projectionsBySession: { root: { state: 'error', error, values: {} } } }
  const retry = wrapped(catalog, { ...props, ...footerProps, useSessions: selectFrom(failed) })!
  assert.equal(retry.type, Host)
  assert.equal(retry.props.useSessions(s => s.projectionsBySession.root.error), error)
  const idle = { ...props, useSessionStatus: selectFrom(new Map([['active', { running: false }], ['finished', { running: false }]])) }
  assert.equal(wrapped(catalog, idle), null)
  assert.ok(wrapped(catalog, { ...idle, ...footerProps, useFooterAvailable: selectFrom(true),
    useProjection: (_key: string, select: (s: object) => unknown) => select({ enabled: true, tasks: [{ status: 'pending' }] }),
  }))
  await unmountJobs()
  await flush()
  assert.equal(winner(PANEL_SECTION, JOBS_SECTION_ID), undefined)
  mountJobs()
  await flush()
  assert.notEqual(winner(PANEL_SECTION, JOBS_SECTION_ID)?.component, Host)
  await feature.dispose()
  await flush()
  assert.equal(winner(PANEL_SECTION, JOBS_SECTION_ID)?.component, Host)
  assert.equal(winner(CATALOG_FOOTER, 'agent-team')?.component, Host)
  assert.equal(winner(FILTERED_CATALOG_FOOTER, 'agent-team'), undefined)
})
