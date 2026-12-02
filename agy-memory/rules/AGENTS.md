# Agent Memory

Memory exists to preserve **durable strategies, verified rules, and trap warnings** across sessions so you avoid repeating past failures.

- Store layout (`$AGY_MEMORY_DIR`, default `~/.agents/memory`):
  - `index.md`: tiny map injected at session start (<=200 lines / 25KB).
  - `conventions/`: read-only curated norms (human/dreamer maintained).
  - `notes/`: your read-write capture for verified lessons, evidence, and traps.
  - `wiki/`: synthesized cross-linked topic pages built during dreaming.
- Use `agy-memory` (`search`, `read`, `write`, `edit`, `status`, `history`, `rollback`) so writes stay versioned and concurrency-safe.
- Record only high-signal, verified findings—skip transient scratch or unverified guesses.
