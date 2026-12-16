import pytest

from qe_agents.pr_gap_reviewer import cli, providers


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, "none"),
        ({"ANTHROPIC_API_KEY": "x"}, "anthropic"),
        ({"CLAUDE_CODE_OAUTH_TOKEN": "x"}, "anthropic"),
        ({"CLAUDE_CODE_USE_BEDROCK": "1", "ANTHROPIC_API_KEY": "x"}, "bedrock"),
        ({"CLAUDE_CODE_USE_VERTEX": "true"}, "vertex"),
        ({"ANTHROPIC_VERTEX_PROJECT_ID": "p"}, "vertex"),
        ({"ANTHROPIC_FOUNDRY_RESOURCE": "r"}, "foundry"),
        ({"AWS_BEARER_TOKEN_BEDROCK": "t"}, "bedrock"),
        ({"ANTHROPIC_BASE_URL": "https://llm.example.com"}, "gateway"),
    ],
)
def test_detect(env, expected):
    assert providers.detect(env) == expected


def test_resolve_sets_engine_switch_and_reports_missing_settings():
    vertex = providers.resolve("vertex", {})
    assert vertex.env["CLAUDE_CODE_USE_VERTEX"] == "1"
    assert vertex.env["CLOUD_ML_REGION"] == "global"
    assert not vertex.ready and "ANTHROPIC_VERTEX_PROJECT_ID" in vertex.problem

    foundry = providers.resolve("foundry", {"ANTHROPIC_FOUNDRY_RESOURCE": "acme"})
    assert foundry.ready and foundry.env == {"CLAUDE_CODE_USE_FOUNDRY": "1"}

    assert not providers.resolve("anthropic", {}).ready
    assert providers.resolve("bedrock", {}).ready  # AWS chain is checked by the engine
    with pytest.raises(ValueError):
        providers.resolve("openai", {})


def test_check_flag(monkeypatch, capsys):
    for var in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_BASE_URL",
                "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
                "ANTHROPIC_VERTEX_PROJECT_ID", "ANTHROPIC_FOUNDRY_RESOURCE",
                "AWS_BEARER_TOKEN_BEDROCK"):
        monkeypatch.delenv(var, raising=False)
    assert cli.main(["--check"]) == 2
    assert "coverage-only" in capsys.readouterr().out
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert cli.main(["--check"]) == 0
    assert "anthropic (ready)" in capsys.readouterr().out
