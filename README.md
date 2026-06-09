# Autofix

Autofix is a small webhook runner for issue-driven Codex automation. Place this source folder inside a target repository, configure the environment file, install the systemd service, and GitHub issue events can start Codex jobs that create implementation branches and pull requests.

## What It Does

- Receives GitHub repository webhook events at `/autofix/github/issues`.
- Starts one unattended `codex exec` job for a new issue or an issue labeled `autofix`.
- Records Codex JSONL logs and session metadata under `chore/autofix/logs/`.
- Resumes the recorded Codex session when PR comments or review feedback arrive.
- Keeps secrets, logs, generated Codex rules, and runtime files out of Git.

## Repository Layout

```text
chore/autofix/
  .env.example
  DEPLOYMENT.md
  codex-prompt.md
  install.sh
  listener.py
  tail_logs.py
```

## Requirements

- Linux host with `systemd`.
- Python 3.11 or newer.
- `codex` CLI installed and authenticated for the automation user.
- `gh` CLI installed and authenticated with access to the target GitHub repository.
- `git`, `curl`, and Docker Compose through `docker compose` or `docker-compose`.
- A GitHub repository webhook secret.
- Optional: `HTTPS_PROXY` for GitHub network operations.

## Installation

Use Autofix by placing this source folder inside the repository you want it to operate on. The expected path is:

```text
<target-repository>/chore/autofix/
```

Then configure and install it from the target repository:

```bash
cp chore/autofix/.env.example chore/autofix/.env
$EDITOR chore/autofix/.env
sudo chmod +x chore/autofix/install.sh
sudo chore/autofix/install.sh
```

At minimum, set:

```bash
AUTOFIX_WEBHOOK_SECRET="replace-with-a-long-random-webhook-secret"
AUTOFIX_GITHUB_REPO="RunlingDev/autofix"
```

If Autofix is installed into another repository, replace `AUTOFIX_GITHUB_REPO` with that repository name, for example `owner/repository`.

The installer writes:

- `/etc/systemd/system/autofix.service`
- `.codex/execpolicy/autofix.rules` in the target repository

The service loads `chore/autofix/.env` and starts `chore/autofix/listener.py`.

## GitHub Webhook

Create a repository webhook in GitHub with:

- Payload URL: `https://<your-host>/autofix/github/issues`
- Content type: `application/json`
- Secret: the same value as `AUTOFIX_WEBHOOK_SECRET`
- Events: issues, issue comments, pull request reviews, and pull request review comments

Keep the listener bound to `127.0.0.1` and expose only the webhook path through a reverse proxy. See `chore/autofix/DEPLOYMENT.md` for an Nginx example and operational details.

## Operations

Check health:

```bash
curl http://127.0.0.1:8765/health
```

Follow the newest Codex job log:

```bash
python3 chore/autofix/tail_logs.py
```

Restart the service:

```bash
sudo systemctl restart autofix.service
```

View service logs:

```bash
journalctl -u autofix.service -f
```

## Security Notes

Do not commit `chore/autofix/.env`, runtime logs, `.codex/`, or local automation state. The `.gitignore` in this repository is configured to keep those files untracked.

The webhook verifies `X-Hub-Signature-256` using `AUTOFIX_WEBHOOK_SECRET`. Use a long random value and rotate it if it is exposed.

## License

MIT. See `LICENSE`.
