[中文](dotfiles.md) | English

# Using with Dotfiles

[← Docs](README.en.md) · [Repository Layout](architecture.en.md#repository-layout)

`oh-my-harness` distributes reusable plugins, skills, tests, and documentation. Your own `dotfiles` and local state directories decide which components are installed, where entry points live, and which machines or model accounts are configured.

## Dependency Direction and Boundaries

```mermaid
flowchart LR
    O["oh-my-harness
Reusable source · tests · docs"] --> B["Local build artifacts"]
    D["Personal dotfiles
Selections · symlinks · local config"] --> P["Your DSH profile"]
    B --> P
    P --> R["Local DSH and skill entry points"]
    S["Runtime state & credentials
Tool-specific state dirs"] -.-> R
```

Public builds and tests never read private directories, accounts, or internal services, and runtime state never writes back into the source tree:

| Lives in `oh-my-harness` | Lives in personal config / state dirs |
| --- | --- |
| Reusable plugins, skills, and shared code | Model accounts, API keys, personal preferences |
| Examples using reserved addresses and fictional accounts | Host inventories, SSH aliases, private endpoints |
| Synthetic test fixtures and sanitized demos | Real transcripts, screenshots, browser profiles |
| Dependency manifests, licenses, build checks | Profile selections, symlinks, runtime caches |

## One Source, Several Entry Points

Use `oh-my-harness` either as a standalone checkout or as a Git submodule inside your dotfiles, committing public changes and the parent submodule pointer separately:

```text
workspace/
├── oh-my-harness/              Public source
└── personal-config/
    ├── profile/               Your DSH profile
    └── trusted-skills/        Symlinks to reviewed skills only
```

Here, a profile links plugins via `"link:../../oh-my-harness/dsh-python-repl"` and your skill directory symlinks to `skills/<name>`. Keep one source of truth in `oh-my-harness` rather than copying source files into dotfiles and diverging. Whenever paths move, re-verify profile dependencies, CLI symlinks, and running processes.

## Optional External Integrations

`dsh-use` session discovery, dispatch, receipts, and settled waits work standalone, and model selection can read `tiers.normal` / `tiers.fast` from plugin settings or take an explicit model ID. **This repository does not ship a model quota service**: `quota` queries an external compatible provider when present and returns `quota-unavailable` otherwise. See [dsh-use configuration](../archive/dsh-use/README.en.md#configuration).

## Moving a Capability Out of Private Dotfiles

Before upstreaming a component from personal configuration:

1. Ensure it builds and passes tests from a clean checkout without private directories or unreleased services.
2. Inject environment specifics via flags or config files; use reserved addresses (`127.0.0.1`, `192.0.2.0/24`, `example.com`) in examples.
3. Preserve licenses and upstream provenance, and document install, removal, failure modes, and limits.
4. Preserve the real failure shape using fictional fixtures, and audit media and Git history separately for leaks.
5. Once verified, replace the private copy with a symlink or submodule pointer to the public component.
