"""Command line entry point: `qe-pr-review`.

Runs anywhere Python 3.10+ and git run: your laptop, any CI system, a container.
No Claude app is needed. The AI part needs credentials for one provider
(Anthropic API, Amazon Bedrock, Google Vertex AI, Microsoft Foundry or your own
LLM gateway); with none it still gives a coverage-only review.

Examples:
    qe-pr-review --check                            # show which AI provider will be used
    qe-pr-review --base origin/main                 # full run
    qe-pr-review --base origin/main --provider bedrock
    qe-pr-review --base origin/main --dry-run       # coverage-only, no AI calls
    qe-pr-review --base origin/main --no-author     # find gaps, do not write tests
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

from . import coverage as cov
from . import diff, facts, providers, report, verifier
from .risk import RiskModel


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="qe-pr-review", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", type=Path, default=Path("."), help="repo root (default: .)")
    p.add_argument("--base", help="base ref, e.g. origin/main (required unless --check)")
    p.add_argument("--head", default="HEAD", help="head ref (default: HEAD)")
    p.add_argument("--coverage", type=Path, action="append", default=[],
                   help="coverage report(s); auto-discovered when omitted")
    p.add_argument("--risk-config", type=Path, help="path to qe-risk.yml")
    p.add_argument("--dry-run", action="store_true", help="no AI calls; coverage-only gaps")
    p.add_argument("--provider", choices=providers.PROVIDERS, default="auto",
                   help="where the AI model runs (default: auto-detect from environment)")
    p.add_argument("--check", action="store_true",
                   help="print which AI provider would be used, then exit")
    p.add_argument("--no-author", action="store_true", help="find gaps but do not draft tests")
    p.add_argument("--max-tests", type=int, default=5)
    p.add_argument("--budget-usd", type=float, default=3.0, help="model spend cap per run")
    p.add_argument("--model", default=None,
                   help="model id (default: claude-opus-5-5; on Foundry, your deployment name)")
    p.add_argument("--setup-cmd", default="",
                   help="command to install deps in the base checkout before verifying")
    p.add_argument("--test-timeout", type=int, default=300)
    p.add_argument("--blocking", action="store_true",
                   help="exit 1 when a high-risk gap has no verified test")
    p.add_argument("--out-dir", type=Path, default=Path("qe-out"))
    args = p.parse_args(argv)
    if not args.check and not args.base:
        p.error("--base is required")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    provider = providers.resolve(args.provider)
    if args.check:
        if provider.ready:
            print(f"AI provider: {provider.name} (ready)")
        else:
            print(f"AI provider: {provider.name}. {provider.problem}. "
                  "Reviews will be coverage-only until this is set.")
        return 0 if provider.ready else 2

    repo = args.repo.resolve()
    out_dir = args.out_dir if args.out_dir.is_absolute() else repo / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    base_sha, files = diff.analyse(repo, args.base, args.head)
    cov_paths = args.coverage or cov.discover(repo)
    cmap = cov.load(cov_paths)
    risk = RiskModel.from_repo(repo, args.risk_config)
    hunk_facts = facts.build(files, cmap, risk)

    notes: list[str] = []
    if not cov_paths:
        notes.append("No coverage report found; impact mapping relied on static search.")
    elif not cmap.has_contexts:
        notes.append("Coverage has no per-test contexts; 'exercised by' may be approximate. "
                     "Run `coverage run --context=test` / `pytest --cov-context=test` for "
                     "exact test-to-code maps.")

    gaps = facts.baseline_gaps(hunk_facts)
    exercised: list[dict] = []
    ci_selection: dict | None = None
    verifications: list[verifier.Verification] = []
    cost = None
    mode = "dry-run" if args.dry_run else ("analysis" if args.no_author else "full")
    if mode != "dry-run" and not provider.ready:
        notes.append(f"No AI provider ready ({provider.problem}), so this review is "
                     "coverage-only.")
        mode = "dry-run"

    if mode != "dry-run" and any(f.category == "source" for f in hunk_facts):
        from .agent import DEFAULT_MODEL, AgentRun, run_agent

        try:
            run = asyncio.run(run_agent(
                repo, base_sha, [f.to_dict() for f in hunk_facts],
                model=args.model or DEFAULT_MODEL, max_tests=args.max_tests,
                author=not args.no_author, budget_usd=args.budget_usd,
                env=provider.env,
            ))
        except Exception as exc:  # the SDK raises on auth, network and CLI errors
            run = AgentRun({}, None, 0, f"{type(exc).__name__}: {str(exc)[:300]}")
            mode = "dry-run"
            notes.append(f"The AI agent could not run on {provider.name}, so this review is "
                         "coverage-only.")
        cost = run.cost_usd
        if run.error:
            notes.append(f"Agent run ended early ({run.error}); showing what it produced.")
        if run.result:
            gaps = run.result.get("gaps") or gaps
            exercised = run.result.get("exercised_by", [])
            ci_selection = run.result.get("ci_selection")
            notes.extend(run.result.get("notes", []))
            restored = verifier.guard_non_test_changes(repo)
            if restored:
                notes.append(f"Restored non-test files the agent changed: {', '.join(restored)}")
            verifications = verifier.verify(
                repo, base_sha, run.result.get("drafted_tests", []),
                setup_cmd=args.setup_cmd, timeout=args.test_timeout,
            )

    md = report.render(hunk_facts, gaps, exercised, ci_selection, verifications, notes,
                       mode=mode, cost_usd=cost, blocking=args.blocking)
    (out_dir / "review.md").write_text(md)
    (out_dir / "review.json").write_text(json.dumps({
        "base_sha": base_sha, "mode": mode, "cost_usd": cost,
        "hunks": [f.to_dict() for f in hunk_facts], "gaps": gaps, "exercised_by": exercised,
        "ci_selection": ci_selection, "drafted_tests": [asdict(v) for v in verifications],
        "notes": notes,
    }, indent=2))
    (out_dir / "verified-tests.txt").write_text(
        "\n".join(v.path for v in verifications if v.status == verifier.STATUS_VERIFIED)
    )
    print(md)

    if args.blocking:
        covered = {v.gap_hunk_id for v in verifications if v.status == verifier.STATUS_VERIFIED}
        if any(g.get("risk", 0) >= 4 and g["hunk_id"] not in covered for g in gaps):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
