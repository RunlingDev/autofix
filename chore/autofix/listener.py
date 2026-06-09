#!/usr/bin/env python3
"""Webhook listener that starts one Codex autofix session per GitHub issue event."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs


BASE_DIR = Path(__file__).resolve().parent
REPO_DIR = BASE_DIR.parents[1]
DEFAULT_ENV_FILE = BASE_DIR / ".env"
DEFAULT_PROMPT = BASE_DIR / "codex-prompt.md"
DEFAULT_LOG_DIR = BASE_DIR / "logs"
DEFAULT_SESSION_CSV = DEFAULT_LOG_DIR / "autofix-sessions.csv"

JOB_LOCK = threading.Lock()
ACTIVE_JOB: dict[str, Any] | None = None
JOBS: dict[str, dict[str, Any]] = {}
SESSION_ID_KEYS = {"thread_id", "session_id", "conversation_id"}
SESSION_CSV_FIELDS = [
    "issue_number",
    "pr_number",
    "repository",
    "session_id",
    "resume_command",
    "job_id",
    "log_path",
    "metadata_path",
    "updated_at",
]


def parse_env_line(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    key, value = stripped.split("=", 1)
    key = key.strip()
    value = value.strip()
    if not key:
        return None
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        value = value[1:-1]
    return key, value


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        parsed = parse_env_line(line)
        if parsed:
            key, value = parsed
            os.environ.setdefault(key, value)


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


def resolve_path(value: str | None, default: Path, base: Path = BASE_DIR) -> Path:
    if not value:
        return default.resolve()
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    return path.resolve()


def resolve_log_dir() -> Path:
    return resolve_path(env("AUTOFIX_LOG_DIR"), DEFAULT_LOG_DIR)


def resolve_session_csv(log_dir: Path) -> Path:
    return resolve_path(env("AUTOFIX_SESSION_CSV"), DEFAULT_SESSION_CSV, BASE_DIR)


def required_secret() -> str:
    secret = env("AUTOFIX_WEBHOOK_SECRET")
    if not secret:
        raise RuntimeError("AUTOFIX_WEBHOOK_SECRET is required")
    return secret


def json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def verify_github_signature(handler: BaseHTTPRequestHandler, body: bytes) -> bool:
    provided = handler.headers.get("X-Hub-Signature-256", "")
    if not provided.startswith("sha256="):
        return False
    expected_digest = hmac.new(required_secret().encode("utf-8"), body, hashlib.sha256).hexdigest()
    return secrets.compare_digest(provided, f"sha256={expected_digest}")


def read_body(handler: BaseHTTPRequestHandler) -> bytes:
    length = int(handler.headers.get("Content-Length", "0"))
    if length <= 0:
        return b""
    return handler.rfile.read(length)


def parse_json_body(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    return json.loads(body.decode("utf-8"))


def parse_webhook_payload(body: bytes, content_type: str) -> dict[str, Any]:
    if "application/x-www-form-urlencoded" in content_type:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True)
        values = parsed.get("payload")
        if not values:
            raise ValueError("missing form payload")
        return json.loads(values[0])
    return parse_json_body(body)


def labels_from_issue(issue: dict[str, Any]) -> list[str]:
    labels = issue.get("labels") or []
    result = []
    for item in labels:
        if isinstance(item, dict) and item.get("name"):
            result.append(str(item["name"]))
        elif isinstance(item, str):
            result.append(item)
    return result


def normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    issue = payload.get("issue") or {}
    label = payload.get("label") or {}
    repository = payload.get("repository") or {}
    number = payload.get("issue_number") or issue.get("number")
    repo_full_name = payload.get("repository_full_name") or repository.get("full_name") or env("AUTOFIX_GITHUB_REPO")
    if not number:
        raise ValueError("missing issue number")
    return {
        "action": payload.get("action") or "opened",
        "event": payload.get("event") or "issues",
        "issue_number": int(number),
        "issue_title": issue.get("title") or payload.get("issue_title") or "",
        "issue_body": issue.get("body") or payload.get("issue_body") or "",
        "issue_url": issue.get("html_url") or payload.get("issue_url") or "",
        "labels": labels_from_issue(issue) or payload.get("labels") or [],
        "trigger_label": label.get("name") or "",
        "repository": repo_full_name,
        "sender": (payload.get("sender") or {}).get("login") or payload.get("sender") or "",
    }


def normalize_pr_payload(payload: dict[str, Any], event: str) -> dict[str, Any]:
    issue = payload.get("issue") or {}
    pull_request = payload.get("pull_request") or {}
    review = payload.get("review") or {}
    comment = payload.get("comment") or {}
    repository = payload.get("repository") or {}
    pr_number = pull_request.get("number") or issue.get("number")
    repo_full_name = repository.get("full_name") or env("AUTOFIX_GITHUB_REPO")
    if not pr_number:
        raise ValueError("missing pull request number")
    return {
        "event": event,
        "action": payload.get("action") or "",
        "repository": repo_full_name,
        "pr_number": int(pr_number),
        "pr_title": pull_request.get("title") or issue.get("title") or "",
        "pr_body": pull_request.get("body") or "",
        "pr_url": pull_request.get("html_url") or issue.get("html_url") or "",
        "review_state": review.get("state") or "",
        "review_body": review.get("body") or "",
        "comment_body": comment.get("body") or "",
        "comment_url": comment.get("html_url") or review.get("html_url") or "",
        "sender": (payload.get("sender") or {}).get("login") or "",
    }


def autofix_label() -> str:
    return (env("AUTOFIX_LABEL", "autofix") or "autofix").strip().lower()


def should_process_issue(issue_context: dict[str, Any]) -> tuple[bool, str]:
    action = issue_context["action"]
    if action == "opened":
        return True, "new issue"
    if action == "labeled" and issue_context.get("trigger_label", "").strip().lower() == autofix_label():
        return True, "autofix label"
    return False, "ignored issue action or label"


def should_resume_pr_event(pr_context: dict[str, Any]) -> tuple[bool, str]:
    event = pr_context["event"]
    action = pr_context["action"]
    sender = pr_context.get("sender", "")
    if sender.endswith("[bot]"):
        return False, "ignored bot feedback"
    if event == "issue_comment" and action == "created":
        return True, "pull request comment"
    if event == "pull_request_review" and action == "submitted":
        if pr_context.get("review_state", "").lower() in {"changes_requested", "commented"}:
            return True, "pull request review"
    if event == "pull_request_review_comment" and action == "created":
        return True, "pull request review comment"
    return False, "ignored pull request event"


def build_prompt(issue_context: dict[str, Any], prompt_path: Path, log_dir: Path) -> str:
    base_prompt = prompt_path.read_text(encoding="utf-8")
    context = json.dumps(issue_context, ensure_ascii=False, indent=2)
    return (
        f"{base_prompt}\n\n"
        "## Current Issue Context\n\n"
        f"```json\n{context}\n```\n\n"
        "## Runtime Paths\n\n"
        f"- Repository root: `{REPO_DIR}`\n"
        f"- Autofix directory: `{BASE_DIR}`\n"
        f"- Summary documents directory: `{log_dir}`\n\n"
        "Resolve this issue now. Use the issue number above for branch naming, commit messages, and PR linking.\n"
        "The listener records the Codex thread id from this run so humans can resume the session later if needed.\n"
    )


def build_resume_prompt(pr_context: dict[str, Any], log_dir: Path) -> str:
    context = json.dumps(pr_context, ensure_ascii=False, indent=2)
    return (
        "A pull request bound to this autofix session received new feedback.\n\n"
        "Inspect the latest PR comments/reviews, implement the requested changes, verify the result, commit, push, and update the existing PR.\n"
        "Keep following AGENT.md and chore/autofix/codex-prompt.md, including commit hygiene and runtime-log rules.\n\n"
        "## Current Pull Request Feedback Context\n\n"
        f"```json\n{context}\n```\n\n"
        "## Runtime Paths\n\n"
        f"- Repository root: `{REPO_DIR}`\n"
        f"- Autofix directory: `{BASE_DIR}`\n"
        f"- Summary documents directory: `{log_dir}`\n"
    )


def codex_environment() -> dict[str, str]:
    command_env = os.environ.copy()
    for proxy_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        command_env.pop(proxy_key, None)
    git_author_name = env("AUTOFIX_GIT_AUTHOR_NAME", "Autofix")
    git_author_email = env("AUTOFIX_GIT_AUTHOR_EMAIL", "autofix@example.com")
    if git_author_name:
        command_env.setdefault("GIT_AUTHOR_NAME", git_author_name)
        command_env.setdefault("GIT_COMMITTER_NAME", git_author_name)
    if git_author_email:
        command_env.setdefault("GIT_AUTHOR_EMAIL", git_author_email)
        command_env.setdefault("GIT_COMMITTER_EMAIL", git_author_email)
    return command_env


def codex_command(repo_dir: Path) -> list[str]:
    codex_bin = env("AUTOFIX_CODEX_BIN", "codex") or "codex"
    sandbox = env("AUTOFIX_CODEX_SANDBOX", "workspace-write") or "workspace-write"
    approval = env("AUTOFIX_CODEX_APPROVAL", "on-request") or "on-request"
    return [
        codex_bin,
        "-c",
        'approvals_reviewer="auto_review"',
        "-a",
        approval,
        "exec",
        "--cd",
        str(repo_dir),
        "--sandbox",
        sandbox,
        "--json",
        "-",
    ]


def codex_resume_command(session_id: str, repo_dir: Path) -> list[str]:
    codex_bin = env("AUTOFIX_CODEX_BIN", "codex") or "codex"
    sandbox = env("AUTOFIX_CODEX_SANDBOX", "workspace-write") or "workspace-write"
    approval = env("AUTOFIX_CODEX_APPROVAL", "on-request") or "on-request"
    return [
        codex_bin,
        "-c",
        'approvals_reviewer="auto_review"',
        "-a",
        approval,
        "exec",
        "--cd",
        str(repo_dir),
        "--sandbox",
        sandbox,
        "--json",
        "resume",
        session_id,
        "-",
    ]


def find_session_id(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in SESSION_ID_KEYS:
            found = value.get(key)
            if isinstance(found, str) and found:
                return found
        for item in value.values():
            found = find_session_id(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = find_session_id(item)
            if found:
                return found
    return None


def extract_codex_session_id(log_path: Path) -> str | None:
    if not log_path.exists():
        return None
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        found = find_session_id(event)
        if found:
            return found
    return None


def write_job_metadata(job: dict[str, Any], metadata_path: Path) -> None:
    metadata_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")


def read_session_rows(csv_path: Path) -> list[dict[str, str]]:
    if not csv_path.exists():
        return []
    with csv_path.open("r", encoding="utf-8", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def write_session_rows(csv_path: Path, rows: list[dict[str, str]]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=SESSION_CSV_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in SESSION_CSV_FIELDS})


def upsert_session_row(csv_path: Path, values: dict[str, Any]) -> None:
    rows = read_session_rows(csv_path)
    issue_number = str(values.get("issue_number") or "")
    pr_number = str(values.get("pr_number") or "")
    session_id = str(values.get("session_id") or "")
    matched = False
    for row in rows:
        same_issue = issue_number and row.get("issue_number") == issue_number
        same_pr = pr_number and row.get("pr_number") == pr_number
        same_session = session_id and row.get("session_id") == session_id
        if same_issue or same_pr or same_session:
            row.update({key: str(value) for key, value in values.items() if value not in {None, ""}})
            matched = True
            break
    if not matched:
        rows.append({key: str(value) for key, value in values.items() if value not in {None, ""}})
    write_session_rows(csv_path, rows)


def find_session_for_pr(csv_path: Path, pr_number: int, issue_number: int | None = None) -> dict[str, str] | None:
    rows = read_session_rows(csv_path)
    for row in reversed(rows):
        if row.get("pr_number") == str(pr_number) and row.get("session_id"):
            return row
    if issue_number is not None:
        for row in reversed(rows):
            if row.get("issue_number") == str(issue_number) and row.get("session_id"):
                return row
    return None


def extract_issue_number(text: str) -> int | None:
    patterns = [
        r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)",
        r"#(\d+)",
    ]
    for pattern in patterns:
        found = re.search(pattern, text or "", re.IGNORECASE)
        if found:
            return int(found.group(1))
    return None


def fetch_pr_body(repository: str, pr_number: int, repo_dir: Path) -> str:
    command = ["gh", "pr", "view", str(pr_number), "--repo", repository, "--json", "body", "--jq", ".body"]
    completed = subprocess.run(
        command,
        text=True,
        cwd=repo_dir,
        env=codex_environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def run_codex_job(job_id: str, issue_context: dict[str, Any], prompt: str, repo_dir: Path, log_dir: Path) -> None:
    started_at = dt.datetime.now(dt.UTC)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{started_at:%Y%m%dT%H%M%SZ}-issue-{issue_context['issue_number']}-{job_id}.log"
    metadata_path = log_path.with_suffix(".json")
    job = JOBS[job_id]
    job.update(
        {
            "status": "running",
            "started_at": started_at.isoformat(),
            "log_path": str(log_path),
            "metadata_path": str(metadata_path),
        }
    )
    write_job_metadata(job, metadata_path)
    command = codex_command(repo_dir)
    timeout = int(env("AUTOFIX_CODEX_TIMEOUT", "7200") or "7200")
    try:
        with log_path.open("w", encoding="utf-8") as log_file:
            log_file.write(f"Command: {' '.join(command)}\n\n")
            log_file.flush()
            completed = subprocess.run(
                command,
                input=prompt,
                text=True,
                cwd=repo_dir,
                env=codex_environment(),
                stdout=log_file,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
        session_id = extract_codex_session_id(log_path)
        if session_id:
            job["codex_session_id"] = session_id
            job["resume_command"] = f"codex resume {session_id}"
            upsert_session_row(
                resolve_session_csv(log_dir),
                {
                    "issue_number": issue_context["issue_number"],
                    "repository": issue_context["repository"],
                    "session_id": session_id,
                    "resume_command": job["resume_command"],
                    "job_id": job_id,
                    "log_path": log_path,
                    "metadata_path": metadata_path,
                    "updated_at": dt.datetime.now(dt.UTC).isoformat(),
                },
            )
        job["status"] = "completed" if completed.returncode == 0 else "failed"
        job["returncode"] = completed.returncode
    except subprocess.TimeoutExpired:
        job["status"] = "timeout"
        job["returncode"] = None
    except Exception as exc:  # noqa: BLE001 - the webhook must record unexpected launcher failures.
        job["status"] = "launcher_error"
        job["error"] = str(exc)
    finally:
        job["finished_at"] = dt.datetime.now(dt.UTC).isoformat()
        write_job_metadata(job, metadata_path)
        global ACTIVE_JOB
        with JOB_LOCK:
            ACTIVE_JOB = None


def run_codex_resume_job(job_id: str, pr_context: dict[str, Any], prompt: str, repo_dir: Path, log_dir: Path, session_id: str) -> None:
    started_at = dt.datetime.now(dt.UTC)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{started_at:%Y%m%dT%H%M%SZ}-pr-{pr_context['pr_number']}-resume-{job_id}.log"
    metadata_path = log_path.with_suffix(".json")
    job = JOBS[job_id]
    job.update(
        {
            "status": "running",
            "started_at": started_at.isoformat(),
            "log_path": str(log_path),
            "metadata_path": str(metadata_path),
            "resume_command": f"codex resume {session_id}",
        }
    )
    write_job_metadata(job, metadata_path)
    command = codex_resume_command(session_id, repo_dir)
    timeout = int(env("AUTOFIX_CODEX_TIMEOUT", "7200") or "7200")
    try:
        with log_path.open("w", encoding="utf-8") as log_file:
            log_file.write(f"Command: {' '.join(command)}\n\n")
            log_file.flush()
            completed = subprocess.run(
                command,
                input=prompt,
                text=True,
                cwd=repo_dir,
                env=codex_environment(),
                stdout=log_file,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
        job["status"] = "completed" if completed.returncode == 0 else "failed"
        job["returncode"] = completed.returncode
    except subprocess.TimeoutExpired:
        job["status"] = "timeout"
        job["returncode"] = None
    except Exception as exc:  # noqa: BLE001 - the webhook must record unexpected launcher failures.
        job["status"] = "launcher_error"
        job["error"] = str(exc)
    finally:
        job["finished_at"] = dt.datetime.now(dt.UTC).isoformat()
        write_job_metadata(job, metadata_path)
        global ACTIVE_JOB
        with JOB_LOCK:
            ACTIVE_JOB = None


def start_job(issue_context: dict[str, Any]) -> dict[str, Any]:
    global ACTIVE_JOB
    repo_dir = resolve_path(env("AUTOFIX_REPO_DIR"), REPO_DIR, REPO_DIR)
    prompt_path = resolve_path(env("AUTOFIX_PROMPT_PATH"), DEFAULT_PROMPT)
    log_dir = resolve_log_dir()
    prompt = build_prompt(issue_context, prompt_path, log_dir)
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "status": "queued",
        "issue_number": issue_context["issue_number"],
        "repository": issue_context["repository"],
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
    }
    with JOB_LOCK:
        if ACTIVE_JOB:
            raise RuntimeError(f"another job is active: {ACTIVE_JOB['id']}")
        ACTIVE_JOB = job
        JOBS[job_id] = job
    thread = threading.Thread(target=run_codex_job, args=(job_id, issue_context, prompt, repo_dir, log_dir), daemon=True)
    thread.start()
    return job


def resume_pr_job(pr_context: dict[str, Any]) -> dict[str, Any]:
    global ACTIVE_JOB
    repo_dir = resolve_path(env("AUTOFIX_REPO_DIR"), REPO_DIR, REPO_DIR)
    log_dir = resolve_log_dir()
    csv_path = resolve_session_csv(log_dir)
    issue_number = extract_issue_number(pr_context.get("pr_body", ""))
    if issue_number is None:
        pr_body = fetch_pr_body(pr_context["repository"], pr_context["pr_number"], repo_dir)
        issue_number = extract_issue_number(pr_body)
    session_row = find_session_for_pr(csv_path, pr_context["pr_number"], issue_number)
    if not session_row:
        raise RuntimeError(f"no recorded Codex session for PR #{pr_context['pr_number']}")
    upsert_session_row(
        csv_path,
        {
            "issue_number": issue_number or session_row.get("issue_number", ""),
            "pr_number": pr_context["pr_number"],
            "repository": pr_context["repository"],
            "session_id": session_row["session_id"],
            "resume_command": f"codex resume {session_row['session_id']}",
            "updated_at": dt.datetime.now(dt.UTC).isoformat(),
        },
    )
    prompt = build_resume_prompt(pr_context, log_dir)
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "status": "queued",
        "issue_number": issue_number or session_row.get("issue_number", ""),
        "pr_number": pr_context["pr_number"],
        "repository": pr_context["repository"],
        "codex_session_id": session_row["session_id"],
        "created_at": dt.datetime.now(dt.UTC).isoformat(),
    }
    with JOB_LOCK:
        if ACTIVE_JOB:
            raise RuntimeError(f"another job is active: {ACTIVE_JOB['id']}")
        ACTIVE_JOB = job
        JOBS[job_id] = job
    thread = threading.Thread(target=run_codex_resume_job, args=(job_id, pr_context, prompt, repo_dir, log_dir, session_row["session_id"]), daemon=True)
    thread.start()
    return job


class AutofixHandler(BaseHTTPRequestHandler):
    server_version = "Autofix/1.0"

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler uses this naming convention.
        if self.path == "/health":
            json_response(self, 200, {"ok": True, "active_job": ACTIVE_JOB})
            return
        if self.path.startswith("/jobs/"):
            job_id = self.path.rsplit("/", 1)[-1]
            job = JOBS.get(job_id)
            json_response(self, 200 if job else 404, job or {"error": "job not found"})
            return
        json_response(self, 404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler uses this naming convention.
        if self.path != "/autofix/github/issues":
            json_response(self, 404, {"error": "not found"})
            return
        body = read_body(self)
        if not verify_github_signature(self, body):
            json_response(self, 401, {"error": "invalid webhook signature"})
            return
        try:
            event = self.headers.get("X-GitHub-Event", "")
            delivery = self.headers.get("X-GitHub-Delivery", "")
            payload = parse_webhook_payload(body, self.headers.get("Content-Type", ""))
            if event == "ping":
                json_response(self, 200, {"accepted": False, "event": "ping", "delivery": delivery, "message": "pong"})
                return
            if event in {"issue_comment", "pull_request_review", "pull_request_review_comment"}:
                if event == "issue_comment" and not (payload.get("issue") or {}).get("pull_request"):
                    json_response(self, 202, {"accepted": False, "event": event, "delivery": delivery, "reason": "ignored non-PR issue comment"})
                    return
                pr_context = normalize_pr_payload(payload, event)
                pr_context["delivery"] = delivery
                should_resume, reason = should_resume_pr_event(pr_context)
                if not should_resume:
                    json_response(
                        self,
                        202,
                        {
                            "accepted": False,
                            "reason": reason,
                            "event": event,
                            "action": pr_context["action"],
                        },
                    )
                    return
                job = resume_pr_job(pr_context)
                json_response(self, 202, {"accepted": True, "job": job, "reason": reason})
                return
            if event and event != "issues":
                json_response(self, 202, {"accepted": False, "event": event, "delivery": delivery, "reason": "ignored event"})
                return
            issue_context = normalize_payload(payload)
            issue_context["event"] = event or issue_context["event"]
            issue_context["delivery"] = delivery
            should_process, reason = should_process_issue(issue_context)
            if not should_process:
                json_response(
                    self,
                    202,
                    {
                        "accepted": False,
                        "reason": reason,
                        "action": issue_context["action"],
                        "trigger_label": issue_context.get("trigger_label", ""),
                    },
                )
                return
            job = start_job(issue_context)
        except RuntimeError as exc:
            json_response(self, 409, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 - return a useful webhook error for malformed payloads.
            json_response(self, 400, {"error": str(exc)})
            return
        json_response(self, 202, {"accepted": True, "job": job})

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"{dt.datetime.now(dt.UTC).isoformat()} {self.client_address[0]} {fmt % args}", flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Codex autofix webhook listener")
    parser.add_argument("--env-file", default=env("AUTOFIX_ENV_FILE", str(DEFAULT_ENV_FILE)))
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    load_env_file(resolve_path(args.env_file, DEFAULT_ENV_FILE, BASE_DIR))
    host = args.host or env("AUTOFIX_HOST", "127.0.0.1") or "127.0.0.1"
    port = args.port or int(env("AUTOFIX_PORT", "8765") or "8765")
    required_secret()
    server = ThreadingHTTPServer((host, port), AutofixHandler)
    print(f"autofix webhook listening on http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
