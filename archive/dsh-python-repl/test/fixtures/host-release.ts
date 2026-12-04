import { registerHooks } from 'node:module'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

/** Use an installed release in this test process while leaving the development dependency tree intact. */
export function selectTestHost(): string | undefined {
  const host = process.env.DSH_PYTHON_REPL_TEST_HOST
  if (host) {
    const parentURL = pathToFileURL(resolve(host, 'package.json')).href
    registerHooks({ resolve(id, context, next) {
      return next(id, id.startsWith('@deepseek-ai/') ? { ...context, parentURL } : context)
    } })
  }
  return host
}
