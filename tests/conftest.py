"""Builds a tiny banking repo with a base commit and a PR commit.

The PR adds a daily transfer limit (new behaviour, high risk) and tweaks a
formatting helper (low risk). Existing tests run the transfer code but never check
the new limit, which is exactly the case the reviewer must catch.
"""

from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path

import pytest

BASE_TRANSFER = '''
class InsufficientFunds(Exception):
    pass


def transfer(balance: int, amount: int) -> int:
    if amount <= 0:
        raise ValueError("amount must be positive")
    if amount > balance:
        raise InsufficientFunds()
    return balance - amount
'''

PR_TRANSFER = '''
class InsufficientFunds(Exception):
    pass


class LimitExceeded(Exception):
    pass


DAILY_LIMIT = 100_000


def transfer(balance: int, amount: int, sent_today: int = 0) -> int:
    if amount <= 0:
        raise ValueError("amount must be positive")
    if sent_today + amount > DAILY_LIMIT:
        raise LimitExceeded()
    if amount > balance:
        raise InsufficientFunds()
    return balance - amount
'''

BASE_TESTS = '''
from bank.payments.transfer import transfer


def test_transfer_reduces_balance():
    assert transfer(500, 200) == 300
'''


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True,
                          text=True).stdout


def _write(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(text).lstrip())


@pytest.fixture()
def bank_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "bank"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "qe@example.com")
    _git(repo, "config", "user.name", "QE")
    _write(repo, "bank/__init__.py", "")
    _write(repo, "bank/payments/__init__.py", "")
    _write(repo, "bank/payments/transfer.py", BASE_TRANSFER)
    _write(repo, "bank/ui/format.py", "def money(x):\n    return f'{x}'\n")
    _write(repo, "tests/test_transfer.py", BASE_TESTS)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")

    _git(repo, "checkout", "-qb", "feature/daily-limit")
    _write(repo, "bank/payments/transfer.py", PR_TRANSFER)
    _write(repo, "bank/ui/format.py", "def money(x):\n    return f'INR {x:,}'\n")
    _write(repo, "README.md", "Daily limit added.\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add daily limit")

    # coverage.py JSON with per-test contexts, as `coverage json --show-contexts` writes it.
    # The existing test runs the happy path only; the new limit branch (line 16, the
    # raise) is never executed, and nothing asserts on the limit check (line 15).
    t = "tests/test_transfer.py::test_transfer_reduces_balance"
    cov = {"files": {
        "bank/payments/transfer.py": {
            "executed_lines": [1, 2, 5, 6, 9, 12, 13, 15, 17, 19],
            "missing_lines": [14, 16, 18],
            "contexts": {str(n): [t] for n in [12, 13, 15, 17, 19]},
        },
        "bank/ui/format.py": {"executed_lines": [1], "missing_lines": [2], "contexts": {}},
    }}
    (repo / "coverage.json").write_text(json.dumps(cov))
    return repo
