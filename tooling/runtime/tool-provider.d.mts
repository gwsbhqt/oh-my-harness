export declare function decorateProviderTools<C, T>(
  ctx: C,
  moduleName: string,
  decorate: (owner: C, original: T) => T | undefined,
  applyProvider?: Function,
): void
