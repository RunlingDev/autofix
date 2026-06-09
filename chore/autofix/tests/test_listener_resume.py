import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


AUTOFIX_DIR = Path(__file__).resolve().parents[1]
if str(AUTOFIX_DIR) not in sys.path:
    sys.path.insert(0, str(AUTOFIX_DIR))

import listener  # noqa: E402


class ListenerResumeTests(unittest.TestCase):
    def test_codex_resume_command_uses_exec_resume_stdin(self) -> None:
        repo_dir = Path("/work/repo")

        with patch.dict(
            listener.os.environ,
            {
                "AUTOFIX_CODEX_BIN": "codex-test",
                "AUTOFIX_CODEX_APPROVAL": "never",
                "AUTOFIX_CODEX_SANDBOX": "read-only",
            },
            clear=False,
        ):
            command = listener.codex_resume_command("session-123", repo_dir)

        self.assertEqual(
            command,
            [
                "codex-test",
                "-c",
                'approvals_reviewer="auto_review"',
                "-a",
                "never",
                "exec",
                "--cd",
                "/work/repo",
                "--sandbox",
                "read-only",
                "--json",
                "resume",
                "session-123",
                "-",
            ],
        )

    def test_run_codex_resume_job_writes_prompt_to_stdin(self) -> None:
        job_id = "job123"
        prompt = "Please handle PR feedback"
        pr_context = {
            "pr_number": 1,
            "repository": "RunlingDev/autofix",
        }
        listener.JOBS[job_id] = {"id": job_id, "status": "queued"}
        listener.ACTIVE_JOB = {"id": job_id}

        def fake_run(*args, **kwargs):
            self.assertEqual(kwargs["input"], prompt)
            self.assertNotIn(prompt, args[0])
            self.assertEqual(args[0][-1], "-")
            return subprocess.CompletedProcess(args[0], 0)

        with tempfile.TemporaryDirectory() as temp_dir:
            repo_dir = Path(temp_dir) / "repo"
            log_dir = Path(temp_dir) / "logs"
            repo_dir.mkdir()
            with patch.object(listener.subprocess, "run", side_effect=fake_run):
                listener.run_codex_resume_job(job_id, pr_context, prompt, repo_dir, log_dir, "session-123")

            self.assertEqual(listener.JOBS[job_id]["status"], "completed")
            self.assertEqual(listener.JOBS[job_id]["returncode"], 0)
            self.assertIsNone(listener.ACTIVE_JOB)
            log_path = Path(listener.JOBS[job_id]["log_path"])
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("codex", log_text)
            self.assertNotIn(prompt, log_text)

        listener.JOBS.pop(job_id, None)


if __name__ == "__main__":
    unittest.main()
