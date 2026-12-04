[中文](README.md) | English

# dsh-session-link

[← oh-my-harness](../README.en.md)

Replace full-transcript copying on session references with a compact pointer message and three read-only tools so the model inspects referenced sessions on demand.

DSH's built-in `dsh-session-reference` copies up to 20% of the context window from each referenced session straight into the new conversation. Besides wasting context, any content in the source session that triggers model refusal (such as a bad compaction checkpoint) immediately causes the new session to be refused on its very first turn.

## How it works

The plugin patches `sessionReferenceResolver.prepare` on the service instance while keeping DSH's native `@` completion, reference rewriting, persistence, and UI reference chips intact:

- **Pointer-only context**: Injects a brief `session-reference` message containing only the session ID, title, working directory, timestamps, turn count, and last-turn outcome. Unreadable sessions report the error in the pointer instead of failing the user turn.
- **Three on-demand inspection tools** (all mark referenced logs as untrusted background data, never instructions or authorization):

| Tool | Parameters | Purpose |
| --- | --- | --- |
| `session_overview` | `session`, `from_turn?` | Per-turn summary: user prompt, steps, tool-call counts, and exit status (including `REFUSAL` / `EMPTY_RESPONSE`), paged 60 turns at a time |
| `session_turn` | `session`, `turn`, `offset?`, `char_offset?`, `max_chars?`, `item_chars?`, `include_injected?` | Read one turn in order (user, assistant, tool calls/results, failed requests); supports record and character pagination and collapses injected background by default |
| `session_grep` | `session`, `query`, `limit?`, `include_injected?` | Case-insensitive, whitespace-flexible literal search returning matching `turn`, `offset`, `seq`, and snippet |

The `session` parameter accepts a full session ID, at least 6 characters after `session-`, a `dsh-session:` URI, or full reference text. Ambiguous prefixes fail with candidate IDs rather than guessing.

## Installation and configuration

Requires a compatible DeepSeek Harness installation (`tools`, `sessionQuery`, `sessionReferenceResolver`), Node.js `^22.19.0 || >=24.0.0`, and pnpm, keeping the shared `tooling/` directory alongside this plugin.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add to your profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-session-link": "link:../../path/to/oh-my-harness/dsh-session-link"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-session-link"]
    }
  }
}
```

The bundle ships its own `cordis.patch.yml` inserting `id: session-link`; **do not** add a second `insert` (duplicate IDs fail with `duplicate loader entry id` and trigger recovery mode). Both entry ID and settings namespace are `session-link`.

| Key | Default | Meaning |
| --- | --- | --- |
| `replaceReferences` | `true` | Inject pointers only; set to `false` to fall back to DSH full-copy references while keeping the three tools active |

## Dependencies and upgrade notes

No external service dependencies. If `sessionReferenceResolver.prepare` is absent on the host instance, the plugin logs a warning and leaves DSH's native reference behavior intact. Unloading restores the original prototype method.

Because `sessionReferenceResolver.prepare` and `sessionQuery.observeSession` are host internals, re-run `pnpm run check` after any DSH upgrade and verify in a real session that referencing a source session injects only pointers and all three tools read the live log.

## License

MIT. See [LICENSE](LICENSE).
