"""Combine diff, coverage and risk into the facts the agent reasons over.

Everything here is deterministic, so the same PR always gives the same facts. The
model only does the parts that need judgement: whether a test really asserts on a
behaviour, and writing new tests.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from . import coverage as cov
from .diff import ChangedFile
from .risk import RiskModel

BEHAVIOUR_WEIGHT = {"new": 3, "changed": 2, "deleted": 1}


@dataclass
class HunkFact:
    id: str
    file: str
    start: int
    end: int
    unit: str | None
    kind: str
    category: str
    risk_weight: int
    risk_tag: str
    risk_reason: str
    coverable_lines: int
    covered_lines: int
    covered_by_tests: list[str]
    coverage_source: str

    @property
    def coverage_ratio(self) -> float | None:
        return None if self.coverable_lines == 0 else self.covered_lines / self.coverable_lines

    @property
    def priority(self) -> int:
        return self.risk_weight * BEHAVIOUR_WEIGHT.get(self.kind, 2)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["coverage_ratio"] = self.coverage_ratio
        d["priority"] = self.priority
        return d


def build(files: list[ChangedFile], cmap: cov.CoverageMap, risk: RiskModel) -> list[HunkFact]:
    facts: list[HunkFact] = []
    n = 0
    for f in files:
        if f.category in ("skip",) or f.status == "D":
            continue
        r = risk.score(f.path)
        for h in f.hunks:
            n += 1
            hc = cov.for_hunk(cmap, f.path, h.lines)
            facts.append(HunkFact(
                id=f"H{n}", file=f.path, start=h.start, end=h.end, unit=h.unit, kind=h.kind,
                category=f.category, risk_weight=r.weight if f.category == "source" else 1,
                risk_tag=r.tag, risk_reason=r.reason, coverable_lines=hc.coverable,
                covered_lines=hc.covered, covered_by_tests=hc.tests, coverage_source=hc.source,
            ))
    return facts


def baseline_gaps(facts: list[HunkFact]) -> list[dict]:
    """Gaps we can see without a model: changed source lines that no test executes.

    Used for --dry-run and as a floor for the agent's answer. The agent adds the
    harder case: lines that run but are never asserted on.
    """
    gaps = []
    for f in facts:
        if f.category != "source" or f.kind == "deleted":
            continue
        if f.coverage_source == "none":
            reason = "no coverage data for this file, so it could not be confirmed as tested"
        elif f.coverable_lines and f.covered_lines == 0:
            reason = "no test executes these lines"
        elif f.coverable_lines and f.covered_lines < f.coverable_lines:
            missed = f.coverable_lines - f.covered_lines
            reason = f"{missed} of {f.coverable_lines} changed lines are never run by any test"
        else:
            continue
        gaps.append({
            "hunk_id": f.id, "file": f.file, "start_line": f.start, "end_line": f.end,
            "unit": f.unit or "", "change_type": f.kind, "risk": f.risk_weight,
            "priority": f.priority, "reason": reason, "exercised_by": f.covered_by_tests,
            "suggested_test": "", "source": "coverage",
        })
    gaps.sort(key=lambda g: -g["priority"])
    return gaps
