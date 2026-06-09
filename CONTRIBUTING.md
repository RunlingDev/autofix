# Contributing

Thank you for contributing to Autofix. Keep changes focused, review the automation flow before editing, and avoid committing runtime state.

## Development Guidelines

- Read `AGENT.md` before making code changes.
- Inspect the relevant code path before changing behavior.
- Keep changes small and directly related to the issue or improvement.
- Update documentation when installation, configuration, or webhook behavior changes.
- Do not commit secrets, logs, generated Codex policy files, local agent state, caches, or virtual environments.

## Local Checks

For Python changes, run at least:

```bash
python3 -m py_compile chore/autofix/listener.py chore/autofix/tail_logs.py
```

For installation or deployment changes, review:

```bash
shellcheck chore/autofix/install.sh
```

If `shellcheck` is unavailable, note that in the pull request.

## Commit Style

Use Conventional Commits in English:

```text
docs: add project setup guide
fix: handle malformed webhook payload
feat: resume codex jobs from pr feedback
```

Keep commit messages specific enough for reviewers to understand the reason for the change.

## Pull Requests

Pull requests should include:

- Summary of the change.
- Verification commands and results.
- Any operational impact, such as required environment variable changes.
- Linked issue when applicable.

Do not include `chore/autofix/.env`, files under `chore/autofix/logs/`, `.codex/`, `.agents/`, or generated cache files.
