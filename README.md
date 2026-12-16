# QE agent suite

Six QE agents on one shared platform (see the architecture doc). Each agent ships as
code plus a Claude skill under `skills/`.

| # | Agent | Status |
|---|---|---|
| 2 | PR test impact and gap reviewer | **Milestone 1: in progress** |
| 1 | Requirement risk planner | planned |
| 10 | QE health advisor | planned |
| 5 | Exploratory tester | planned |
| 8 | Legacy suite migrator | planned |
| 9 | Compliance evidence packs | planned |

## Agent 2: PR test gap reviewer

On every pull request it reports which tests exercise the change, which new or
changed behaviour has no test that asserts on it, and drafts verified tests in the
repo's own style. It is advisory by default and never pushes to the author's branch.

### How it works

| Step | Who | What |
|---|---|---|
| Diff analyser | Python | `git diff` → hunks → enclosing function/class (Python AST today) |
| Coverage | Python | Cobertura XML, LCOV, or coverage.py JSON with per-test contexts |
| Risk | Python | `qe-risk.yml` rules, else BFSI keyword weights (payments, auth, KYC = 5) |
| Impact mapper | Claude sub-agent | finds tests that touch changed units when coverage is missing |
| Gap finder | Claude sub-agent | judges whether tests **assert** on the change, not just run it |
| Test author | Claude sub-agent | writes tests in the repo's style |
| Verifier | Python | each test must pass at head and fail at base; non-test edits are reverted |

The model never grades its own tests: verification is plain Python.

### Run it without the Claude app

The reviewer is a normal command-line tool. It runs on any machine or CI system with
Python 3.10+ and git, and talks to Claude through the Anthropic API, Amazon Bedrock,
Google Vertex AI, Microsoft Foundry or your own LLM gateway (`--provider`, auto-detected).
With no AI credentials it still gives a coverage-only review. For other AI assistants,
`portable/AGENTS.md` has the same method as plain instructions. CI examples for GitLab,
Jenkins and Azure DevOps are in `examples/ci/`. Full guide: `docs/run-anywhere.md`.

### Run it locally

```bash
pip install -e ".[dev]"
export ANTHROPIC_API_KEY=...              # not needed for --dry-run
qe-pr-review --base origin/main --dry-run  # coverage-only, free
qe-pr-review --base origin/main            # full run, capped at $3 by default
```

Output goes to `qe-out/review.md` (the PR comment), `qe-out/review.json` and
`qe-out/verified-tests.txt`.

### Run it on pull requests

Add `ANTHROPIC_API_KEY` as a repository secret in the pilot repo (or, for personal
use on your own repos, a `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`, passed as
the `claude-code-oauth-token` input), then copy
`examples/pilot-workflow-python.yml` (or `-js.yml`) to `.github/workflows/`.
Action inputs are documented in `action.yml`.

### Risk config

```yaml
# qe-risk.yml at the pilot repo root
rules:
  - glob: "src/payments/**"
    weight: 5
    tag: money-movement
  - glob: "src/ui/**"
    weight: 1
```

### Development

```bash
pytest -q && ruff check src tests
```

The tests build a small banking repo with a PR that adds a daily transfer limit and
check that the reviewer flags it as the top high-risk gap, that a real test of the
limit is marked verified, and that a happy-path-only test is marked weak.

### Using the Action from another private repo

This repo is private, so other repos can only use the Action after you allow it:
**Settings → Actions → General → Access → "Accessible from repositories owned by the
user"**. The pilot (Pickxit) uses `tanu7674/qe-agent-suite@main`.
