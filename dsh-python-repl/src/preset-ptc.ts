/** Select the program tool in the PTC preset's own scope. */
export const PTC_ID = 'ptc'
export const BUILTIN_PTC_REGISTRY = '@deepseek-ai/dsh-tool-registry-ptc'
export const PYTHON_PTC_REGISTRY = 'dsh-python-repl/registry'

const replaced = Symbol('python-repl.preset-registry')
export type PresetRow = Record<string, unknown> & { [replaced]?: true }

export function isRow(value: unknown): value is PresetRow {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The rc executor supports Python. The later built-in registry requires TypeScript. */
export function pythonPresentation(row: PresetRow): PresetRow {
  return row.name === BUILTIN_PTC_REGISTRY ? { ...row, name: PYTHON_PTC_REGISTRY } : row
}

/** Keep Loader metadata and only revert names that this plugin selected. */
export function updatePtcRegistry(rows: readonly unknown[], enabled: boolean): unknown[] | undefined {
  let changed = false
  const next = rows.map(row => {
    if (!isRow(row)) return row
    if (enabled && row.name === BUILTIN_PTC_REGISTRY) {
      changed = true
      return { ...pythonPresentation(row), [replaced]: true }
    }
    if (!enabled && row[replaced]) {
      changed = true
      const copy = { ...row }
      delete copy[replaced]
      if (copy.name === PYTHON_PTC_REGISTRY) copy.name = BUILTIN_PTC_REGISTRY
      return copy
    }
    return row
  })
  return changed ? next : undefined
}
