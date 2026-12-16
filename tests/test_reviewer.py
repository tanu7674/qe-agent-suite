from __future__ import annotations

import json
import sys
from pathlib import Path

from qe_agents.pr_gap_reviewer import coverage as cov
from qe_agents.pr_gap_reviewer import diff, facts, verifier
from qe_agents.pr_gap_reviewer.cli import main
from qe_agents.pr_gap_reviewer.risk import RiskModel


def test_parse_unified_diff_new_changed_and_deleted():
    text = "\n".join([
        "+++ b/a.py",
        "@@ -0,0 +1,3 @@",
        "@@ -10,2 +12,4 @@",
        "@@ -20,3 +25,0 @@",
    ])
    hunks = diff.parse_unified_diff(text)["a.py"]
    assert [(h.start, h.end, h.kind) for h in hunks] == [
        (1, 3, "new"), (12, 15, "changed"), (25, 25, "deleted")]


def test_classify_file():
    assert diff.classify_file("tests/test_x.py") == "test"
    assert diff.classify_file("src/app/Login.spec.ts") == "test"
    assert diff.classify_file("package-lock.json") == "skip"
    assert diff.classify_file("README.md") == "docs"
    assert diff.classify_file(".github/workflows/ci.yml") == "config"
    assert diff.classify_file(".gitignore") == "config"
    assert diff.classify_file("playwright.config.js") == "config"
    assert diff.classify_file("vitest.config.ts") == "config"
    assert diff.classify_file("src/payments/upi.py") == "source"


def test_python_units_finds_innermost():
    src = "class A:\n    def f(self):\n        return 1\n\ndef g():\n    pass\n"
    units = diff.python_units(src)
    assert diff.enclosing_unit(units, 3, 3) == "A.f"
    assert diff.enclosing_unit(units, 6, 6) == "g"


def test_risk_keywords_and_rules(tmp_path: Path):
    model = RiskModel()
    assert model.score("bank/payments/transfer.py").weight == 5
    assert model.score("src/kyc/verify.py").tag == "regulatory"
    assert model.score("bank/ui/copy.py").weight == 1
    assert model.score("bank/core/report.py").weight == 3
    (tmp_path / "qe-risk.yml").write_text("rules:\n  - glob: 'bank/core/**'\n    weight: 4\n")
    assert RiskModel.from_repo(tmp_path).score("bank/core/report.py").weight == 4


def test_lcov_and_cobertura(tmp_path: Path):
    (tmp_path / "lcov.info").write_text("SF:src/a.js\nDA:1,1\nDA:2,0\nend_of_record\n")
    (tmp_path / "coverage.xml").write_text(
        '<?xml version="1.0"?><coverage><packages><package><classes>'
        '<class filename="src/b.py"><lines><line number="3" hits="2"/></lines></class>'
        '</classes></package></packages></coverage>')
    cmap = cov.load([tmp_path / "lcov.info", tmp_path / "coverage.xml"])
    assert cov.for_hunk(cmap, "src/a.js", range(1, 3)).covered == 1
    assert cov.for_hunk(cmap, "src/b.py", range(3, 4)).covered == 1
    assert cov.for_hunk(cmap, "repo/src/b.py", range(3, 4)).covered == 1  # suffix match


def test_facts_find_untested_limit(bank_repo: Path):
    _base_sha, files = diff.analyse(bank_repo, "main", "HEAD")
    cmap = cov.load(cov.discover(bank_repo))
    hunk_facts = facts.build(files, cmap, RiskModel())
    gaps = facts.baseline_gaps(hunk_facts)

    transfer_gaps = [g for g in gaps if g["file"] == "bank/payments/transfer.py"]
    assert transfer_gaps, "the new daily limit branch must be reported as a gap"
    assert transfer_gaps[0]["risk"] == 5
    assert gaps[0]["file"] == "bank/payments/transfer.py"  # ranked first
    units = {f.unit for f in hunk_facts if f.file.endswith("transfer.py")}
    assert "transfer" in units and "LimitExceeded" in units
    assert all(f.file != "README.md" or f.category == "docs" for f in hunk_facts)


def test_dry_run_cli_writes_report(bank_repo: Path):
    assert main(["--repo", str(bank_repo), "--base", "main", "--dry-run"]) == 0
    md = (bank_repo / "qe-out" / "review.md").read_text()
    data = json.loads((bank_repo / "qe-out" / "review.json").read_text())
    assert "Test impact and gap review" in md
    assert "bank/payments/transfer.py" in md
    assert data["mode"] == "dry-run"
    assert data["gaps"][0]["risk"] == 5


def test_blocking_mode_fails_on_high_risk_gap(bank_repo: Path):
    assert main(["--repo", str(bank_repo), "--base", "main", "--dry-run", "--blocking"]) == 1


def _pytest_cmd(path: str) -> str:
    return f"{sys.executable} -m pytest -q -p no:cacheprovider {path}"


def test_verifier_marks_strong_and_weak_tests(bank_repo: Path):
    base_sha = diff.merge_base(bank_repo, "main", "HEAD")
    (bank_repo / "tests" / "test_limit.py").write_text(
        "import pytest\n"
        "from bank.payments.transfer import transfer, LimitExceeded\n\n"
        "def test_limit_blocks_transfer_over_daily_cap():\n"
        "    with pytest.raises(LimitExceeded):\n"
        "        transfer(500_000, 60_000, sent_today=50_000)\n")
    (bank_repo / "tests" / "test_weak.py").write_text(
        "from bank.payments.transfer import transfer\n\n"
        "def test_still_happy_path():\n"
        "    assert transfer(10, 5) == 5\n")
    drafted = [
        {"gap_hunk_id": "H1", "path": "tests/test_limit.py", "description": "limit",
         "run_command": _pytest_cmd("tests/test_limit.py")},
        {"gap_hunk_id": "H1", "path": "tests/test_weak.py", "description": "weak",
         "run_command": _pytest_cmd("tests/test_weak.py")},
        {"gap_hunk_id": "H2", "path": "bank/payments/transfer.py", "description": "not a test",
         "run_command": "true"},
    ]
    results = {v.path: v for v in verifier.verify(bank_repo, base_sha, drafted, timeout=120)}
    assert results["tests/test_limit.py"].status == verifier.STATUS_VERIFIED
    assert results["tests/test_weak.py"].status == verifier.STATUS_WEAK
    assert results["bank/payments/transfer.py"].status == verifier.STATUS_ERROR


def test_guard_restores_non_test_edits(bank_repo: Path):
    target = bank_repo / "bank" / "payments" / "transfer.py"
    original = target.read_text()
    target.write_text(original + "\n# agent edit\n")
    (bank_repo / "tests" / "test_transfer.py").write_text("# test edit is allowed\n")
    restored = verifier.guard_non_test_changes(bank_repo)
    assert restored == ["bank/payments/transfer.py"]
    assert target.read_text() == original
    assert "tests/test_transfer.py" in verifier.new_test_files(bank_repo)


def test_agent_failure_falls_back_to_coverage_only(bank_repo: Path, monkeypatch):
    from qe_agents.pr_gap_reviewer import agent

    async def boom(*_a, **_k):
        raise RuntimeError("Not logged in")

    monkeypatch.setattr(agent, "run_agent", boom)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    assert main(["--repo", str(bank_repo), "--base", "main"]) == 0
    data = json.loads((bank_repo / "qe-out" / "review.json").read_text())
    assert data["mode"] == "dry-run"
    assert data["gaps"][0]["risk"] == 5
    assert any("could not run" in n for n in data["notes"])


def test_no_provider_gives_coverage_only_review(bank_repo: Path, monkeypatch):
    from qe_agents.pr_gap_reviewer import providers

    monkeypatch.setattr(providers, "detect", lambda env=None: "none")
    assert main(["--repo", str(bank_repo), "--base", "main"]) == 0
    data = json.loads((bank_repo / "qe-out" / "review.json").read_text())
    assert data["mode"] == "dry-run"
    assert any("No AI provider ready" in n for n in data["notes"])
