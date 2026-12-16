---
name: pr-test-gap-reviewer
description: "Review a pull request or branch diff for test impact and test gaps: which tests exercise the change, which new behaviour has no asserting test, and draft verified tests in the repo's style."
---

# PR Test Gap Reviewer

Designed by Tanu, built with help from Claude. Part of the QE agent suite (Agent 2).

Use this on a PR number, a branch, or the current working-tree diff. The output is one review report plus, if the user agrees, verified tests. Never push to the PR author's branch without explicit consent; offer a companion branch or suggested commits instead.

If the `qe-pr-review` command is installed (`pip install` this repo), run it first: `qe-pr-review --base origin/<base> --dry-run` gives the deterministic facts (hunks, coverage, risk) for free, and a run without `--dry-run` does the whole pipeline below with a spend cap. The command needs no Claude app: it works with the Anthropic API, Amazon Bedrock, Google Vertex AI, Microsoft Foundry or a company LLM gateway (`--provider`, auto-detected; `qe-pr-review --check` shows which). Otherwise follow the steps by hand.

## Inputs to settle first
- Target: PR number (fetch with `gh api repos/{owner}/{repo}/pulls/{n}` and `.../files`), branch vs base, or `git diff` of the working tree. Find the merge base: `git merge-base HEAD origin/<base>`.
- Test command(s) and framework: read package.json / pyproject / pom.xml / build.gradle / Makefile / CI workflow files. Do not guess; if no runnable test command exists, say so and run in analysis-only mode.
- Risk hints: any `qe-risk.yml` (path glob to weight 1-5), CODEOWNERS, or PR labels. Default weights: payments, auth, KYC, PII, money movement, regulatory = 5; core business logic = 3; UI copy, config, docs = 1.

## Pipeline

### 1. Diff analyser
For each changed hunk, name the unit it touches (function, method, class, route, UI component) and classify it as one of: new behaviour, changed behaviour, refactor, config, test-only, docs. Skip generated files, lockfiles and vendored code. Record file, line range, unit, class, risk weight.

### 2. Impact mapper
Find tests that exercise each changed unit, in this order of preference:
1. A coverage report if one exists (coverage.json with contexts, coverage.xml, lcov.info, jacoco.xml) mapped to changed lines.
2. A fast instrumented run of candidate tests (e.g. `pytest --cov --cov-context=test`, `jest --coverage --findRelatedTests <files>`), capped at a time budget (default 5 minutes).
3. Static fallback: grep tests for imports of, or calls to, the changed unit. Mark results from this path as "static, unverified".
Output a per-hunk "exercised by" list and a minimal CI test selection.

### 3. Gap finder
Coverage is not enough. For each new or changed behaviour, read the exercising tests and decide whether any test **asserts** on that behaviour (return value, state change, error path, side effect). A line that runs without being checked is a gap. Score each gap = risk weight x behaviour weight (new = 3, changed = 2, error path missing = +1). Rank descending.

### 4. Test author
For the top gaps (default 5), learn the repo's style first: framework, fixture and factory usage, mocking library, naming, folder layout, assertion style. Copy from the nearest existing test file. Write one focused test per gap. Prefer behaviour assertions over implementation details. No network or real credentials; use the repo's existing fakes.

### 5. Verifier
For each draft test:
- Run against head: must pass.
- For new behaviour, run against the base version (`git worktree add --detach <tmp> <merge-base>`, copy the test in): must fail. A test that still passes asserts too little: rewrite once, else drop it.
Mark each test verified, weak, failing, or error, with the reason.

## Report format
```
## Test impact and gap review
**Summary:** <n> source hunks, <n> exercised, <n> gaps (<n> high risk). Verdict: advisory.

### Gaps by risk
| Risk | Location | Unit | Change | Why it is a gap | Suggested test |

### Exercised by
<per hunk: tests, source = coverage | instrumented | static>

### CI test selection
<command that runs only the impacted tests>

### Drafted tests
<file, status verified/weak/failing/error, one line each>
```
Keep the verdict advisory unless the user's policy says a high-risk gap with no test should block.

## Delivering
- Show the report in chat first. Post it as a PR comment only when the user asks, ending with the Claude Code footer.
- Put drafted tests on a new branch `qe/tests-for-pr-<n>` and offer a companion PR; never commit to the author's branch unless told to.
- Note anything skipped (no coverage, tests could not run, time budget hit) plainly in the report.
