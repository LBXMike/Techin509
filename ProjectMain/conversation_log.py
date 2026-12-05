"""Conversation logging: every question the bot answers becomes one JSON line.

One file per bot session, in ProjectMain/logs/ (git-ignored: questions can be
personal). Each line is a LogRecord: time, question, answer, citations, every tool
call (name, input, ok, output or error), whether the search check ran, and any model
error. The system prompt and the API key are never written.

Logging must never stop the bot: if a write fails (disk full, no permission), the
error is kept in `failed` and the bot carries on.

Read a log:  each line is JSON, e.g.  python -m json.tool --json-lines <file>
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from pydantic import BaseModel

from .citations import Citation

LOG_DIR = Path(__file__).resolve().parent / "logs"


class ToolCallRecord(BaseModel):
    name: str
    input: dict[str, Any]
    ok: bool
    output: dict[str, Any] | None = None
    error: str | None = None


class LogRecord(BaseModel):
    time: datetime
    question: str
    answer: str
    citations: list[Citation] = []
    removed_citations: list[str] = []
    sources_added: bool = False  # the model cited nothing; "Sources consulted:" was added
    tools: list[ToolCallRecord] = []
    search_check: bool = False
    hit_cap: bool = False
    error: str | None = None  # the model call failed: the answer is the error message


class ConversationLog:
    """Append-only JSON Lines log for one session. The file is created on first write."""

    def __init__(self, folder: Path, now: Callable[[], datetime] = datetime.now) -> None:
        self.now = now
        self.path = Path(folder) / f"{now():%Y-%m-%d_%H%M%S}_{uuid4().hex[:6]}.jsonl"
        self.failed: str | None = None

    def write(self, record: LogRecord) -> bool:
        """Append one record. Returns False (and remembers why) if it couldn't."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(record.model_dump_json() + "\n")
        except OSError as e:
            self.failed = f"could not write {self.path.name}: {e.strerror or e}"
            return False
        return True

    def records(self) -> list[LogRecord]:
        """Read the log back (used by tests and /log)."""
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [LogRecord.model_validate_json(line) for line in lines if line.strip()]
