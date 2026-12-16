"""Where the AI model runs. No Claude app is needed for any of these.

The reviewer talks to the model through the Claude Agent SDK, which ships its own
engine inside the pip package. It only needs credentials for one of these providers:

    anthropic  ANTHROPIC_API_KEY, or CLAUDE_CODE_OAUTH_TOKEN for personal use
    bedrock    AWS credentials (profile, role, access keys or AWS_BEARER_TOKEN_BEDROCK)
    vertex     Google Cloud credentials plus ANTHROPIC_VERTEX_PROJECT_ID
    foundry    Azure: ANTHROPIC_FOUNDRY_RESOURCE plus an API key or Entra ID sign-in
    gateway    your company's LLM gateway at ANTHROPIC_BASE_URL
    none       no AI at all: coverage-only review
"""

from __future__ import annotations

import os
from dataclasses import dataclass

PROVIDERS = ("auto", "anthropic", "bedrock", "vertex", "foundry", "gateway", "none")

_SWITCH = {
    "bedrock": "CLAUDE_CODE_USE_BEDROCK",
    "vertex": "CLAUDE_CODE_USE_VERTEX",
    "foundry": "CLAUDE_CODE_USE_FOUNDRY",
}


@dataclass
class Provider:
    name: str
    env: dict[str, str]      # extra variables for the model engine
    problem: str | None      # why it cannot run, or None when it looks ready

    @property
    def ready(self) -> bool:
        return self.name != "none" and self.problem is None


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


def detect(env: dict[str, str] | None = None) -> str:
    """Pick a provider from the environment, the same way the engine would."""
    env = dict(os.environ) if env is None else env
    for name, switch in _SWITCH.items():
        if _truthy(env.get(switch)):
            return name
    if env.get("ANTHROPIC_BASE_URL"):
        return "gateway"
    if env.get("ANTHROPIC_API_KEY") or env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return "anthropic"
    if env.get("ANTHROPIC_FOUNDRY_RESOURCE") or env.get("ANTHROPIC_FOUNDRY_BASE_URL"):
        return "foundry"
    if env.get("ANTHROPIC_VERTEX_PROJECT_ID"):
        return "vertex"
    if env.get("AWS_BEARER_TOKEN_BEDROCK"):
        return "bedrock"
    return "none"


def resolve(choice: str = "auto", env: dict[str, str] | None = None) -> Provider:
    env = dict(os.environ) if env is None else env
    name = detect(env) if choice == "auto" else choice
    if name not in PROVIDERS or name == "auto":
        raise ValueError(f"unknown provider {choice!r}; pick one of {', '.join(PROVIDERS)}")

    extra: dict[str, str] = {}
    problem: str | None = None
    if name in _SWITCH:
        extra[_SWITCH[name]] = "1"

    if name == "anthropic":
        if not (env.get("ANTHROPIC_API_KEY") or env.get("CLAUDE_CODE_OAUTH_TOKEN")):
            problem = "set ANTHROPIC_API_KEY (or CLAUDE_CODE_OAUTH_TOKEN)"
    elif name == "vertex":
        if not env.get("ANTHROPIC_VERTEX_PROJECT_ID"):
            problem = "set ANTHROPIC_VERTEX_PROJECT_ID (and CLOUD_ML_REGION, default global)"
        extra.setdefault("CLOUD_ML_REGION", env.get("CLOUD_ML_REGION") or "global")
    elif name == "foundry":
        if not (env.get("ANTHROPIC_FOUNDRY_RESOURCE") or env.get("ANTHROPIC_FOUNDRY_BASE_URL")):
            problem = "set ANTHROPIC_FOUNDRY_RESOURCE to your Azure resource name"
    elif name == "gateway":
        if not env.get("ANTHROPIC_BASE_URL"):
            problem = "set ANTHROPIC_BASE_URL to your company's LLM gateway"
    elif name == "none":
        problem = "no AI provider configured"
    # bedrock: AWS credentials come from the normal AWS chain (profile, role, keys),
    # which we cannot check cheaply here, so we let the engine report any problem.
    return Provider(name, extra, problem)
