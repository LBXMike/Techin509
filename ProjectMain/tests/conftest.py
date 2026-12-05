"""Make `ProjectMain` and `ribot` importable when running pytest from the repo root."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """Every test runs offline, even when .env has a real key, and logs to a temp folder.

    Settings are read on every call (ribot/config.py), so blanking the key here makes
    chat() and chat_tools() use the scripted fakes: no network, no cost, same results.
    LOG_DIR is read when a bot is created, so tests never write to ProjectMain/logs/.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.delenv("RIBOT_LLM", raising=False)
    monkeypatch.delenv("RECEIPTS_PATH", raising=False)  # always the repo's sample receipts
    monkeypatch.setattr("ProjectMain.conversation_log.LOG_DIR", tmp_path / "logs")
