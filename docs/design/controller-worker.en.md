[中文](controller-worker.md) | English

# Controller and Worker Need Receipts, Settled State, and Independent Acceptance

When splitting a long job across two visible DSH conversations—a controller and a worker—the real failure modes are rarely about code generation. They come from three control-loop illusions:

1. **Blind retries after a timeout**: Dispatch succeeds, the local `wait` call times out, and the caller assumes nothing went out and re-sends the prompt—running the same migration twice.
2. **Mistaking turn completion for task completion**: A turn ends with `completed`, yet background builds are still running, subagents are queued, or the worker simply hit its 10-round segment cap.
3. **Polling the worker with model turns**: Waking the controller every two minutes just to print “still waiting” balloons context until the controller loses track of its own acceptance criteria.

[`dsh-use`](../../archive/dsh-use/README.en.md) and [`dsh-supervise`](../../archive/dsh-use/skills/dsh-supervise/SKILL.md) do not invent a separate multi-agent engine. They wire DSH's existing sessions, persistent goals, and job state into a verifiable control loop: **dispatch with a receipt → wait for settled state → supervise with structured heartbeats → accept against independent evidence**.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/controller-worker-dark.en.svg">
  <img alt="Controller dispatch, receipt boundary, non-blocking wakeup, and independent verification flow" src="../assets/controller-worker-light.en.svg">
</picture>

## Why Naive Send-and-Poll Loops Break

- **No `since` sequence means no safe recovery**: If wait logic fails after dispatch, retrying without the starting transcript sequence cannot distinguish “message never arrived” from “worker is already mid-task.”
- **Single-turn status lies about active work**: A DSH persistent goal can be active without being armed to continue automatically; conversely, there is a narrow race window between a background job exiting and the host queuing the completion event.
- **Grepping prose for “done” triggers false positives**: A worker writing “Phase 1 is done, moving to tests” fools keyword watchers while tests have not even started.

## Architecture: Receipts, Settled Predicate, Durable Watches, and Watchdog

### 1. Transferable Briefs & Separate Finish Lines

The worker cannot see the controller's prior conversation. The [brief template](../../archive/dsh-use/skills/dsh-supervise/references/brief-template.md) makes end state, checklist, verification commands, excluded resources, and controller review milestones explicit before dispatch. The controller typically delegates routine execution to a fast model tier in bounded 10-round goal segments while pausing its own goal so neither session burns turns just restating that it is waiting.

### 2. Receipts Lock the Observation Boundary

A successful send returns `{ requestId, sessionId, since }` (plus a `watchId` if completion notification was registered):

```text
Send accepted -> { requestId, sessionId, since, watchId }
Wait times out -> NEVER resend the task. Query sessionId and resume waiting from `since`.
Watch setup fails after send -> Keep send receipt + error; fall back to `wait --settled`.
```

The [Python async wrapper](../../archive/dsh-use/skills/dsh-use/src/dsh_use/__init__.py) preserves raw JSON, exit codes, and stderr verbatim. Cancelling the local wrapper never silently cancels or replays the remote DSH session.

### 3. `wait --settled`: Beyond “Turn Ended”

[`service.ts`](../../archive/dsh-use/src/service.ts) checks four invariants before declaring a session settled:

| Check | Rule |
| --- | --- |
| **Post-`since` turn** | A new turn ended after `since`, and the final turn did not fail or abort |
| **No active work** | No running/queued subagents, no active background jobs, no pending host restart |
| **Goal state** | Goal is not simultaneously active and armed to auto-continue |
| **Debounce window** | Clear state must hold for **3 seconds** (default) to bridge job-exit to event-queue gaps |

If required host state cannot be read, the command returns an explicit `unsupported` error rather than guessing completion.

### 4. Event-Driven Wakeups Without a Model Loop

Code handles waiting; models wake only for decisions or verification:

- **Durable completion watches ([`done-watch.ts`](../../archive/dsh-use/src/done-watch.ts))**: Listens to host status events with a 5-second fallback timer using the same settled predicate. Concurrent registrations for the same worker/recipient merge automatically, and pending question notices are deduplicated by ID. Across restarts, pending watches resume—except records interrupted in `delivering`, which are marked failed rather than blindly re-sent because delivery status is unknown.
- **Structured watchdog ([`watchdog.py`](../../archive/dsh-use/skills/dsh-supervise/scripts/watchdog.py))**: Polls structured status, goal phase, job ownership, and transcript sequence every **120 seconds** (**30-minute** stall threshold, **15-minute** outage reminder). Unobserved network outages pause stall timers rather than firing false alarms; the controller model only wakes on real stalls, outages, or settled completion.

The watchdog state machine runs offline with synthetic clocks and states:

```sh
python3 -I dsh-use/skills/dsh-supervise/scripts/test_watchdog.py
```

## Tradeoffs & Boundaries

- **Worktrees isolate files, not credentials or UI**: Separate Git worktrees prevent file collisions, but workers on the same machine still share credentials, browser logins, and desktop focus. The brief must still constrain shared resources.
- **Fail-loud over duplicate delivery**: Marking an interrupted `delivering` watch as failed avoids waking a controller twice with stale or duplicate triggers; it is a deliberate safety tradeoff, not an exactly-once queue.
- **Advancing sequence numbers can hide thrashing**: A worker stuck in a repetitive retry loop still increments transcript sequence numbers. Final acceptance always requires inspecting actual file diffs, test output, and checklist state.

## Sources & Tests

- Plugin & skill docs: [dsh-use](../../archive/dsh-use/README.en.md) · [dsh-supervise skill](../../archive/dsh-use/skills/dsh-supervise/SKILL.md) · [brief template](../../archive/dsh-use/skills/dsh-supervise/references/brief-template.md)
- Implementation: [gateway adapter](../../archive/dsh-use/src/gateway.ts) · [settled checks](../../archive/dsh-use/src/service.ts) · [done-watch](../../archive/dsh-use/src/done-watch.ts) · [watchdog](../../archive/dsh-use/skills/dsh-supervise/scripts/watchdog.py)
- Verification: [done-watch tests](../../archive/dsh-use/test/done-watch.test.ts) · [watchdog tests](../../archive/dsh-use/skills/dsh-supervise/scripts/test_watchdog.py)
