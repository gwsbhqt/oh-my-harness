import { strict as assert } from 'node:assert'
import { execFileSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { it } from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { kernelEnvironment, probeInterpreter } from '../src/index.ts'
import { ReplSession } from '../src/session.ts'
import { discoverSkills } from '../src/skill-discovery.ts'

const root = fileURLToPath(new URL('../', import.meta.url))

function makeWheel(python: string, directory: string, name: string, version: string, value: string): string {
  return execFileSync(python, ['-c',
    'import sys, pathlib; sys.path.insert(0, sys.argv[1]); from test_packages import make_wheel; '
    + 'print(make_wheel(pathlib.Path(sys.argv[2]), *sys.argv[3:]))',
    join(root, 'test', 'python'), directory, name, version, value,
  ], { encoding: 'utf8', env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } }).trim()
}

it('installs a local dependency and finishes the skill analysis in the original kernel', async (t) => {
  const scratch = mkdtempSync(join(tmpdir(), 'dsh-skill-install-'))
  t.after(() => rmSync(scratch, { recursive: true, force: true }))
  const trusted = join(scratch, 'trusted')
  const skill = join(trusted, 'report-reader')
  const source = join(skill, 'src', 'report_reader')
  mkdirSync(source, { recursive: true })
  writeFileSync(join(skill, 'SKILL.md'), '---\nname: report-reader\ndescription: Process sample values\n---\n')
  writeFileSync(join(source, '__init__.py'), 'from sample_library_q import VALUE\ndef measure(values): return sum(values) * int(VALUE)\n')
  const document = join(trusted, 'report_reader')
  mkdirSync(document)
  writeFileSync(join(document, 'SKILL.md'), '---\nname: report_reader\ndescription: Instructions only\n---\n')
  const python = process.env['DSH_PY'] ?? 'python3'
  const wheel = makeWheel(python, scratch, 'sample_library_q', '1.0', '3')
  const environment = await kernelEnvironment({ python, ...await probeInterpreter(python) }, join(scratch, 'venv'), [])
  const session = new ReplSession({
    python: environment.python, vendorRoot: join(root, 'vendor', 'prime'), pythonRoot: join(root, 'python'),
    cwd: scratch, skills: discoverSkills([trusted]).skills,
  })
  try {
    const first = await session.runCell([
      'import os', 'records = [2, 5, 7]', 'original_pid = os.getpid()',
      'status = (await skills.describe("report-reader"))["items"][0]',
      'assert status["retryable"] and "sample_library_q" in status["reason"]',
    ].join('\n'), new Map())
    assert.equal(first.error, undefined, JSON.stringify(first.error))
    const installed = await session.runCell([
      `receipt = await repl.install(${JSON.stringify(wheel)})`,
      'assert receipt["importable_now"] == ["sample_library_q"]',
      'retry = await skills.retry("report_reader")',
      'assert retry == {"status": "loaded", "import_name": "report_reader"}',
      'assert os.getpid() == original_pid',
      'print(skills.report_reader.measure(records))',
    ].join('\n'), new Map())
    assert.equal(installed.error, undefined, JSON.stringify(installed.error))
    assert.equal(installed.logs.join('').trim(), '42')
    const later = await session.runCell([
      'status = (await skills.describe("report-reader"))["items"][0]',
      'assert status["status"] == "available" and status["reason"] is None',
      'assert (await skills.retry("report-reader"))["status"] == "already_loaded"',
      'overlap = (await skills.describe("report_reader"))["items"][0]',
      'assert overlap["status"] == "unavailable" and "instructions" not in overlap',
      'assert any(r["name"] == "report_reader" and r["status"] == "docs-only" for r in (await skills.list())["items"])',
      'records.append(1)', 'print(skills.report_reader.measure(records))',
    ].join('\n'), new Map())
    assert.equal(later.error, undefined, JSON.stringify(later.error))
    assert.equal(later.logs.join('').trim(), '45')
  } finally {
    await session.dispose()
  }
})

it('prepares the declared wheel before the first user operation and checks an already bound skill without replay', async (t) => {
  const scratch = mkdtempSync(join(tmpdir(), 'dsh-declared-wheel-'))
  t.after(() => rmSync(scratch, { recursive: true, force: true }))
  const trusted = join(scratch, 'skills')
  const skill = join(trusted, 'sample-invoice')
  const module = join(skill, 'src', 'sample_invoice')
  const manifest = join(skill, 'pyproject.toml')
  const journal = join(scratch, 'actions')
  const declare = (spec: string) => writeFileSync(manifest, `[project]\nname = "sample-invoice"\nversion = "1"\ndependencies = [${JSON.stringify(spec)}]\n`)
  mkdirSync(module, { recursive: true })
  writeFileSync(join(skill, 'SKILL.md'), '---\nname: sample-invoice\ndescription: Total an invoice\n---\n')
  declare('invoice-factor==1')
  writeFileSync(join(module, '__init__.py'), [
    'from pathlib import Path', `journal = Path(${JSON.stringify(journal)})`,
    'with journal.open("a") as f: f.write("imported\\n")',
    'def charge(entries):', '    with journal.open("a") as f: f.write("charged\\n")',
    '    from invoice_factor import VALUE', '    return sum(entries) * int(VALUE)',
  ].join('\n'))
  const python = process.env['DSH_PY'] ?? 'python3'
  makeWheel(python, scratch, 'invoice_factor', '1.0', '3')
  const replacement = makeWheel(python, scratch, 'invoice_factor', '2.0', '6')
  const venv = await kernelEnvironment({ python, ...await probeInterpreter(python) }, join(scratch, 'venv'), ['packaging>=24.2'])
  const config = join(scratch, 'uv.toml')
  writeFileSync(config, `offline = true\n[pip]\nno-index = true\nfind-links = [${JSON.stringify(scratch)}]\n`)
  const prior = process.env['UV_CONFIG_FILE']
  process.env['UV_CONFIG_FILE'] = config
  const options = { python: venv.python, vendorRoot: join(root, 'vendor', 'prime'), pythonRoot: join(root, 'python'), cwd: scratch }
  const holder = new ReplSession(options)
  const session = new ReplSession({ ...options, skills: discoverSkills([trusted]).skills, startupTimeoutMs: 1500 })
  const cell = (code: string) => session.runCell(code, new Map())
  try {
    // Another kernel holds the venv's real installer lock longer than the handshake/import budget.
    const held = await holder.runCell('from python_repl_core.packages import installation_lock\nlock = installation_lock()\nawait lock.__aenter__()', new Map())
    assert.equal(held.error, undefined, JSON.stringify(held.error))
    const first = cell([
      'from importlib.metadata import version', 'assert version("invoice-factor") == "1.0"',
      'assert "invoice_factor" not in sys.modules', 'original = skills.sample_invoice',
      'print(original.charge([2, 5, 7]))',
    ].join('\n'))
    await delay(2000)
    const released = await holder.runCell('await lock.__aexit__(None, None, None)', new Map())
    assert.equal(released.error, undefined, JSON.stringify(released.error))
    const invoice = await first
    assert.equal(invoice.error, undefined, JSON.stringify(invoice.error))
    assert.equal(invoice.logs.join('').trim(), '42')
    const verified = await cell('receipt = await skills.ensure("sample-invoice")\nassert receipt == {"status":"ready", "changed":[], "stale":[], "import_name":"sample_invoice"}\nassert skills.sample_invoice is original')
    assert.equal(verified.error, undefined, JSON.stringify(verified.error))

    declare('invoice-factor==9')
    const conflict = await cell('receipt = await skills.ensure("sample_invoice")\nassert receipt["status"] == "failed" and "invoice-factor" in receipt["reason"]\nassert not hasattr(skills, "sample_invoice")')
    assert.equal(conflict.error, undefined, JSON.stringify(conflict.error))
    assert.deepEqual(session.skillReport?.loaded, [])
    assert.match(session.skillReport?.failed[0]?.reason ?? '', /invoice-factor/)
    declare('invoice-factor>=1')
    const recovered = await cell('assert (await skills.ensure("sample-invoice"))["status"] == "ready"\nassert skills.sample_invoice is original')
    assert.equal(recovered.error, undefined, JSON.stringify(recovered.error))
    assert.deepEqual(session.skillReport?.loaded, ['sample_invoice'])

    const stale = await cell([
      `await repl.install(${JSON.stringify(replacement)})`, 'receipt = await skills.ensure("sample-invoice")',
      'assert receipt["status"] == "restart_required" and receipt["stale"] == ["invoice_factor"]',
      'assert "await repl.restart()" in receipt["next_step"] and "sample_invoice" not in skills',
    ].join('\n'))
    assert.equal(stale.error, undefined, JSON.stringify(stale.error))
    assert.equal(session.skillReport?.skills[0]?.restart_required, true)
    assert.equal(readFileSync(journal, 'utf8'), 'imported\ncharged\n')
    assert.equal((await cell('await repl.restart()')).error, undefined)
    const restarted = await cell('print((await skills.ensure("sample_invoice"))["status"], skills.sample_invoice.__name__)')
    assert.equal(restarted.error, undefined, JSON.stringify(restarted.error))
    assert.equal(restarted.logs.join('').trim(), 'ready sample_invoice')
    assert.equal(readFileSync(journal, 'utf8'), 'imported\ncharged\nimported\n')
  } finally {
    if (prior === undefined) delete process.env['UV_CONFIG_FILE']
    else process.env['UV_CONFIG_FILE'] = prior
    await Promise.all([holder.dispose(), session.dispose()])
  }
})
