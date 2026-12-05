"""Make `ProjectMain` and `ribot` importable when running pytest from the repo root."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """Every test runs offline, even when .env has a real key.

    Settings are read on every call (ribot/config.py), so blanking the key here makes
    chat() and chat_tools() use the scripted fakes: no network, no cost, same results.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.delenv("RIBOT_LLM", raising=False)
