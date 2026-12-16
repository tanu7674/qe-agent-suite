"""The model-driven part of the reviewer, built on the Claude Agent SDK.

A supervisor gets the deterministic facts (hunks, coverage, risk) and delegates to
three sub-agents, each with its own context and a fixed tool allow-list:

- impact-mapper: finds tests that touch changed units when coverage is missing or stale
- gap-finder:    reads those tests and decides whether they *assert* on the change
- test-author:   writes tests for the top gaps in the repo's own style

The supervisor returns structured JSON. Verification is done afterwards in plain
Python (verifier.py), so a model never grades its own tests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from claude_agent_sdk import AgentDefinition, ClaudeAgentOptions, ResultMessage, query

DEFAULT_MODEL = "claude-opus-5-5"

READ_ONLY = ["Read", "Grep", "Glob"]
RUN_TESTS = ["Bash"]
WRITE = ["Write", "Edit"]

RESULT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["test_command", "exercised_by", "gaps", "ci_selection", "drafted_tests", "notes"],
    "properties": {
        "test_command": {
            "type": "string",
            "description": "How this repo runs its tests, e.g. 'pytest -q' or 'npx jest'.",
        },
        "exercised_by": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["hunk_id", "tests", "source"],
                "properties": {
                    "hunk_id": {"type": "string"},
                    "tests": {"type": "array", "items": {"type": "string"}},
                    "source": {"type": "string", "enum": ["coverage", "instrumented", "static"]},
                },
            },
        },
        "gaps": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["hunk_id", "file", "start_line", "end_line", "unit", "change_type",
                             "risk", "reason", "suggested_test"],
                "properties": {
                    "hunk_id": {"type": "string"},
                    "file": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                    "unit": {"type": "string"},
                    "change_type": {"type": "string",
                                    "enum": ["new", "changed", "error-path", "deleted"]},
                    "risk": {"type": "integer", "minimum": 1, "maximum": 5},
                    "reason": {"type": "string"},
                    "suggested_test": {"type": "string"},
                },
            },
        },
        "ci_selection": {
            "type": "object",
            "additionalProperties": False,
            "required": ["command", "tests"],
            "properties": {
                "command": {"type": "string"},
                "tests": {"type": "array", "items": {"type": "string"}},
            },
        },
        "drafted_tests": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["gap_hunk_id", "path", "run_command", "description"],
                "properties": {
                    "gap_hunk_id": {"type": "string"},
                    "path": {"type": "string", "description": "Repo-relative test file path"},
                    "run_command": {
                        "type": "string",
                        "description": "Command that runs only this new test from the repo root",
                    },
                    "description": {"type": "string"},
                },
            },
        },
        "notes": {"type": "array", "items": {"type": "string"}},
    },
}

SUPERVISOR_PROMPT = """You are the PR test impact and gap reviewer in a QE agent suite.
You review one pull request in the repository in your working directory, which is
checked out at the PR head. The base commit is {base_sha}.

You are given deterministic facts about every changed hunk: file, line range, the
enclosing unit when known, change kind, a risk weight from 1 to 5, and what the
coverage report says. Treat these facts as ground truth; do not recompute them.

Do this, delegating to your sub-agents where it saves your own context:
1. Work out how this repo runs its tests (read CI workflows, package.json,
   pyproject.toml, pom.xml, Makefile). Report it as test_command.
2. For each source hunk, list the tests that exercise it. Use the coverage facts
   when they name tests. Otherwise ask impact-mapper to find tests that import or
   call the changed unit, and mark those "static".
3. Ask gap-finder to judge, for each new or changed behaviour, whether any test
   ASSERTS on it. A line that runs without being checked is still a gap. Missing
   error-path tests count as gaps.
4. Rank gaps by risk x behaviour (new=3, changed=2, +1 for a missing error path).
5. {author_instruction}
6. Return the structured result. Keep reasons short and specific (name the
   behaviour that is unchecked). Put anything you skipped, guessed or could not
   run in notes.

Hard rules:
- Never modify, delete or reformat non-test files. Only create new test files
  or add tests to existing test files.
- Never run git commands that change history or remotes (no commit, push, reset,
  checkout of other branches).
- Do not call the network except through the repo's own test command.
- Stay inside the time and budget you are given; prefer fewer, sharper tests.

FACTS (JSON):
{facts_json}
"""

AUTHOR_ON = (
    "Ask test-author to write tests for the top {max_tests} gaps, in the repo's own style. "
    "Run each new test once at head; it must pass. For each one, give a run_command "
    "that runs only that test from the repo root."
)
AUTHOR_OFF = "Do not write any tests in this run (analysis only); leave drafted_tests empty."

SUBAGENTS = {
    "impact-mapper": AgentDefinition(
        description="Finds which existing tests exercise a given changed function, class, "
                    "route or component, by static search when coverage is missing.",
        prompt=(
            "Given changed units and file paths, search the test suite for tests that "
            "import, call, route to or render them. Return, per hunk id, a list of test "
            "ids (file::name) and say they come from static search. Be precise; do not "
            "list a whole test file when only one test touches the unit."
        ),
        tools=READ_ONLY,
        model="inherit",
    ),
    "gap-finder": AgentDefinition(
        description="Reads tests that exercise a change and decides whether they actually "
                    "assert on the new or changed behaviour.",
        prompt=(
            "For each hunk you are given, read the changed code at head, the old code at "
            "the base commit (git show <base>:<path>), and the tests that exercise it. "
            "Decide whether any assertion would fail if the new behaviour were wrong. "
            "Report each unchecked behaviour as a gap with a one-line reason and a one-line "
            "suggested test. Treat untested error paths, boundary values and money or "
            "permission logic as high priority. You may only read files and run git show/log."
        ),
        tools=READ_ONLY + ["Bash"],
        model="inherit",
    ),
    "test-author": AgentDefinition(
        description="Writes new tests for specific gaps in the repository's existing test "
                    "style, and runs them once to make sure they pass at head.",
        prompt=(
            "Before writing, open the nearest existing test file for the code under test and "
            "copy its framework, fixtures, factories, mocking library, naming and folder "
            "layout. Write one focused test per gap that asserts on behaviour, not on "
            "implementation details. Never edit non-test files. Use the repo's fakes; no "
            "real network calls or credentials. Run each new test once; fix it if it fails "
            "because of the test, and report it if it fails because the code looks wrong."
        ),
        tools=READ_ONLY + RUN_TESTS + WRITE,
        model="inherit",
    ),
}


@dataclass
class AgentRun:
    result: dict
    cost_usd: float | None
    turns: int
    error: str | None = None


async def run_agent(
    repo: Path,
    base_sha: str,
    facts: list[dict],
    *,
    model: str = DEFAULT_MODEL,
    max_tests: int = 5,
    author: bool = True,
    budget_usd: float = 3.0,
    max_turns: int = 60,
    env: dict[str, str] | None = None,
) -> AgentRun:
    prompt = SUPERVISOR_PROMPT.format(
        base_sha=base_sha,
        author_instruction=(AUTHOR_ON.format(max_tests=max_tests) if author else AUTHOR_OFF),
        facts_json=json.dumps(facts, indent=1),
    )
    allowed = READ_ONLY + RUN_TESTS + (WRITE if author else []) + ["Agent", "Task"]
    options = ClaudeAgentOptions(
        cwd=str(repo),
        model=model,
        agents=SUBAGENTS if author else {k: v for k, v in SUBAGENTS.items() if k != "test-author"},
        allowed_tools=allowed,
        disallowed_tools=[
            "WebFetch", "WebSearch",
            "Bash(git push:*)", "Bash(git commit:*)", "Bash(git reset:*)",
            "Bash(git checkout:*)", "Bash(curl:*)", "Bash(wget:*)",
        ],
        permission_mode="dontAsk",
        setting_sources=[],  # do not pick up settings from the repo under review
        max_turns=max_turns,
        max_budget_usd=budget_usd,
        output_format={"type": "json_schema", "schema": RESULT_SCHEMA},
        env=env or {},  # selects Bedrock, Vertex, Foundry or a gateway when set
    )

    final: ResultMessage | None = None
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, ResultMessage):
            final = message

    if final is None:
        return AgentRun({}, None, 0, "agent returned no result")
    if final.is_error or final.structured_output is None:
        reason = final.subtype or "error"
        if final.errors:
            reason += f": {final.errors}"
        return AgentRun(final.structured_output or {}, final.total_cost_usd, final.num_turns,
                        reason)
    return AgentRun(final.structured_output, final.total_cost_usd, final.num_turns)
