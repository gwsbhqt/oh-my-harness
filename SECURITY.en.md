[中文](SECURITY.md) | English

# Security Policy

## Reporting a Vulnerability

Report security issues through [GitHub private vulnerability reporting](https://github.com/gwsbhqt/oh-my-harness/security/advisories/new). Include the affected component, commit hash, prerequisites, a minimal fictional reproduction, and security impact. Strip credentials, account records, authenticated screenshots, session transcripts, and private endpoints.

For regular bugs, use the [bug issue template](.github/ISSUE_TEMPLATE/bug.yml). Never post exploit details in public issues.

## Trust Boundaries

- **Host and model:** DeepSeek Harness and Antigravity own model execution, sessions, and tool policies. Extensions do not make arbitrary model output trustworthy; verify plugin compatibility before loading.
- **Python kernels (not a sandbox):** `dsh-python-repl`, `agy-python-repl`, and trusted Python skills run directly with the OS user's filesystem, network, and process permissions. Host approvals govern calls routed through the `tools` bridge, not direct Python execution; importing skills runs package code at load time.
- **Browser control:** Attaching to a browser exposes cookies and authenticated tabs in that profile. Bind DevTools debugging endpoints to localhost or an explicitly authenticated tunnel.
- **Desktop control:** macOS Accessibility and input permissions act on live applications. Binding actions to window handles prevents wrong-window clicks but cannot eliminate focus contention if a user is typing concurrently.
- **Remote hosts:** `remote-host` executes real commands and transfers over SSH using your local SSH config and keys. Explicit remote failures never silently fall back to local execution, and timeouts or disconnects do not roll back remote side effects.
- **Local control sockets:** Unix sockets exposed by `dsh-use` and `agy-use` are single-user local endpoints—never proxy them onto untrusted networks. Read-only flags restrict the control RPC, not the underlying host process.
- **Stored state and captures:** Kernel snapshots, saved full outputs, diagnostics, and host transcripts may retain data omitted from bounded chat previews; manage file permissions and retention accordingly.
- **Context and stream helpers:** `dsh-compaction-bound`, `dsh-guard`, and `dsh-monitor` handle compaction bounds, stream anomaly checks, and transient wakeups; they do not replace semantic verification or durable event queues.

## Safe Testing

Test only against fictional fixtures, local examples, and targets you are authorized to access. Avoid production state and automatic retries of side-effecting operations whose outcome is unknown.
