"""No secrets in the repository: fails if a key or a .env file is ever committed.

Checks the files Git tracks (what would be pushed), not the working folder, so a
local .env with a real key is fine as long as it stays git-ignored.
"""

import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# API-key shapes: OpenAI/OpenRouter (sk-...), Anthropic (sk-ant-...), GitHub, AWS.
KEY_PATTERNS = re.compile(
    r"sk-(?:or-v1-|ant-|proj-)?[A-Za-z0-9_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|AKIA[0-9A-Z]{16}"
)


def tracked_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True,
                             check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git is not available")
    return out.stdout.splitlines()


def test_no_env_file_is_tracked():
    env_files = [f for f in tracked_files() if Path(f).name == ".env"]
    assert env_files == []


def test_env_and_logs_are_git_ignored():
    for path in (".env", "ProjectMain/logs/x.jsonl", "ProjectMain/conversations/x.json",
                 "data/my_receipts/receipts.json"):
        result = subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO)
        assert result.returncode == 0, f"{path} is not git-ignored"


def test_no_api_keys_in_tracked_files():
    found = []
    for name in tracked_files():
        path = REPO / name
        if not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in KEY_PATTERNS.finditer(text):
            found.append(f"{name}: {match.group()[:8]}...")
    assert found == []
