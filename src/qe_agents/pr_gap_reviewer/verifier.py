"""Verifier: checks drafted tests in plain Python, so the model never grades itself.

For each drafted test:
- run it at head: it must pass
- copy it into a clean checkout of the base commit and run it there: for new or
  changed behaviour it should fail. A test that passes on base too asserts too
  little about the change and is marked "weak".

Also guards the working tree: any non-test file the agent touched is restored.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .diff import classify_file, git

STATUS_VERIFIED = "verified"  # passes at head, fails at base
STATUS_WEAK = "weak"  # passes at head and at base
STATUS_FAILING = "failing"  # fails at head
STATUS_ERROR = "error"  # could not run


@dataclass
class Verification:
    path: str
    gap_hunk_id: str
    description: str
    status: str
    head_exit: int | None
    base_exit: int | None
    detail: str = ""


def _run(cmd: str, cwd: Path, timeout: int) -> tuple[int | None, str]:
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True,
                           timeout=timeout)
        return p.returncode, (p.stdout + p.stderr)[-1500:]
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout}s"


def guard_non_test_changes(repo: Path) -> list[str]:
    """Restore any tracked non-test file the agent modified; return their paths."""
    changed = git(repo, "diff", "--name-only").split()
    restored = [p for p in changed if classify_file(p) not in ("test",)]
    if restored:
        git(repo, "checkout", "--", *restored)
    return restored


def new_test_files(repo: Path) -> list[str]:
    untracked = git(repo, "ls-files", "--others", "--exclude-standard").split()
    modified = git(repo, "diff", "--name-only").split()
    return [p for p in untracked + modified if classify_file(p) == "test"]


def verify(repo: Path, base_sha: str, drafted: list[dict], *, setup_cmd: str = "",
           timeout: int = 300) -> list[Verification]:
    results: list[Verification] = []
    if not drafted:
        return results

    with tempfile.TemporaryDirectory(prefix="qe-base-") as tmp:
        base_dir = Path(tmp) / "base"
        git(repo, "worktree", "add", "--detach", str(base_dir), base_sha)
        try:
            if setup_cmd:
                _run(setup_cmd, base_dir, timeout)
            for d in drafted:
                path, cmd = d.get("path", ""), d.get("run_command", "")
                v = Verification(path, d.get("gap_hunk_id", ""), d.get("description", ""),
                                 STATUS_ERROR, None, None)
                src = repo / path
                if not path or not cmd or not src.exists():
                    v.detail = "test file or run command missing"
                    results.append(v)
                    continue
                if classify_file(path) != "test":
                    v.detail = "path does not look like a test file; skipped"
                    results.append(v)
                    continue

                v.head_exit, out = _run(cmd, repo, timeout)
                if v.head_exit != 0:
                    v.status, v.detail = STATUS_FAILING, out
                    results.append(v)
                    continue

                dst = base_dir / path
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                v.base_exit, out = _run(cmd, base_dir, timeout)
                if v.base_exit is None:
                    v.status, v.detail = STATUS_ERROR, out
                elif v.base_exit != 0:
                    v.status = STATUS_VERIFIED
                    v.detail = "passes at head, fails at base"
                else:
                    v.status = STATUS_WEAK
                    v.detail = "also passes at base, so it may not check the change"
                results.append(v)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(base_dir)], cwd=repo,
                           capture_output=True)
    return results

