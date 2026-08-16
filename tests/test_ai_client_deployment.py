"""Deployment resolution precedence for app.ai_client._ensure_loaded().

Regression coverage for the bug where the code only ever read the
AI_DEPLOYMENT env var, silently ignoring AZURE_DEPLOYMENT_NAME /
AZURE_OPENAI_DEPLOYMENT_NAME set in .env — so a .env configured for
gpt-4o-mini still ran every AI call on the slow reasoning-model default
(gpt-5-mini).
"""
import os

import pytest

from app import ai_client


@pytest.fixture(autouse=True)
def _reset_ai_client_state(monkeypatch):
    """Each test gets a clean _ensure_loaded() (module-level cache reset) and
    no real .env file on disk, so only the env vars each test sets apply."""
    monkeypatch.setattr(ai_client, "dotenv_values", None)
    monkeypatch.setattr(ai_client, "_ENV_PATH", "/nonexistent/.env")
    for key in (
        "AI_DEPLOYMENT",
        "AZURE_DEPLOYMENT_NAME",
        "AZURE_OPENAI_DEPLOYMENT_NAME",
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://example.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "fake-key")
    ai_client._state["loaded"] = False
    ai_client._state["env"] = {}
    ai_client._state["client"] = None
    ai_client._state["deployment"] = None
    ai_client._state["disabled"] = False
    yield
    ai_client._state["loaded"] = False


def test_default_deployment_is_gpt4o_mini_when_nothing_set():
    ai_client._ensure_loaded()
    assert ai_client._state["deployment"] == "gpt-4o-mini"


def test_azure_openai_deployment_name_is_read(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "my-4o-mini")
    ai_client._ensure_loaded()
    assert ai_client._state["deployment"] == "my-4o-mini"


def test_azure_deployment_name_is_read(monkeypatch):
    monkeypatch.setenv("AZURE_DEPLOYMENT_NAME", "another-4o-mini")
    ai_client._ensure_loaded()
    assert ai_client._state["deployment"] == "another-4o-mini"


def test_ai_deployment_wins_over_azure_deployment_name(monkeypatch):
    monkeypatch.setenv("AI_DEPLOYMENT", "explicit-override")
    monkeypatch.setenv("AZURE_DEPLOYMENT_NAME", "should-lose")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "should-also-lose")
    ai_client._ensure_loaded()
    assert ai_client._state["deployment"] == "explicit-override"


def test_azure_deployment_name_wins_over_azure_openai_deployment_name(monkeypatch):
    monkeypatch.setenv("AZURE_DEPLOYMENT_NAME", "wins")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_NAME", "loses")
    ai_client._ensure_loaded()
    assert ai_client._state["deployment"] == "wins"


def test_default_deployment_constant_is_not_the_slow_reasoning_model():
    # Regression guard: gpt-5-mini added ~15-40s of reasoning latency per
    # call and was never intentionally selected — the .env always pointed at
    # gpt-4o-mini via AZURE_DEPLOYMENT_NAME, which the code just didn't read.
    assert ai_client._DEFAULT_DEPLOYMENT == "gpt-4o-mini"
