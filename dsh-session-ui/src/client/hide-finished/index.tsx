/** 会话面板、旧版页头和标题切换框共用宿主的组件与操作，只过滤它们读取的条目。 */
import type { Context as ClientContext } from '@deepseek-ai/cordis'
import {
  ancestorsOf, hasRunningChild, hasTeamBoard, liveOnlyJobs, liveOnlySubagents, shouldShowCatalog,
  type AgentTeamLike, type JobsStateLike, type SessionStatusLike, type SessionsStateLike,
} from './filter.ts'
import {
  JOB_LIST_ID, JOBS_SECTION_ID, LINEAGE_SLOT, PANEL_SECTION, PANEL_SECTION_ACTIONS, SLOT,
  SUBAGENT_CATALOG_ID, SUBAGENTS_SECTION_ID,
} from './ids.ts'
import { forwardCatalogFooter, wrapHostEntry, type HostComponent, type Props } from './slots.ts'

type UseStore<S> = <R>(selector: (state: S) => R) => R
type UseProjection = <R>(key: string, selector: (value: AgentTeamLike | undefined) => R) => R

const jobsHooks = new WeakMap<UseStore<JobsStateLike>, UseStore<JobsStateLike>>()

function LiveJobs(Host: HostComponent, props: Props): JSX.Element {
  const useJobs = props.useJobs as UseStore<JobsStateLike>
  let filtered = jobsHooks.get(useJobs)
  if (filtered === undefined) {
    filtered = (selector) => useJobs(state => selector(liveOnlyJobs(state)))
    jobsHooks.set(useJobs, filtered)
  }
  // 空列表也让宿主挂载，首条任务由它的 watchRows 订阅送达。
  return <Host {...props} useJobs={filtered} />
}

function LiveSubagents(Host: HostComponent, props: Props, view: 'panel' | 'header' | 'lineage'): JSX.Element | null {
  const useSessions = props.useSessions as UseStore<SessionsStateLike>
  const useSessionStatus = props.useSessionStatus as UseStore<SessionStatusLike>
  const sessions = useSessions(state => state)
  const statuses = useSessionStatus(state => state)
  if (view === 'header') {
    const useProjection = props.useProjection as UseProjection | undefined
    const useFooterAvailable = props.useFooterAvailable as UseStore<boolean> | undefined
    const team = useProjection?.('agentTeam', hasTeamBoard) ?? false
    const footer = useFooterAvailable?.(value => value) ?? false
    const snapshot = sessions.projectionsBySession[String(props.sessionId)]
    const running = hasRunningChild(snapshot?.values.subagentCatalog, id => statuses.get(id)?.running, id => sessions.byId[id]?.running)
    if (!shouldShowCatalog(snapshot?.state, running, footer && team)) return null
  }
  const keep = new Set<string>()
  if (view === 'lineage') {
    for (const id of [props.lineageSessionId, props.sessionId]) {
      if (typeof id !== 'string') continue
      keep.add(id)
      for (const ancestor of ancestorsOf(sessions, id)) keep.add(ancestor)
    }
  }
  const live = liveOnlySubagents(sessions, statuses, keep)
  const useLiveSessions: UseStore<SessionsStateLike> = selector => selector(live)
  return <Host {...props} useSessions={useLiveSessions} />
}

export const inject = ['slots']

export function apply(ctx: ClientContext): void {
  wrapHostEntry(ctx, SLOT, JOB_LIST_ID, LiveJobs)
  wrapHostEntry(ctx, SLOT, SUBAGENT_CATALOG_ID, (host, props) => LiveSubagents(host, props, 'header'))
  forwardCatalogFooter(ctx)
  wrapHostEntry(ctx, LINEAGE_SLOT, undefined, (host, props) => LiveSubagents(host, props, 'lineage'))

  wrapHostEntry(ctx, PANEL_SECTION, JOBS_SECTION_ID, LiveJobs)
  const panelSubagents = (host: HostComponent, props: Props) => LiveSubagents(host, props, 'panel')
  wrapHostEntry(ctx, PANEL_SECTION, SUBAGENTS_SECTION_ID, panelSubagents)
  wrapHostEntry(ctx, PANEL_SECTION_ACTIONS, SUBAGENTS_SECTION_ID, panelSubagents)
}
