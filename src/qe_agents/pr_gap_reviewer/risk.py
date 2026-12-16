"""Risk weights for changed code.

A repo can add `qe-risk.yml` at its root:

    rules:
      - glob: "src/payments/**"
        weight: 5
        tag: money-movement
      - glob: "src/ui/copy/**"
        weight: 1

Rules are checked in order; the first match wins. Without a match we fall back to
keyword heuristics tuned for BFSI code, then to a default of 3.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from pathlib import Path

import yaml

KEYWORD_WEIGHTS: list[tuple[int, str, tuple[str, ...]]] = [
    (5, "money-movement", ("payment", "transfer", "ledger", "settlement", "refund", "upi",
                           "neft", "imps", "rtgs", "wallet", "billing", "invoice", "interest",
                           "loan", "emi")),
    (5, "auth", ("auth", "login", "password", "token", "session", "otp", "mfa", "permission",
                 "rbac", "crypto", "encrypt")),
    (5, "regulatory", ("kyc", "aml", "pii", "gdpr", "consent", "audit", "compliance", "rbi",
                       "sanction", "fraud")),
    (1, "low", ("i18n", "locale", "copy", "styles", "theme", "docs", "readme")),
]
DEFAULT_WEIGHT = 3


@dataclass
class Risk:
    weight: int  # 1 (low) to 5 (high)
    tag: str
    reason: str


class RiskModel:
    def __init__(self, rules: list[dict] | None = None):
        self.rules = rules or []

    @classmethod
    def from_repo(cls, repo: Path, config: Path | None = None) -> RiskModel:
        path = config or repo / "qe-risk.yml"
        if path.exists():
            data = yaml.safe_load(path.read_text()) or {}
            return cls(data.get("rules", []))
        return cls()

    def score(self, path: str) -> Risk:
        for rule in self.rules:
            glob = rule.get("glob", "")
            if fnmatch.fnmatch(path, glob) or fnmatch.fnmatch(path, glob.replace("/**", "/*")):
                return Risk(int(rule.get("weight", DEFAULT_WEIGHT)), rule.get("tag", "custom"),
                            f"qe-risk.yml rule {glob}")
        lower = path.lower()
        for weight, tag, words in KEYWORD_WEIGHTS:
            hit = next((w for w in words if w in lower), None)
            if hit:
                return Risk(weight, tag, f"path mentions '{hit}'")
        return Risk(DEFAULT_WEIGHT, "core", "default weight")
