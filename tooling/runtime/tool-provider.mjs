/** Decorate registrations made by one Loader package, on the provider's own context. */
export function decorateProviderTools(ctx, moduleName, decorate, applyProvider) {
  const restore = new Set()
  const seen = new WeakSet()
  let active = true
  const isProvider = fiber => fiber.entry
    ? fiber.entry.options.name === moduleName && fiber.parent.fiber.entry !== fiber.entry
    : applyProvider !== undefined && fiber.runtime?.callback === applyProvider

  const unlisten = ctx.on('internal/get', (owner, name, _error, next) => {
    const service = next()
    if (name !== 'tools' || !isProvider(owner.fiber)) return service
    return new Proxy(service, {
      get(target, key) {
        if (key !== 'register') return Reflect.get(target, key, target)
        return (original, ...options) => {
          const replacement = decorate(owner, original)
          if (replacement === undefined) return target.register(original, ...options)
          seen.add(owner.fiber)
          return owner.effect(() => {
            let unregister = target.register(replacement, ...options)
            const revert = () => {
              unregister()
              unregister = target.register(original, ...options)
            }
            restore.add(revert)
            return () => {
              restore.delete(revert)
              unregister()
            }
          }, `decorate ${original.name}`)
        }
      },
    })
  })
  ctx.effect(() => () => {
    active = false
    unlisten()
    for (const revert of restore) revert()
    restore.clear()
  }, `restore ${moduleName} tools`)

  // An active provider owns its disposers. A late-loading extension cannot replace that
  // registration in place without restarting the provider or bypassing scope restrictions.
  for (const runtime of ctx.registry.values()) {
    for (const fiber of runtime.fibers) {
      if (!isProvider(fiber)) continue
      void fiber.await().then(() => {
        if (active && fiber.uid !== null && fiber.committed && !seen.has(fiber)) {
          ctx.logger.warn(`${moduleName} 已经加载。当前工具继续使用宿主版本，此增强将在提供方下次正常加载时生效。`)
        }
      }, () => {})
    }
  }
}
