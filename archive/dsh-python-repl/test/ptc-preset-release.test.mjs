import { strict as assert } from 'node:assert'
import { copyFileSync, cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { it } from 'node:test'
import { pathToFileURL } from 'node:url'

// Point at one complete DSH distribution. Each invocation uses a new Loader tree and no profile.
const modules = process.env.DSH_TEST_HOST_MODULES
it('mounts the shipped PTC and creator tool rows in their own preset generations', { skip: !modules }, async t => {
  const root = mkdtempSync(join(tmpdir(), 'python-preset-'))
  writeFileSync(join(root, 'package.json'), JSON.stringify({ name: 'preset-fixture', private: true }))
  const oldHome = process.env.DSH_HOME
  let app
  t.after(async () => {
    try { await app?.fiber.dispose() } finally {
      if (oldHome === undefined) delete process.env.DSH_HOME
      else process.env.DSH_HOME = oldHome
      rmSync(root, { recursive: true, force: true })
    }
  })
  process.env.DSH_HOME = join(root, 'home')
  const deps = join(root, 'node_modules')
  mkdirSync(deps)
  symlinkSync(join(modules, '@deepseek-ai'), join(deps, '@deepseek-ai'), 'dir')
  const require = createRequire(join(root, 'fixture.mjs'))
  const host = name => import(pathToFileURL(require.resolve(`@deepseek-ai/${name}`)).href)
  const { Context } = await host('cordis')
  app = new Context()
  app.baseUrl = pathToFileURL(root + '/').href
  const load = async (name, config = {}) => {
    const module = await host(name)
    await app.plugin(module.default ?? module, config).await()
  }
  await load('cordis-plugin-loader', { baseUrl: app.baseUrl })
  for (const name of ['dsh-session-projection', 'dsh-agent', 'dsh-system-prompt', 'dsh-tools', 'dsh-fs',
    'dsh-working-directory', 'dsh-subprocess-local', 'dsh-sandbox-local', 'dsh-sandbox-policy']) await load(name)
  await load('dsh-agent-preset-registry', { default: 'ptc' })
  const registry = app.get('agentPresets')
  const tools = app.get('tools')
  const composable = typeof tools.setRoot === 'function'
  const manifest = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
  const { evaluatePluginCompatibility } = await host('dsh-app-boot')
  assert.equal(evaluatePluginCompatibility(manifest, {}), undefined, 'the host must admit the bundle')
  const pkg = join(deps, manifest.name)
  mkdirSync(pkg)
  copyFileSync(new URL('../package.json', import.meta.url), join(pkg, 'package.json'))
  for (const dir of ['python', 'vendor']) symlinkSync(new URL(`../${dir}/`, import.meta.url), join(pkg, dir), 'dir')
  cpSync(process.env.DSH_TEST_PLUGIN_LIB ?? new URL('../lib/', import.meta.url), join(pkg, 'lib'), { recursive: true })
  await load(composable ? 'dsh-tool-registry-native' : 'dsh-tool-executor-native')
  const include = await host('cordis-plugin-include')
  const parseEntryYaml = include.parseEntryYaml ?? (text =>
    createRequire(require.resolve('@deepseek-ai/cordis-plugin-include'))('js-yaml').load(text, { schema: include.entryListSchema }))
  const patch = parseEntryYaml(readFileSync(new URL('../cordis.patch.yml', import.meta.url), 'utf8'))
  const basePath = require.resolve('@deepseek-ai/dsh-base/cordis.patch.yml')
  const base = parseEntryYaml(readFileSync(basePath, 'utf8')).flatMap(layer => layer.insert ?? [])
  const replaced = new Set(patch.filter(layer => layer.id).map(layer => layer.id))
  const hostRows = base.filter(row => replaced.has(row.id))
  const nodeRuntime = hostRows.find(row => row.id === 'ptc-runtime')
  const merged = include.applyEntryPatches(hostRows, patch, msg => assert.fail(msg))
  const pythonRows = Array.isArray(merged) ? merged : merged.data
  const { EntryTree } = await host('cordis-plugin-loader')
  class FixtureTree extends EntryTree { commit() {} }
  const runtimes = new FixtureTree(app)
  async function setRuntime(mode) {
    const language = mode === 'host' ? 'typescript' : 'python'
    const previous = app.get('ptcRuntime')?.language
    if (previous && previous !== language) {
      // These are singleton providers. Disable and await the old provider before enabling its replacement.
      await runtimes.root.update(pythonRows.map(row => ({ ...row, disabled: true })))
      await runtimes.await()
    }
    const rows = mode === 'host' ? [nodeRuntime] : pythonRows.map(row => row.id === 'python-repl'
      ? { ...row, config: { ...row.config, projectSkillRoots: [], ptcCreativeMode: mode === 'creator' } }
      : row)
    await runtimes.root.update(rows)
    await runtimes.await()
    for (const entry of runtimes.entries()) {
      if (entry.disabled) continue
      if (!entry.fiber) await runtimes.import(entry.options.name)
      assert.ok(entry.fiber, `Loader did not mount ${entry.options.name}`)
      await entry.fiber.await()
    }
    assert.equal(app.get('ptcRuntime')?.language, language)
  }
  await setRuntime('host')
  const web = dirname(require.resolve('@deepseek-ai/dsh-web-app/package.json'))
  const relevant = ['present', 'tool-executor-ptc', 'tool-registry-ptc', 'tool-office', 'tool-document']
  for (const id of ['cordis', 'ptc', 'standard']) {
    const file = readFileSync(join(web, 'presets', `${id}.patch.yml`), 'utf8')
    const declaration = parseEntryYaml(file)[0].insert[0].config
    const plugins = declaration.plugins.filter(row => relevant.includes(row.id))
    await load('dsh-agent-preset', { ...declaration, plugins })
  }
  const { createScope, scopeTarget } = await host('dsh-scope')
  const { ToolStep } = await host('dsh-tools/pipeline')
  let serial = 0
  async function agent(preset, parent) {
    const id = `example-${++serial}`
    const key = { id, session: { id, requestHeader() {} } }
    const scope = createScope(app, key)
    key.ctx = scope.ctx
    if (parent) assert.equal(registry.composeFrom(scope.ctx, parent.ctx), preset)
    else await registry.mount(scope.ctx, preset)
    return key
  }
  async function prompt(agent) {
    const toolSet = composable ? undefined : await tools.resolve({ agent, signal: new AbortController().signal })
    try {
      const toolStep = composable ? ToolStep.capture(tools, agent) : undefined
      return await app.get('systemPrompt').assemble({ scope: agent, toolStep, toolSet })
    } finally { toolSet?.dispose() }
  }
  async function expectProgram(agent, expected) {
    const result = await prompt(agent)
    assert.deepEqual(result.tools.map(tool => tool.name), ['run_code'])
    assert.match(result.tools[0].description, expected)
    return result.sections.find(section => section.name === 'tools:sdk').text
  }
  async function expectNative(agent) {
    assert.deepEqual((await prompt(agent)).tools.map(tool => tool.name), ['present'])
  }
  await expectProgram(await agent('ptc'), /typescript/i)
  await setRuntime('ptc')
  await expectProgram(await agent(), /python/i)
  await expectNative(await agent('cordis'))
  await setRuntime('creator')
  const parent = await agent('cordis')
  const docName = composable ? 'document_render' : 'office_render'
  const documentBinding = new RegExp(`\\b${docName}\\b`)
  assert.doesNotMatch(await expectProgram(parent, /python/i), documentBinding)
  app.emit(scopeTarget(tools, parent), 'tools/result', { name: 'skill', arguments: { name: 'office' }, agent: parent }, { isError: false })
  assert.match(await expectProgram(parent, /python/i), documentBinding)
  assert.doesNotMatch(await expectProgram(await agent('ptc'), /python/i), documentBinding)
  await expectNative(await agent('standard'))
  await setRuntime('ptc')
  await expectNative(await agent('cordis'))
  await expectProgram(await agent('cordis', parent), /python/i)
  await expectProgram(await agent('ptc'), /python/i)
  await setRuntime('host')
  await expectProgram(await agent('ptc'), /typescript/i)
})
