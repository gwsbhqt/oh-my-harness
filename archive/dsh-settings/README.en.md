[中文](README.md) | English

# dsh-settings

[← oh-my-harness](../README.en.md)

Fold three DSH settings pages — **Preset preferences**, **Skills**, and **Quick replies** — into a single settings-sidebar entry sharing one draft / revert / save header (bundled together because DSH client plugins cannot share UI code across packages).

Across multiple workspaces and dozens of skills, starting a new session meant repeatedly picking the right preset, loading every skill into the prompt regardless of project, and retyping common review prompts by hand.

## Settings pages

| Page | Behavior | Storage |
| --- | --- | --- |
| **Preset preferences** | Set the default agent preset per workspace; when `agents.createSession(request)` omits a preset, fills it from the project matching `request.cwd` | `presetPreferences` section in `preferences.json` |
| **Skills** | Adjust per-skill exposure globally and per project (managing standard skills and `python-repl` skills separately), and expose `skillExposure.disabledPySkills` to `python-repl` | `~/.agents/skill-exposure.json` |
| **Quick replies** | Adds a composer-toolbar button to send preset phrases in one click, plus a settings page to edit presets | `quickReplies` section in `preferences.json` |

## Installation and configuration

Requires a compatible DeepSeek Harness installation, Node.js `^22.19.0 || >=24.0.0`, and pnpm, keeping the shared `tooling/` directory alongside this plugin.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add to your profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-settings": "link:../../path/to/oh-my-harness/dsh-settings"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-settings"]
    }
  }
}
```

The bundle ships `cordis.patch.yml` registering a single `id: settings-prefs` entry (same settings namespace); do not add a duplicate `insert`.

The only host configuration option is the `volatile` `quickReply` switch (default `true`):

```yaml
- id: settings-prefs
  config:
    quickReply: false
```

Setting `quickReply: false` hides both the composer toolbar button and the Quick replies settings page immediately without restarting. All other preferences are edited directly in the UI.

## Verification and license

`pnpm run check` runs both Node and web typechecks (`tsconfig.json` + `tsconfig.web.json`), builds both targets, and runs unit tests. See [AGENTS.md](AGENTS.md) for internal layout details.

MIT. See [LICENSE](LICENSE).
