# Run the PR Test Gap Reviewer anywhere

Designed by Tanu, built with help from Claude.

You do **not** need the Claude app. There are three ways to use the reviewer, from
most automatic to most manual.

| Way | What you need | Good for |
|---|---|---|
| 1. Command-line tool `qe-pr-review` | Python 3.10+, git, and AI credentials (optional) | Laptops, any CI system, containers |
| 2. Plain instructions file `portable/AGENTS.md` | Any AI coding assistant | Teams that already use Copilot, Cursor, Codex, Gemini CLI and so on |
| 3. GitHub Action | A GitHub repo | Automatic review on every pull request |

## 1. Command-line tool

### Install

Pick one:

```bash
pip install qe_agents-0.1.0-py3-none-any.whl                              # the shared file
pip install "qe-agents @ git+https://github.com/tanu7674/qe-agent-suite"  # needs repo access
```

The AI engine comes inside the pip package. You do not install Claude Code, Node.js or
any app. Use `pipx install ...` instead of `pip install ...` to keep it separate from
your project.

### Choose where the AI runs

Run `qe-pr-review --check` to see what it found. Set the variables for **one** of these:

| Provider | Set these | Model |
|---|---|---|
| Anthropic API | `ANTHROPIC_API_KEY` | default `claude-opus-5-5` |
| Amazon Bedrock | `CLAUDE_CODE_USE_BEDROCK=1`, `AWS_REGION`, and normal AWS credentials (profile, role, keys or `AWS_BEARER_TOKEN_BEDROCK`) | default works; or pass `--model` with your inference profile |
| Google Vertex AI | `CLAUDE_CODE_USE_VERTEX=1`, `ANTHROPIC_VERTEX_PROJECT_ID`, `CLOUD_ML_REGION` (default `global`), and gcloud credentials | default works |
| Microsoft Foundry | `CLAUDE_CODE_USE_FOUNDRY=1`, `ANTHROPIC_FOUNDRY_RESOURCE`, and `ANTHROPIC_FOUNDRY_API_KEY` or `az login` | `--model <your deployment name>` |
| Company LLM gateway | `ANTHROPIC_BASE_URL` (and `ANTHROPIC_AUTH_TOKEN` if the gateway needs it) | ask your gateway team |
| No AI | nothing | coverage-only review, free |

You can also force one with `--provider bedrock` (or `anthropic`, `vertex`, `foundry`,
`gateway`, `none`). If no provider is ready, the tool does not fail: it gives a
coverage-only review and says so in the report.

Corporate proxy? Set `HTTPS_PROXY` as usual.

### Run

```bash
git fetch origin main
qe-pr-review --base origin/main            # full review, spend capped at $3
qe-pr-review --base origin/main --dry-run  # no AI, free
```

Results: `qe-out/review.md` (the report), `qe-out/review.json` (for tools),
`qe-out/verified-tests.txt` (new tests that passed the check).

### CI examples

Ready-to-copy files in `examples/ci/`:

- `gitlab-ci.yml` for GitLab merge requests (can post the report as an MR note)
- `Jenkinsfile` for Jenkins multibranch pipelines
- `azure-pipelines.yml` for Azure DevOps pull requests
- `any-ci.sh` for anything else (Bitbucket, TeamCity, CircleCI, a laptop)

Each one installs the tool, fetches the target branch and runs the review. Add your
project's own "install test dependencies" step where the comment says so.

## 2. Plain instructions for any AI assistant

`portable/AGENTS.md` holds the full review method in plain words. It does not call any
Claude feature. Put it where your assistant reads instructions:

| Assistant | Where to put it |
|---|---|
| Codex, Cursor, GitHub Copilot coding agent, and other tools that read `AGENTS.md` | `AGENTS.md` at the repo root |
| GitHub Copilot chat | `.github/copilot-instructions.md` |
| Gemini CLI | `GEMINI.md` |
| Claude Code | `.claude/skills/pr-test-gap-reviewer/SKILL.md` (use `skills/...` from this repo) |
| Any chat assistant | paste the file into the chat, then paste your diff |

Then ask: "Review my changes against main for test gaps."

The command-line tool is still the most reliable option, because it checks every new
test by running it against the old code and the new code. With instructions only, the
assistant follows the same steps but you depend on it to run them.

## 3. GitHub Action

See the main README. The Action now has a `provider` input, so it also works with
Bedrock, Vertex AI, Foundry or a gateway: set that provider's variables as job `env`
(for AWS, `aws-actions/configure-aws-credentials` works).
