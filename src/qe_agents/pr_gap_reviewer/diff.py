"""Diff analyser: turn a git diff into changed hunks mapped to code units.

This part is deterministic. It does not call a model.
"""

from __future__ import annotations

import ast
import fnmatch
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

TEST_PATTERNS = [
    "test_*.py", "*_test.py", "tests/*", "*/tests/*", "test/*", "*/test/*",
    "*.test.ts", "*.test.tsx", "*.test.js", "*.spec.ts", "*.spec.tsx", "*.spec.js",
    "*Test.java", "*Tests.java", "*IT.java", "*_test.go", "__tests__/*", "*/__tests__/*",
    "e2e/*", "*/e2e/*",
]
SKIP_PATTERNS = [
    "*.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
    "*.min.js", "*.map", "dist/*", "build/*", "vendor/*", "*/vendor/*", "node_modules/*",
    "*.snap", "*.png", "*.jpg", "*.svg", "*.ico", "*.pdf",
]
DOC_PATTERNS = ["*.md", "*.rst", "*.txt", "docs/*", "LICENSE*"]
CONFIG_PATTERNS = [
    "*.yml", "*.yaml", "*.toml", "*.ini", "*.cfg", "*.json", "Dockerfile*", ".github/*",
    "*.properties", "*.env*", ".gitignore", ".*ignore", ".gitattributes", ".editorconfig",
    ".npmrc", ".nvmrc", "*.config.js", "*.config.mjs", "*.config.cjs", "*.config.ts",
    ".eslintrc*", ".prettierrc*", "tsconfig*.json",
]

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _match(path: str, patterns: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(name, p) for p in patterns)


def classify_file(path: str) -> str:
    """Return one of: test, skip, docs, config, source."""
    if _match(path, SKIP_PATTERNS):
        return "skip"
    if _match(path, TEST_PATTERNS):
        return "test"
    if _match(path, DOC_PATTERNS):
        return "docs"
    if _match(path, CONFIG_PATTERNS):
        return "config"
    return "source"


@dataclass
class Hunk:
    file: str
    start: int  # first added/changed line at head (1-based)
    end: int  # last added/changed line at head
    added: int
    removed: int
    unit: str | None = None  # enclosing function/class, when we can tell
    kind: str = "changed"  # new | changed | deleted

    @property
    def lines(self) -> range:
        return range(self.start, self.end + 1)


@dataclass
class ChangedFile:
    path: str
    status: str  # A, M, D, R
    category: str
    hunks: list[Hunk] = field(default_factory=list)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def merge_base(repo: Path, base: str, head: str) -> str:
    return git(repo, "merge-base", base, head).strip()


def parse_unified_diff(text: str) -> dict[str, list[Hunk]]:
    """Parse `git diff -U0` output into hunks keyed by head-side path."""
    hunks: dict[str, list[Hunk]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = None if target == "/dev/null" else target.removeprefix("b/")
            if current:
                hunks.setdefault(current, [])
            continue
        m = HUNK_RE.match(line)
        if m and current:
            old_count = int(m.group(2)) if m.group(2) is not None else 1
            new_start = int(m.group(3))
            new_count = int(m.group(4)) if m.group(4) is not None else 1
            if new_count == 0:
                # pure deletion: anchor on the line after the deleted block
                hunks[current].append(
                    Hunk(current, max(new_start, 1), max(new_start, 1), 0, old_count,
                         kind="deleted")
                )
            else:
                hunks[current].append(
                    Hunk(current, new_start, new_start + new_count - 1, new_count, old_count,
                         kind="new" if old_count == 0 else "changed")
                )
    return hunks


def python_units(source: str) -> list[tuple[int, int, str]]:
    """Return (start, end, qualified name) for every function and class."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    units: list[tuple[int, int, str]] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                units.append((start, child.end_lineno or child.lineno, name))
                visit(child, name + ".")
    visit(tree, "")
    return units


def enclosing_unit(units: list[tuple[int, int, str]], start: int, end: int) -> str | None:
    """Innermost unit that overlaps the hunk."""
    best: tuple[int, str] | None = None
    for u_start, u_end, name in units:
        if u_start <= end and start <= u_end:
            size = u_end - u_start
            if best is None or size < best[0]:
                best = (size, name)
    return best[1] if best else None


def analyse(repo: Path, base: str, head: str = "HEAD") -> tuple[str, list[ChangedFile]]:
    """Return (merge-base sha, changed files with hunks)."""
    mb = merge_base(repo, base, head)
    status_lines = git(repo, "diff", "--name-status", "-M", mb, head).splitlines()
    diff_text = git(repo, "diff", "-U0", "-M", "--no-color", mb, head)
    hunks = parse_unified_diff(diff_text)

    files: list[ChangedFile] = []
    for row in status_lines:
        parts = row.split("\t")
        status, path = parts[0][0], parts[-1]
        cf = ChangedFile(path=path, status=status, category=classify_file(path))
        cf.hunks = hunks.get(path, [])
        if status == "A":
            for h in cf.hunks:
                h.kind = "new"
        if path.endswith(".py") and status != "D":
            try:
                src = git(repo, "show", f"{head}:{path}")
                units = python_units(src)
                for h in cf.hunks:
                    h.unit = enclosing_unit(units, h.start, h.end)
            except subprocess.CalledProcessError:
                pass
        files.append(cf)
    return mb, files
