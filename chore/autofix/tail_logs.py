#!/usr/bin/env python3
"""Format and follow Codex JSONL logs produced by the autofix listener."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_LOG_DIR = BASE_DIR / "logs"


def find_latest_log(log_dir: Path) -> Path:
    logs = sorted(log_dir.glob("*.log"), key=lambda path: path.stat().st_mtime)
    if not logs:
        raise FileNotFoundError(f"no .log files found in {log_dir}")
    return logs[-1]


def truncate(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n... <truncated {len(text) - limit} chars>"


def indent(text: str, prefix: str = "  ") -> str:
    return "\n".join(prefix + line if line else prefix.rstrip() for line in text.splitlines())


def format_command_item(item: dict[str, Any], output_limit: int) -> str:
    status = item.get("status") or "unknown"
    command = item.get("command") or ""
    exit_code = item.get("exit_code")
    header = f"[cmd:{status}] {command}"
    if exit_code is not None:
        header += f" (exit {exit_code})"
    output = item.get("aggregated_output") or ""
    if output:
        return header + "\n" + indent(truncate(str(output).rstrip(), output_limit))
    return header


def format_file_change_item(item: dict[str, Any]) -> str:
    status = item.get("status") or "unknown"
    changes = item.get("changes") or []
    paths = []
    for change in changes:
        if isinstance(change, dict):
            path = change.get("path") or "unknown"
            kind = change.get("kind") or "change"
            paths.append(f"{kind}:{path}")
    suffix = ", ".join(paths) if paths else "no paths"
    return f"[files:{status}] {suffix}"


def format_todo_item(item: dict[str, Any]) -> str:
    entries = item.get("items") or []
    lines = ["[todo]"]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        marker = "x" if entry.get("completed") else " "
        lines.append(f"  [{marker}] {entry.get('text', '')}")
    return "\n".join(lines)


def format_item(item: dict[str, Any], output_limit: int) -> str:
    item_type = item.get("type")
    if item_type == "agent_message":
        return "[agent] " + str(item.get("text") or "")
    if item_type == "command_execution":
        return format_command_item(item, output_limit)
    if item_type == "file_change":
        return format_file_change_item(item)
    if item_type == "todo_list":
        return format_todo_item(item)
    return f"[item:{item_type or 'unknown'}] {json.dumps(item, ensure_ascii=False)}"


def format_event(event: dict[str, Any], output_limit: int) -> str:
    event_type = event.get("type")
    if event_type == "thread.started":
        return f"[thread] {event.get('thread_id', '')}"
    if event_type == "turn.started":
        return "[turn] started"
    if event_type == "turn.completed":
        usage = event.get("usage") or {}
        if usage:
            return "[turn] completed " + json.dumps(usage, ensure_ascii=False)
        return "[turn] completed"
    if event_type == "turn.failed":
        return "[turn] failed " + json.dumps(event.get("error") or {}, ensure_ascii=False)
    if event_type == "error":
        return "[error] " + str(event.get("message") or "")
    if event_type == "item.started":
        return "[start] " + format_item(event.get("item") or {}, output_limit)
    if event_type == "item.completed":
        return format_item(event.get("item") or {}, output_limit)
    if event_type == "item.updated":
        return "[update] " + format_item(event.get("item") or {}, output_limit)
    return f"[{event_type or 'event'}] {json.dumps(event, ensure_ascii=False)}"


def format_line(line: str, output_limit: int) -> str | None:
    stripped = line.rstrip("\n")
    if not stripped:
        return None
    if not stripped.startswith("{"):
        return "[log] " + stripped
    try:
        event = json.loads(stripped)
    except json.JSONDecodeError:
        return "[raw] " + stripped
    return format_event(event, output_limit)


def print_formatted(line: str, output_limit: int) -> None:
    formatted = format_line(line, output_limit)
    if formatted:
        print(formatted, flush=True)


def read_initial_lines(path: Path, from_start: bool, lines: int) -> list[str]:
    with path.open("r", encoding="utf-8", errors="replace") as log_file:
        if from_start:
            return log_file.readlines()
        return list(deque(log_file, maxlen=lines))


def follow_file(path: Path, output_limit: int, interval: float) -> None:
    with path.open("r", encoding="utf-8", errors="replace") as log_file:
        log_file.seek(0, 2)
        while True:
            line = log_file.readline()
            if line:
                print_formatted(line, output_limit)
                continue
            time.sleep(interval)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Format and follow autofix Codex logs.")
    parser.add_argument("logfile", nargs="?", help="Log file to read. Defaults to the newest .log file.")
    parser.add_argument("--log-dir", default=str(DEFAULT_LOG_DIR), help="Directory used when selecting the newest log.")
    parser.add_argument("--lines", type=int, default=80, help="Initial tail lines to print before following.")
    parser.add_argument("--from-start", action="store_true", help="Print the whole file before following.")
    parser.add_argument("--no-follow", action="store_true", help="Print initial content and exit.")
    parser.add_argument("--interval", type=float, default=1.0, help="Follow polling interval in seconds.")
    parser.add_argument("--output-limit", type=int, default=2000, help="Maximum command output chars per event. Use 0 for unlimited.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    path = Path(args.logfile).resolve() if args.logfile else find_latest_log(Path(args.log_dir).resolve())
    print(f"[logfile] {path}", flush=True)
    for line in read_initial_lines(path, args.from_start, args.lines):
        print_formatted(line, args.output_limit)
    if not args.no_follow:
        try:
            follow_file(path, args.output_limit, args.interval)
        except KeyboardInterrupt:
            print("\n[tail] stopped", file=sys.stderr)


if __name__ == "__main__":
    main()
