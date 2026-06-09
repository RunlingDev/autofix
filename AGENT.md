# Agent Guidance

This repository contains the Autofix webhook runner. Treat `chore/autofix/` as the product source and keep runtime artifacts out of commits.

## Working Rules

- Read the relevant files before editing. The main entry points are `listener.py`, `install.sh`, `codex-prompt.md`, and `DEPLOYMENT.md`.
- Keep code changes scoped to the requested behavior.
- Prefer Python standard library code unless a dependency is already part of the project.
- Preserve the unattended automation contract: jobs must verify GitHub webhook signatures, write logs under `chore/autofix/logs/`, and avoid committing secrets or generated state.
- Do not commit `chore/autofix/.env`, `.codex/`, `.agents/`, logs, caches, or local session files.

## Verification

For Python changes:

```bash
python3 -m py_compile chore/autofix/listener.py chore/autofix/tail_logs.py
```

For shell changes:

```bash
shellcheck chore/autofix/install.sh
```

If a verification tool is unavailable, state that clearly in the final response or pull request body.

## Documentation

Default documentation is English. When changing `README.md` or `CONTRIBUTING.md`, keep the matching `README.zh-CN.md` or `CONTRIBUTING.zh-CN.md` content aligned.
