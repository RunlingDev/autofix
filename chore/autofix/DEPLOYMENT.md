# Automatic Develop Deployment Guide

This directory contains a minimal webhook service for issue-driven Codex automation.

## Scope

The service is intended for issue automation only:

1. GitHub receives a new issue event.
2. A repository webhook calls this listener directly.
3. The webhook starts one fresh `codex exec` session in the repository directory.
4. Codex reads the prompt, reads repository agent guidance, fixes the issue, commits, pushes, and creates a PR.
5. Humans review and merge the PR.

The webhook does not resume old Codex sessions. One issue event creates one independent Codex conversation.

## Files

- `install.sh`: install systemd service for `listener`, load project Codex execpolicy rules to `.codex/execpolicy`
- `codex-prompt.md`: the prompt loaded into Codex for each issue.
- `listener.py`: stdlib-only Python webhook server.
- `.env`: env file for `listener`, loaded by systemd.
- `logs/`: runtime logs created by the webhook service. Do not commit logs.

## Prerequisites

- Python 3.11 or newer.
- `codex` CLI installed and authenticated for the automation user.
- `gh` CLI installed and authenticated with permission to read issues and create PRs.
- Docker Compose available through `docker compose` or `docker-compose`.
- Git remotes configured in the repository:
  - `upstream` -> the canonical repository, for example `https://github.com/owner/repository.git`
  - `origin` -> the writable fork or bot repository.
- A git/gh network proxy (not necessary), specified in env var `HTTPS_PROXY`.
- A webhook secret, specified in env var `AUTOFIX_WEBHOOK_SECRET`, configured as the GitHub webhook secret.

## Codex Rules

Install the rules file into the repository's project-level Codex execpolicy directory:

```bash
export HTTPS_PROXY="http://your-proxy-ip:port"
sudo chmod +x install.sh
./install.sh
```

The rules allow these command families:

- `git`: `fetch`, `pull`, `push`, `commit`, `status`, `log`, `merge`, `stash`, `checkout`, `diff`, `add`
- `gh`: `repo`, `issue`, `pr`, `run`, `workflow`, `search`, `api`
- `npm`: `ci`, `install`, `run`, `test`
- `docker compose` and `docker-compose`: local build/runtime smoke tests

Networked git/gh commands can set `HTTPS_PROXY` / `https_proxy` from the environment when a proxy is configured. The listener removes these variables before launching Codex so model API requests do not use this proxy.

Agents should prefer direct commands so the command argv starts with the real executable, for example `git`, `gh`, `npm`, or `docker`. When `HTTPS_PROXY` must be injected inline, `install.sh` also generates exact `/bin/bash -lc "HTTPS_PROXY=... git/gh ..."` allow rules. Do not use shell-wrapped command forms unless they are explicitly generated in `.codex/execpolicy/autofix.rules`.

Git write and network operations must be executed with rules-authorized elevation because `.git` is read-only in the normal workspace sandbox. Agents should not try normal sandbox execution first for `git add`, `git commit`, `git checkout`, `git merge`, `git stash`, `git pull`, or `git push`; they must run the proper direct `git ...` command with elevated execution, using `sandbox_permissions=require_escalated` when invoking shell/tool calls. Agents must never create, edit, delete, or work around `.git/index.lock`.

Change `.codex/execpolicy/autofix.rules` to edit the allowed command range after installation.

The webhook invokes:

```bash
codex -c 'approvals_reviewer="auto_review"' -a on-request exec --cd /path/to/repository --sandbox workspace-write --json -
```

The prompt constrains the agent to the allowed automation flow and command families.
It also requires agents to read `AGENT.md`, inspect the affected code domain, create a Plan before implementation, and write detailed Conventional Commit messages that close the issue.
Use `AUTOFIX_CODEX_APPROVAL="on-request"` for unattended operation. This lets the model request elevated execution when sandbox or network limits apply, while `approvals_reviewer="auto_review"` evaluates those requests against execpolicy rules instead of asking a human.

## Resume Codex Jobs

The listener runs Codex with `--json` and records the emitted Codex `thread_id`.
When PR feedback resumes an existing session, the listener runs non-interactively:

```bash
codex -c 'approvals_reviewer="auto_review"' -a on-request exec --cd /path/to/repository --sandbox workspace-write --json resume <codex_session_id> -
```

The trailing `-` reads the resume prompt from stdin, so webhook-triggered resumes do not require a terminal.

For every job, the listener writes:

- A `.log` file with raw Codex JSONL output.
- A `.json` metadata file with job status, `codex_session_id`, and `resume_command` when the session id is available.

The metadata file is stored beside the log file under `chore/autofix/logs/`.
The listener also records issue/PR/session bindings in `chore/autofix/logs/autofix-sessions.csv` by default.

To resume a job manually:

```bash
codex resume <codex_session_id>
```

or copy the `resume_command` value from the job metadata JSON.

## Environment

Move `.env.example` to `.env`, and fill it with correct values.

DO NOT commit `.env`!

`.env` file will be loaded by systemd.

Required:

```
AUTOFIX_WEBHOOK_SECRET="replace-with-a-long-random-webhook-secret"
```

Recommended:

```bash
HTTPS_PROXY="http://your-proxy-ip:port"
AUTOFIX_REPO_DIR="/path/to/repository"
AUTOFIX_HOST="127.0.0.1"
AUTOFIX_PORT="8765"
AUTOFIX_GITHUB_REPO="owner/repository"
AUTOFIX_LABEL="autofix"
AUTOFIX_CODEX_BIN="codex"
AUTOFIX_CODEX_SANDBOX="workspace-write"
AUTOFIX_CODEX_APPROVAL="on-request"
AUTOFIX_CODEX_TIMEOUT="7200"
AUTOFIX_GIT_AUTHOR_NAME="Autofix"
AUTOFIX_GIT_AUTHOR_EMAIL="autofix@example.com"
```

Optional:

```bash
AUTOFIX_PROMPT_PATH="codex-prompt.md"
AUTOFIX_LOG_DIR="/path/to/repository/chore/autofix/logs"
AUTOFIX_SESSION_CSV="/path/to/repository/chore/autofix/logs/autofix-sessions.csv"
```

## Run Manually

```bash
python3 listener.py --host 127.0.0.1 --port 8765
```

Health check:

```bash
curl http://127.0.0.1:8765/health
```

Format and follow the newest autofix Codex log:

```bash
python3 tail_logs.py
```

Read a specific log without following:

```bash
python3 tail_logs.py logs/20260609T070524Z-issue-54-1b2c662a6f30.log --no-follow
```

Manual issue trigger:

```bash
payload='{"action":"opened","issue_number":38,"repository_full_name":"owner/repository"}'
signature="$(AUTOFIX_WEBHOOK_SECRET="$AUTOFIX_WEBHOOK_SECRET" PAYLOAD="$payload" python3 - <<'PY'
import hashlib
import hmac
import os

secret = os.environ["AUTOFIX_WEBHOOK_SECRET"].encode()
payload = os.environ["PAYLOAD"].encode()
print("sha256=" + hmac.new(secret, payload, hashlib.sha256).hexdigest())
PY
)"
curl -X POST http://127.0.0.1:8765/autofix/github/issues \
  -H "X-Hub-Signature-256: $signature" \
  -H "Content-Type: application/json" \
  -d "$payload"
```

## systemd Service

Installation script will automatically employ systemd service at `/etc/systemd/system/autofix.service`:

```ini
[Unit]
Description=Autofix Listen
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=/path/to/repository
EnvironmentFile=/path/to/repository/chore/autofix/.env
ExecStart=/usr/bin/python3 /path/to/repository/chore/autofix/listener.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

## Nginx Reverse Proxy

Expose only the webhook path and keep the backend bound to `127.0.0.1`:

```nginx
location /autofix/github/issues {
    proxy_pass http://127.0.0.1:8765/autofix/github/issues;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

## GitHub Repository Webhook

Use a GitHub Repository Webhook as the only automatic issue trigger.

Why this is preferable:

- It does not consume Actions minutes.
- It starts faster because no runner has to be scheduled.
- It keeps "issue received" and "autofix started" as a direct server-side integration.

Configure it in GitHub:

1. Open repository settings.
2. Go to `Webhooks`.
3. Add a webhook.
4. Set `Payload URL` to the public URL mapped to `/autofix/github/issues`.
5. Set `Content type` to `application/json`.
6. Set `Secret` to the same value as `AUTOFIX_WEBHOOK_SECRET`.
7. Select `Let me select individual events`.
8. Enable `Issues`, `Issue comments`, `Pull request reviews`, and `Pull request review comments`.
9. Save the webhook.

The listener verifies `X-Hub-Signature-256` using `AUTOFIX_WEBHOOK_SECRET`. Requests without a valid signature return `401` and do not start Codex.

GitHub sends a `ping` event when the webhook is created or tested. The listener returns `200` with a `pong` response for that event and does not start Codex.

`application/json` is recommended. The listener also accepts GitHub's `application/x-www-form-urlencoded` format when the JSON payload is sent in the `payload` form field.

Autofix starts only for these issue events:

- `opened`: every newly created issue.
- `labeled`: existing issues only when the added label matches `AUTOFIX_LABEL` (`autofix` by default).

Autofix resumes an existing Codex session for these PR feedback events when a matching session is recorded in `AUTOFIX_SESSION_CSV`:

- `issue_comment.created` on a pull request.
- `pull_request_review.submitted` with `changes_requested` or `commented`.
- `pull_request_review_comment.created`.

Other issue changes return `202` with an ignored reason and do not start Codex.

## Operational Notes

- The webhook accepts one active Codex job at a time and returns `409` when another job is running.
- Job logs are written under `/path/to/repository/chore/autofix/logs/` by default.
- Do not commit generated logs.
- The prompt requires agents to write summary files under `chore/autofix/logs/`, but those files are runtime artifacts and must remain untracked.
- Agents must inspect `git status --short --untracked-files=all` before committing and must not use `git add -f` to force ignored `.env`, `logs/`, `.codex/`, cache, or build output files into git.
- Use human review for every generated PR. The automation must not merge PRs.
- Keep webhook secrets out of git and rotate them if they are exposed.
