#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
REPO_DIR="$(CDPATH= cd -- "${SCRIPT_DIR}/../.." && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env"
SERVICE_NAME="autofix.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "install.sh must be run as root because it writes systemd service files." >&2
    exit 1
  fi
}

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing prerequisite command: $1" >&2
    exit 1
  fi
}

require_docker_compose() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    return 0
  fi
  if command -v docker-compose >/dev/null 2>&1; then
    return 0
  fi
  echo "Missing prerequisite command: docker compose or docker-compose" >&2
  exit 1
}

load_env() {
  if [ ! -f "$ENV_FILE" ]; then
    echo "Missing env file: $ENV_FILE" >&2
    echo "Copy ${SCRIPT_DIR}/.env.example to ${SCRIPT_DIR}/.env and fill AUTOFIX_WEBHOOK_SECRET first." >&2
    exit 1
  fi
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
  if [ -z "${AUTOFIX_WEBHOOK_SECRET:-}" ]; then
    echo "AUTOFIX_WEBHOOK_SECRET is required in $ENV_FILE" >&2
    exit 1
  fi
}

write_codex_rules() {
  local rules_dir="${REPO_DIR}/.codex/execpolicy"
  local rules_file="${rules_dir}/autofix.rules"
  mkdir -p "$rules_dir"
  cat > "$rules_file" <<'EOF'
prefix_rule(pattern=["git", "fetch"], decision="allow")
prefix_rule(pattern=["git", "pull"], decision="allow")
prefix_rule(pattern=["git", "push"], decision="allow")
prefix_rule(pattern=["git", "commit"], decision="allow")
prefix_rule(pattern=["git", "status"], decision="allow")
prefix_rule(pattern=["git", "log"], decision="allow")
prefix_rule(pattern=["git", "merge"], decision="allow")
prefix_rule(pattern=["git", "stash"], decision="allow")
prefix_rule(pattern=["git", "checkout"], decision="allow")
prefix_rule(pattern=["git", "diff"], decision="allow")
prefix_rule(pattern=["git", "add"], decision="allow")
prefix_rule(pattern=["gh", "repo"], decision="allow")
prefix_rule(pattern=["gh", "issue"], decision="allow")
prefix_rule(pattern=["gh", "pr"], decision="allow")
prefix_rule(pattern=["gh", "run"], decision="allow")
prefix_rule(pattern=["gh", "workflow"], decision="allow")
prefix_rule(pattern=["gh", "search"], decision="allow")
prefix_rule(pattern=["gh", "api"], decision="allow")
prefix_rule(pattern=["npm", "ci"], decision="allow")
prefix_rule(pattern=["npm", "install"], decision="allow")
prefix_rule(pattern=["npm", "run"], decision="allow")
prefix_rule(pattern=["npm", "test"], decision="allow")
prefix_rule(pattern=["docker", "compose"], decision="allow")
prefix_rule(pattern=["docker-compose"], decision="allow")
EOF
  if [ -n "${HTTPS_PROXY:-}" ]; then
    cat >> "$rules_file" <<EOF
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=\"${HTTPS_PROXY}\" git fetch"], decision="allow")
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=\"${HTTPS_PROXY}\" git pull"], decision="allow")
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=\"${HTTPS_PROXY}\" git push"], decision="allow")
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=\"${HTTPS_PROXY}\" gh"], decision="allow")
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=${HTTPS_PROXY} git fetch"], decision="allow")
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=${HTTPS_PROXY} git pull"], decision="allow")
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=${HTTPS_PROXY} git push"], decision="allow")
prefix_rule(pattern=["/bin/bash", "-lc", "HTTPS_PROXY=${HTTPS_PROXY} gh"], decision="allow")
EOF
  fi
  echo "Wrote Codex rules: $rules_file"
}

write_systemd_service() {
  local python_bin
  python_bin="$(command -v python3)"
  cat > "$SERVICE_PATH" <<EOF
[Unit]
Description=Autofix Listen
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=${REPO_DIR}
EnvironmentFile=${ENV_FILE}
ExecStart=${python_bin} ${SCRIPT_DIR}/listener.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  echo "Wrote systemd service: $SERVICE_PATH"
}

wait_for_listener() {
  local host="127.0.0.1"
  local port="${AUTOFIX_PORT:-8765}"
  local url="http://${host}:${port}/health"
  local max_wait="${AUTOFIX_INSTALL_WAIT_SECONDS:-30}"
  local waited=0
  echo "Waiting for autofix listener at $url ..."
  while [ "$waited" -lt "$max_wait" ]; do
    if curl -fsS --max-time 2 "$url" >/dev/null 2>&1; then
      echo "Autofix listener is ready."
      return 0
    fi
    sleep 1
    waited=$((waited + 1))
  done
  echo "Autofix listener did not become ready within ${max_wait}s." >&2
  systemctl status "$SERVICE_NAME" --no-pager >&2 || true
  exit 1
}

verify_endpoint_without_token() {
  local host="127.0.0.1"
  local port="${AUTOFIX_PORT:-8765}"
  local url="http://${host}:${port}/autofix/github/issues"
  local body_file
  body_file="$(mktemp)"
  local payload
  payload="$(printf '{"action":"opened","issue_number":0,"repository_full_name":"%s"}' "${AUTOFIX_GITHUB_REPO:-}")"
  local status_code
  set +e
  status_code="$(curl -sS -o "$body_file" -w "%{http_code}" -X POST "$url" \
    -H "Content-Type: application/json" \
    -d "$payload")"
  local curl_code=$?
  set -e
  if [ "$curl_code" -ne 0 ]; then
    echo "curl verification failed to connect to $url" >&2
    cat "$body_file" >&2 || true
    rm -f "$body_file"
    exit 1
  fi
  if [ "$status_code" != "401" ]; then
    echo "Expected unauthenticated webhook check to return 401, got $status_code" >&2
    cat "$body_file" >&2 || true
    rm -f "$body_file"
    exit 1
  fi
  rm -f "$body_file"
  echo "Unauthenticated curl check returned 401 as expected."
}

main() {
  require_root
  require_command python3
  require_command codex
  require_command gh
  require_command git
  require_command curl
  require_command systemctl
  require_docker_compose
  load_env
  write_codex_rules
  write_systemd_service
  systemctl daemon-reload
  systemctl enable "$SERVICE_NAME"
  systemctl restart "$SERVICE_NAME"
  wait_for_listener
  verify_endpoint_without_token
  echo "Autofix listener installed and running."
}

main "$@"
