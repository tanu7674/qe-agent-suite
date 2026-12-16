"""Coverage service (local version): load coverage reports and map them to hunks.

Supported formats:
- Cobertura XML (coverage.py `coverage xml`, Istanbul `cobertura`, JaCoCo via converters)
- LCOV (`lcov.info`, Istanbul `lcov`)
- coverage.py JSON with contexts (`coverage json --show-contexts`), which also
  tells us *which test* ran each line. That is the best input for impact mapping.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FileCoverage:
    hits: dict[int, int] = field(default_factory=dict)  # line -> hit count
    contexts: dict[int, set[str]] = field(default_factory=dict)  # line -> test ids


@dataclass
class CoverageMap:
    files: dict[str, FileCoverage] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)

    @property
    def has_contexts(self) -> bool:
        return any(fc.contexts for fc in self.files.values())

    def lookup(self, path: str) -> FileCoverage | None:
        """Find a file by exact path or by path suffix (reports often use other roots)."""
        if path in self.files:
            return self.files[path]
        best = None
        for key, fc in self.files.items():
            k, p = key.replace("\\", "/"), path
            if k.endswith("/" + p) or p.endswith("/" + k) or k == p:
                if best is None or len(key) > len(best[0]):
                    best = (key, fc)
        return best[1] if best else None


def _merge(cmap: CoverageMap, path: str, line: int, hits: int, ctx: set[str] | None = None):
    fc = cmap.files.setdefault(path, FileCoverage())
    fc.hits[line] = max(fc.hits.get(line, 0), hits)
    if ctx:
        fc.contexts.setdefault(line, set()).update(ctx)


def load_cobertura(path: Path, cmap: CoverageMap) -> None:
    root = ET.parse(path).getroot()
    source_roots = [s.text.strip() for s in root.iter("source") if s.text]
    for cls in root.iter("class"):
        filename = cls.get("filename", "")
        for ln in cls.iter("line"):
            _merge(cmap, filename, int(ln.get("number", 0)), int(ln.get("hits", 0)))
    cmap.sources.extend(source_roots)


def load_lcov(path: Path, cmap: CoverageMap) -> None:
    current = None
    for raw in path.read_text().splitlines():
        if raw.startswith("SF:"):
            current = raw[3:].strip()
        elif raw.startswith("DA:") and current:
            num, hits = raw[3:].split(",")[:2]
            _merge(cmap, current, int(num), int(hits))
        elif raw == "end_of_record":
            current = None


def load_coveragepy_json(path: Path, cmap: CoverageMap) -> None:
    data = json.loads(path.read_text())
    for filename, info in data.get("files", {}).items():
        for ln in info.get("executed_lines", []):
            _merge(cmap, filename, int(ln), 1)
        for ln in info.get("missing_lines", []):
            _merge(cmap, filename, int(ln), 0)
        for ln, ctxs in (info.get("contexts") or {}).items():
            tests = {c.split("|")[0] for c in ctxs if c}
            _merge(cmap, filename, int(ln), 1, tests)


def load(paths: list[Path]) -> CoverageMap:
    cmap = CoverageMap()
    for p in paths:
        if not p.exists():
            continue
        text_head = p.read_text(errors="ignore")[:512]
        if p.suffix == ".json":
            load_coveragepy_json(p, cmap)
        elif p.suffix == ".xml" or text_head.lstrip().startswith("<?xml"):
            load_cobertura(p, cmap)
        elif "SF:" in text_head or p.suffix == ".info":
            load_lcov(p, cmap)
    return cmap


DEFAULT_REPORT_GLOBS = [
    "coverage.json", "coverage/coverage.json", "coverage.xml",
    "coverage/cobertura-coverage.xml", "coverage/lcov.info",
    "lcov.info", "target/site/cobertura/coverage.xml", "build/reports/cobertura/coverage.xml",
]


def discover(repo: Path) -> list[Path]:
    return [repo / g for g in DEFAULT_REPORT_GLOBS if (repo / g).exists()]


@dataclass
class HunkCoverage:
    coverable: int  # lines that appear in the report
    covered: int
    tests: list[str]  # test ids that executed any line, when contexts exist
    source: str  # coverage-contexts | coverage | none

    @property
    def ratio(self) -> float | None:
        return None if self.coverable == 0 else self.covered / self.coverable


def for_hunk(cmap: CoverageMap, file: str, lines: range) -> HunkCoverage:
    fc = cmap.lookup(file)
    if fc is None:
        return HunkCoverage(0, 0, [], "none")
    coverable = [ln for ln in lines if ln in fc.hits]
    covered = [ln for ln in coverable if fc.hits[ln] > 0]
    tests: set[str] = set()
    for ln in lines:
        tests |= fc.contexts.get(ln, set())
    src = "coverage-contexts" if fc.contexts else "coverage"
    return HunkCoverage(len(coverable), len(covered), sorted(tests), src)
