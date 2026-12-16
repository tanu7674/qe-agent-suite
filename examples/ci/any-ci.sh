#!/usr/bin/env bash
# Any CI system or your own laptop: needs only Python 3.10+, git and your test tools.
# Usage: BASE_BRANCH=main ./any-ci.sh
set -euo pipefail
base="${BASE_BRANCH:-main}"
pip install --quiet "qe-agents @ git+https://github.com/tanu7674/qe-agent-suite"  # or the .whl file
git fetch origin "$base"
qe-pr-review --check || echo "No AI provider set: the review will be coverage-only."
qe-pr-review --base "origin/$base" --out-dir qe-out
echo "Report: qe-out/review.md"
