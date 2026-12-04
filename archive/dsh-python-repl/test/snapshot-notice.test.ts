import { strict as assert } from 'node:assert'
import { chmod, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { it } from 'node:test'
import { AutoSaveFeedback, autoSaveMessage, enrichSkippedSnapshot, snapshotFiles, snapshotResult } from '../src/snapshot.ts'

it('prefers concise single-item reason, falls back to readable manifest only when needed, and deduplicates notices', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'repl-skip-notice-'))
  t.after(async () => {
    await chmod(dir, 0o700).catch(() => {})
    await rm(dir, { recursive: true, force: true })
  })
  const target = snapshotFiles(dir)

  // 1. Positive: real reason present -> surfaces concise reason without printing manifest path; repeat stays silent.
  const feedback = new AutoSaveFeedback()
  const okWithReason = await enrichSkippedSnapshot(snapshotResult({
    status: 'ok',
    logs: [],
    fields: {
      saved: ['counter'],
      skipped: [{ name: 'gen_a', reason: `TypeError:\n  cannot pickle ${'x'.repeat(220)}` }],
    },
  }), target)
  feedback.record(okWithReason)
  assert.equal(feedback.issue?.kind, 'skipped')
  if (feedback.issue?.kind === 'skipped') {
    assert.equal(feedback.issue.manifestPath, undefined)
    assert.ok(feedback.issue.example && feedback.issue.example.reason.length <= 120)
  }
  const firstNotice = feedback.takeNotice()
  assert.ok(firstNotice && firstNotice.includes('gen_a (TypeError: cannot pickle') && !firstNotice.includes('kernel-state.json'))
  assert.equal(feedback.takeNotice(), undefined)

  // 2. Reason change for the same variable name -> new reason visible, NO duplicate resume notice.
  const okReasonChanged = await enrichSkippedSnapshot(snapshotResult({
    status: 'ok',
    logs: [],
    fields: {
      saved: ['counter'],
      skipped: [{ name: 'gen_a', reason: 'ValueError: bad state' }],
    },
  }), target)
  feedback.record(okReasonChanged)
  const changedNotice = feedback.takeNotice()
  assert.ok(changedNotice && changedNotice.includes('gen_a (ValueError: bad state)'))
  assert.ok(!changedNotice.includes('Automatic saving has resumed'))
  assert.equal(feedback.takeNotice(), undefined)

  // 3. Recovery from failed -> skipped(A) -> skipped(B): resume notice emitted ONCE on recovery, never repeated on reason change.
  feedback.record({ status: 'failed', reason: 'disk full' })
  assert.match(feedback.takeNotice() ?? '', /^Automatic save failed/)
  feedback.record(okWithReason)
  const resumedToSkip = feedback.takeNotice()
  assert.ok(resumedToSkip?.startsWith('Automatic saving has resumed. Automatic save skipped'))
  feedback.record(okReasonChanged)
  const nextSkipOnly = feedback.takeNotice()
  assert.ok(nextSkipOnly?.startsWith('Automatic save skipped') && !nextSkipOnly.includes('Automatic saving has resumed'))

  // 4. Fault/fallback without usable reason AND without readable manifest -> never fabricates path or reason.
  const missingManifest = await enrichSkippedSnapshot(snapshotResult({
    status: 'ok',
    logs: [],
    fields: { saved: ['counter'], skipped: [{ name: 'opaque_var', reason: '   ' }] },
  }), target)
  feedback.record(missingManifest)
  const noManifestNotice = feedback.takeNotice()
  assert.equal(noManifestNotice, 'Automatic save skipped 1 name in this snapshot (opaque_var).')
  if (feedback.issue?.kind === 'skipped') assert.equal(feedback.issue.manifestPath, undefined)

  // 5. Real readable manifest on disk with empty reasons -> exposes real readable manifestPath.
  await writeFile(target.path, 'stub-payload')
  await writeFile(target.manifestPath, JSON.stringify({
    version: 1,
    timestamp: new Date().toISOString(),
    savedNames: ['counter'],
    skipped: [{ name: 'opaque_var', reason: '' }],
    pruned: [],
  }))
  const fromAnotherSave = snapshotResult({
    status: 'ok', logs: [], fields: { saved: [], skipped: [{ name: 'other_var' }] },
  })
  assert.deepEqual(await enrichSkippedSnapshot(fromAnotherSave, target), fromAnotherSave)

  const withManifest = await enrichSkippedSnapshot(snapshotResult({
    status: 'ok',
    logs: [],
    fields: { saved: ['counter'], skipped: [{ name: 'opaque_var', reason: '' }] },
  }), target)
  feedback.record(withManifest)
  assert.equal(feedback.issue?.kind === 'skipped' ? feedback.issue.manifestPath : undefined, target.manifestPath)
  const manifestNotice = feedback.takeNotice()
  assert.equal(manifestNotice, `Automatic save skipped 1 name in this snapshot (opaque_var). Manifest: ${target.manifestPath}`)
  assert.equal(autoSaveMessage(feedback.issue!), manifestNotice)
  assert.equal(feedback.takeNotice(), undefined)

  // 6. Ephemeral handles and underscore scratch names stay quiet in auto-save notices while actionable skips surface.
  feedback.record(snapshotResult({
    status: 'ok',
    logs: [],
    fields: {
      saved: ['counter'],
      skipped: [
        { name: 'gen', reason: "TypeError: cannot pickle 'generator' object" },
        { name: 'm', reason: "TypeError: cannot pickle 're.Match' object" },
        { name: 'reader', reason: "TypeError: cannot pickle '_csv.reader' object" },
        { name: '_conn', reason: "TypeError: cannot pickle 'sqlite3.Connection' object" },
      ],
    },
  }))
  assert.equal(feedback.issue, undefined)
  assert.equal(feedback.takeNotice(), undefined)

  feedback.record(snapshotResult({
    status: 'ok',
    logs: [],
    fields: {
      saved: ['counter'],
      skipped: [
        { name: 'gen', reason: "TypeError: cannot pickle 'generator' object" },
        { name: '_conn', reason: "TypeError: cannot pickle 'sqlite3.Connection' object" },
        { name: 'conn', reason: "TypeError: cannot pickle 'sqlite3.Connection' object" },
      ],
    },
  }))
  assert.deepEqual(feedback.issue, {
    kind: 'skipped',
    count: 1,
    names: ['conn'],
    example: { name: 'conn', reason: "TypeError: cannot pickle 'sqlite3.Connection' object" },
  })
  assert.match(feedback.takeNotice()!, /Automatic save skipped 1 name in this snapshot \(conn\)/)
})
