/**
 * Model-facing text for persistent cells.
 *
 * The official Python SDK preamble teaches "the body of an async Python
 * function" with a top-level `return`. That is TRUE of the shipped TypeScript
 * backend and FALSE here: a persistent cell is module-level code, so
 * `return` is a SyntaxError and the trailing expression is what shows.
 * Leaving both texts in the prompt would be a direct contradiction, so we
 * replace the preamble and keep the generated declarations.
 *
 * @module
 */

import { renderPythonDeclarations } from './python-declarations.ts'
import { accessPath, summarize, TOP_LEVEL, type ToolSchemaLike } from './catalog.ts'
import type { SkillSummary } from './skill-discovery.ts'
import { SUBAGENT_WAIT_MS } from './subagent.ts'

export const RUN_CODE_DESCRIPTION = 'Execute a persistent Python cell (variables, functions, and imports persist across cells and restarts; unserializable handles drop and are named). Top-level await works; top-level return does not. Output displays stdout or a small non-None trailing expression. Use the SDK catalog for tool contracts; failed cells keep prior effects. Run target-repo tests and CLIs through that project\'s own environment.'

/** run_code's runtime-owned instructions: the PTC executor puts its own generic sentence first. */
export const RUN_CODE_EXECUTION_INSTRUCTIONS = RUN_CODE_DESCRIPTION.replace(/^Execute a persistent Python cell\. /, 'Each program is a persistent Python cell, not a function body. ')

/**
 * Say how the fully declared non-top-level tools are reached.
 *
 * The generated protocol lists them beside `bash` and friends, which reads as
 * "these are top-level too" — a bare `job_output(...)` would be a NameError.
 * One line names the real access path.
 */
export function renderResidentAccess(names: readonly string[]): string {
  if (names.length === 0) return ''
  const paths = [...names].sort().map((name) => `\`${accessPath(name)}\``).join(', ')
  return `\n\nAlso declared in full above, but reached through \`tools\` (they are NOT top-level names): ${paths}.`
}

export function renderToolSummaries(schemas: readonly ToolSchemaLike[]): string {
  return [
    '## Other DSH tools (summaries, not signatures)',
    'Call `await tools.describe("name")` for full input and output schemas. These names are registered, not a guarantee of credentials or external readiness.',
    ...[...schemas].sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0)
      .map((schema) => `- \`${accessPath(schema.name)}\` — ${summarize(schema.description) || 'description unavailable'}`),
  ].join('\n')
}

/** Render the declarations from the same schemas used for this cell's actual bindings. */
export function renderPythonToolSection(schemas: readonly ToolSchemaLike[], residentTools: readonly string[], subagent: boolean): string {
  const resident = new Set(residentTools)
  const declared = (schema: ToolSchemaLike) => TOP_LEVEL.has(schema.name) || resident.has(schema.name)
  const full = schemas.filter(declared)
  return `${cellInstructions(subagent)}\n\n\`\`\`python\n${renderPythonDeclarations(full)}\n\`\`\``
    + renderResidentAccess(full.map(schema => schema.name).filter(name => !TOP_LEVEL.has(name)))
    + '\n\n' + renderToolSummaries(schemas.filter(schema => !declared(schema)))
}

/** Marks the end of the official preamble: everything from here is generated. */
const DECLARATION_FENCE = '```python'

/**
 * The cell-semantics preamble. Replaces the official function-body text.
 * Written for a model that must decide what NOT to print.
 */
export const CELL_INSTRUCTIONS = `## Writing code for run_code

\`run_code\` runs a persistent Python CELL, not a function body: namespace state persists across cells.

- **No top-level \`return\`** (SyntaxError). End with a small non-\`None\` trailing expression (bound to \`_\`) or \`print(...)\`; assignments display nothing.
- Top-level \`await\` works. DSH tools accept kwargs or one dict (\`await tools.web_fetch(url=u)\`). Six top-level helpers take positional args: \`read\`, \`write\`, \`edit\`, \`bash\`, \`glob\`, \`grep\`.
- Already bound in every kernel (no import needed): \`json\`, \`os\`, \`re\`, \`sys\`, \`time\`, \`asyncio\`, \`Path\`, \`Counter\`, \`defaultdict\`, \`timedelta\`, \`timezone\`. Anything else needs an import in this kernel, even if a \`bash\` subprocess or an earlier kernel imported it; rebinding or re-importing these names is fine.
- Batch related reads, analysis, and writes in ONE cell (each cell is a round trip). On turn 1 of a new workspace, summarize directory counts (never dump hundreds of paths) and inspect briefs/configs/schemas in 1–2 batched cells; on later turns, read newly delivered briefs and inspect new input files together in the same cell. Check \`await repl.helpers()\` before rewriting a helper (\`repl\` is reserved).

### Shell & file helpers

- Prefer structured helpers over shell equivalents: \`read\` (not \`cat\`/\`head\`/\`tail\`/\`sed -n\`), \`glob\` (not \`find\`/\`ls\`), \`grep\` (not \`grep -r\`/\`rg\`), \`edit\`/\`write\` (not \`echo >\`/\`sed -i\` or manual read-replace-write).
- Run independent commands via \`await asyncio.gather(bash(a, ...), bash(b, ...))\` and collect with \`r = await r\` or \`await asyncio.gather(*(r.wait() for r in receipts))\`. A slow command becomes a background job. If collection raises \`JobStillRunning\` (a \`TimeoutError\`), DSH wakes you when it finishes. \`bash(..., run_in_background=True)\` returns immediately; use \`await r.peek()\` / \`await r.kill()\`, and read \`r.stdout\`, \`r.stderr\`, \`r.exitCode\`.
- \`exitCode\` reflects the LAST command in a pipeline; use separate calls or \`set -o pipefail\`, pass multi-line input via \`bash(..., stdin=payload)\`, keep output whole instead of piping to \`head\`/\`tail\`, and never silence errors with \`2>/dev/null\`.
- Run commands through \`bash\`, not \`subprocess\`/\`os.system\`. Child processes started directly in Python die with the kernel unless started via \`bash(..., run_in_background=True)\` or \`start_new_session=True\`.

### Capabilities, packages & images

- \`run_code\` requires \`code\` and \`description\`. Generated \`TypedDict\` classes are schema docs only — pass plain JSON-compatible dicts/values, never instantiate \`Args\`. Image tool results attach images on the next turn.
- Reach non-top-level tools via \`tools.<name>\` (use \`tools["name"]\` only for non-identifiers or \`list\`/\`describe\`). Inspect undeclared schemas via \`await tools.describe("name")\` and paginate with \`next_cursor\`.
- \`skills\` holds configured Python modules (\`await skills.list()\`, \`await skills.describe("name")\`, recheck via \`await skills.ensure("name")\` — use only when \`status == "ready"\`, run \`await repl.restart()\` on \`restart_required\`; call \`await skills.reload("name")\` after editing a skill\'s Python source, when \`skills.list()\` marks it \`stale: True\`). For DSH instruction skills use \`await tools.skill({"name": "..."})\`.
- Inspect kernel state via \`repl.info()\`, \`repl.list(query=...)\`, \`repl.describe("name")\`, \`repl.restore_binding("bash")\`, and pin costly values with \`await repl.keep("name")\` (unused names archive at 100 cells and drop at 200).
- Missing analysis library: \`await repl.install("pkg")\` (persists in kernel venv; if \`stale\` modules are reported, run \`await repl.restart()\`). Run target repo tests/CLIs via \`bash\` in that repo's own environment instead of installing repo deps here.
- Images: inspect the whole rendered image directly; crop only unreadable small text, never count axis/bar pixels with numpy.

### Keep data in the kernel & read budgets

- Keep parsed datasets, lookup tables, and parameterized helper functions in persistent kernel variables across turns—never re-read unchanged files from disk, rewrite data-loading code, write standalone temp \`.py\` scripts just to run via \`bash("python3 ...")\`, or rewrite whole existing files from multiline strings (patch with \`await edit(...)\`).
- Store large results in variables and keep stdout compact (target ≤ 30 lines / ≤ 2 KB per cell; cell output past ~8,000 tokens is truncated): never \`print()\` whole source files, JSON blobs, or full diffs—filter or aggregate in Python and print only minimal final outputs in the same cell instead of adding print-only follow-up cells. Check \`await repl.size(v)\` / \`await repl.preview(v)\`, and never retype printed values into later code.
- \`bash\`, \`read\`, \`grep\`, \`glob\`, and \`job_output\` results support attribute access (\`r.stdout.text\`, \`r.text\`, \`r.exitCode\`, \`r.iter_paths()\`, \`m.location\`, \`m.lineNumber\`, \`m.line\`). Always verify \`truncated\`, \`next_cursor\`, \`spillPath\`, \`outputCapped\`, \`unreadable\`, and \`unreadableIncomplete\`: for \`grep\`, \`outputCapped: true\` means partial results — Narrow \`path\`, \`include\` or \`pattern\`. Use \`await repl.require_complete(r)\` for spilled bash output, and continue \`read\` windows at \`r.lines[-1].number + 1\` (or \`await repl.read_window(r)\`).
- Retain failure evidence (\`exitCode\`, \`stderr\`, paths, line numbers); a succeeded cell does not mean its subprocess succeeded. Unattributed fd/async output appears under \`[background output (unattributed)]\`.

### Facts & rules easy to miss

- \`glob\` with a slash matches from workspace root; without a slash (\`*.ts\`) it matches at any depth.
- Multi-edit one file via \`await edit(p, edits=[{"old_string": a, "new_string": b}, ...])\`, returning \`{"applied": n, "results": [...]}\`. File policy counts only \`read\` (not \`grep\`/\`bash\`/\`open()\`); re-read right before editing if the file changed.
- Rule of Two: the second time you repeat a print/slice/check/parse snippet, extract a named kernel helper returning data (use \`await read(path, offset, limit)\` for numbered slices) and reuse it.

### Background work

- Never wait in a cell for a job, a subagent or anything slow: while a cell runs the user cannot reach you and you cannot do other work. End your reply; DSH wakes you when a background job or subagent finishes. \`tools.job_output({"job_id": id, "wait": True})\` waits only a few seconds and then returns \`status: "running"\` — a timeout, not a failure. Stream reads consume output; use \`await r\` / \`await r.peek()\`, and note \`status: "completed"\` covers non-zero exits too (\`job["detail"]\`).
- \`asyncio.create_task\` work loses tool access after its cell ends; use \`run_in_background=True\` for shell jobs or \`job = await repl.background(work)\` for long Python work: the cell ends at once, the work shows as a DSH background job (\`job_kill\` stops it), and DSH wakes you when it finishes; \`await job\` then gives its value or raises its error. Report progress inside with \`repl.progress(...)\`.
- Start independent subagents in one cell via \`await tools.subagent(description=..., prompt=...)\` and keep their names in a dict (do not poll in-cell; ask for long outputs in a file). When code must gather/branch on child outputs, use \`await repl.agent(prompt, schema=None, model=None, provider=None)\` inside \`repl.background\` (never tell a schema child to avoid tools).

### Failure, cancellation & deliverables

- Failed tool calls raise \`ToolCallError\` (\`.toolName\`, \`str(exc)\`). Catch \`ToolCallError\` per independent item, stop on dependent failures, and never catch \`BaseException\`/\`CancelledError\` to continue issuing tools.
- Failed/cancelled cells do NOT roll back prior variables or side effects; inspect saved partial state before re-running only remaining steps. Send strict JSON-compatible values (no NaN/Infinity/bytes/sets without explicit conversion). Use \`timeoutMs\` on \`run_code\` for potentially hanging cells; \`asyncio.wait_for\` timeouts leave external work unknown.
- Direct filesystem/network/subprocesses run trusted without DSH tool sandboxing; test with harmless fixtures, and call \`await tools.present({...})\` to deliver user-requested output files.

The available tools:`

const SUBAGENT_WAIT = `${SUBAGENT_WAIT_MS / 60_000} minutes`

/**
 * A subagent's run ends with its turn, and DSH then stops its jobs without a
 * notice (src/subagent.ts), so every "end your reply, DSH wakes you" becomes
 * "wait for it in a cell". Each pair must match CELL_INSTRUCTIONS exactly.
 */
const SUBAGENT_SWAPS: ReadonlyArray<readonly [string, string]> = [
  [
    'A slow command becomes a background job. If collection raises `JobStillRunning` (a `TimeoutError`), DSH wakes you when it finishes.',
    `A cell waits up to ${SUBAGENT_WAIT} on a command: a longer one keeps running and \`r\` says so; \`await r\` waits again (each wait lasts up to ${SUBAGENT_WAIT}, then raises \`JobStillRunning\`, a \`TimeoutError\`).`,
  ],
  [
    'Never wait in a cell for a job, a subagent or anything slow: while a cell runs the user cannot reach you and you cannot do other work. End your reply; DSH wakes you when a background job or subagent finishes. `tools.job_output({"job_id": id, "wait": True})` waits only a few seconds and then returns `status: "running"` — a timeout, not a failure.',
    'You are a subagent: ending your turn ends your run. DSH then stops every background job, `repl.background` work and kernel task you started, and no notice ever comes back. '
      + 'So before you finish, wait in a cell for every result you need: `await r` on a bash handle, `await job` on `repl.background` work, or call `tools.job_output({"job_id": id, "wait": True})` again until its status is not `running`. '
      + `Each wait lasts up to ${SUBAGENT_WAIT}; \`running\` after one is a timeout, not a failure. Never end your turn while a job you depend on is still running.`,
  ],
  [
    'the cell ends at once, the work shows as a DSH background job (`job_kill` stops it), and DSH wakes you when it finishes; `await job` then gives its value or raises its error.',
    'the cell ends at once and the work shows as a DSH background job (`job_kill` stops it). You are a subagent, so `await job` in a later cell before you finish: ending your turn stops the work with no notice. `await job` gives its value or raises its error.',
  ],
]

/** The cell preamble for a root session, or its subagent version. */
export function cellInstructions(subagent = false): string {
  if (!subagent) return CELL_INSTRUCTIONS
  return SUBAGENT_SWAPS.reduce((text, [from, to]) => {
    if (!text.includes(from)) throw new Error(`dsh-python-repl: subagent prompt text out of date: ${from.slice(0, 60)}`)
    return text.replace(from, to)
  }, CELL_INSTRUCTIONS)
}

/**
 * Replace the official preamble with cell semantics, keeping the generated
 * declaration block verbatim.
 *
 * Splitting on the fence rather than pattern-matching the prose keeps this
 * robust: the declarations are machine-generated from live schemas and must
 * survive untouched, while the prose above them is what contradicts us.
 *
 * @param officialSection - the text `renderToolsSdkPy` produced.
 * @param options.subagent - the session is a delegated subagent (src/subagent.ts).
 * @returns the section with our preamble, or the original if the shape is
 *   unrecognized (fail visible, not silent).
 */
export function rewriteSdkSection(officialSection: string, options: { subagent?: boolean } = {}): string {
  const fenceAt = officialSection.indexOf(DECLARATION_FENCE)
  if (fenceAt === -1) return officialSection
  const declarations = officialSection.slice(fenceAt)
  return `${cellInstructions(options.subagent === true)}\n\n${declarations}`
}

/**
 * Map the configured Python skills to their kernel names.
 *
 * Their descriptions are already in the host's skill list; this only says
 * which of them are importable modules and under what name, as Prime's
 * `python_import` does. A description is repeated only when the Python
 * instructions describe the skill differently: the line is in every request.
 *
 * @returns the section text, or '' when there is nothing to say.
 */
export function renderSkillCatalog(skills: readonly SkillSummary[]): string {
  const python = skills.filter((s) => s.status === 'discovered')
  if (python.length === 0) return ''
  return [
    '## Python skills',
    '',
    'These skills are Python modules, imported into the kernel before the first cell. Their descriptions are in the skill list; a line repeats one only when the Python instructions describe the skill differently. Use skills.describe for the full document. '
      + 'If one failed to import, the session context says why.',
    '',
    ...python.map((s) => `- \`skills.${s.import_name}\` — ${s.skill}${s.standard_description === undefined ? '' : `: ${s.description.replace(/\s+/g, ' ').slice(0, 160)}`} (${s.instructions_file})`),
  ].join('\n')
}
