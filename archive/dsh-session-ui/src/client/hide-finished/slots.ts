import type { ComponentType, ReactNode } from 'react'
import type { Context } from '@deepseek-ai/cordis'
import type { SlotMap, StoredEntry } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-renderer/client'
import { CATALOG_FOOTER, FILTERED_CATALOG_FOOTER } from './ids.ts'

export type Props = Record<string, unknown>
export type HostComponent = ComponentType<Props>
type RenderSlot = (name: string, owner: object, options?: object) => ReactNode
type HostSlot = keyof SlotMap & string

/** 登记项晚于插件出现、被宿主卸载或重挂时，过滤组件随同一条登记增删。 */
function followEntries(
  ctx: Context, slot: HostSlot, entries: () => readonly StoredEntry[], mount: (entry: StoredEntry) => () => void,
): () => void {
  const mounted = new Map<StoredEntry, () => void>()
  const sync = () => {
    const current = entries()
    for (const [entry, dispose] of mounted) {
      if (current.includes(entry)) continue
      mounted.delete(entry)
      dispose()
    }
    for (const entry of current) {
      if (!mounted.has(entry)) mounted.set(entry, mount(entry))
    }
  }
  sync()
  const unsubscribe = ctx.slots.subscribe(slot, sync)
  return () => {
    unsubscribe()
    for (const dispose of mounted.values()) dispose()
    mounted.clear()
  }
}

/** 官方分区的 label、顺序、语言、按会话保存的折叠状态和操作，都由宿主渲染器照常装配。 */
export function wrapHostEntry(
  ctx: Context, slot: string, cell: string | undefined,
  render: (Host: HostComponent, props: Props) => ReactNode,
): void {
  const name = slot as HostSlot
  ctx.slots.inject(name, () => followEntries(ctx, name, () => ctx.slots.entries(name).filter(({ options }) =>
    (options.priority ?? 0) === 0 && (options.id ?? options.key) === cell), (entry) => {
    const Host = entry.component as HostComponent
    const footer = entry.children?.[CATALOG_FOOTER]
    const Filtered = (props: Props) => {
      if (footer === undefined) return render(Host, props)
      const renderSlot = props.renderSlot as RenderSlot
      return render(Host, { ...props, renderSlot: (_name: string, owner: object, options?: object) =>
        renderSlot(FILTERED_CATALOG_FOOTER, owner, options) })
    }
    return ctx.slots.register({
      name, ...entry.options, priority: -10, store: entry.store, locale: entry.locale, inject: entry.inject,
      ...(footer === undefined ? {} : { children: { [FILTERED_CATALOG_FOOTER]: footer } }),
    } as never, Filtered as never)
  }))
}

/** rc.5 目录打开时会渲染任务板。只有登记的拥有者能渲染自己的子插槽，两个拥有者不能声明同一名字。 */
export function forwardCatalogFooter(ctx: Context): void {
  const source = CATALOG_FOOTER as HostSlot
  const target = FILTERED_CATALOG_FOOTER as HostSlot
  ctx.slots.inject(target, () => followEntries(ctx, source, () => ctx.slots.entriesOfSlot(source), (entry) =>
    ctx.slots.register({
      name: target, ...entry.options, locale: entry.locale, store: entry.store, inject: entry.inject,
    } as never, entry.component as never)))
}
