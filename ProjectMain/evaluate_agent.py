"""Run the agent test set (eval/agent_cases.json) against the REAL model and score it.

    .venv\\Scripts\\python -m ProjectMain.evaluate_agent            # 1 run per question
    .venv\\Scripts\\python -m ProjectMain.evaluate_agent --runs 3   # models vary: repeat

Each question goes through handle_input() in a fresh session, exactly as a user would
type it. Three checks per answer:
- searched: did the bot call search_documents at all?
- found:    did some search return the expected guide section? (rule questions only)
- correct:  does the answer contain the expected fact?
Plus the number of model calls, to see what each answer costs.

Needs an API key: offline, the scripted FakeToolLLM always searches, so the scores
would say nothing about the model's choices.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from ribot.config import get_settings

from .receipt_bot import handle_input, new_session

CASES_PATH = Path(__file__).resolve().parent / "eval" / "agent_cases.json"


def load_cases(path: Path = CASES_PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def run_case(case: dict, folder: Path) -> dict:
    """Ask one question in a fresh session; return what happened."""
    session = new_session(conversations_dir=folder, log_dir=folder / "logs")
    calls = 0
    real_chat = session.bot.chat_fn

    def counting_chat(messages, declarations):
        nonlocal calls
        calls += 1
        return real_chat(messages, declarations)

    session.bot.chat_fn = counting_chat
    answer = handle_input(session, case["question"]).text
    last = session.bot.last_answer
    steps = last.turn.steps if last and last.turn else ()
    searches = [s for s in steps if s.name == "search_documents"]
    return {
        "id": case["id"],
        "kind": case["kind"],
        "searched": bool(searches),
        "found": case["source"] is None
        or any(f"[source: {case['source']}]" in s.result.content() for s in searches),
        "correct": any(want.lower() in answer.lower() for want in case["answer_has"]),
        "calls": calls,
        "answer": " ".join(answer.split()),
    }


def summarize(results: list[dict]) -> str:
    lines = []
    for kind in ("receipt+rule", "rule", "receipt"):
        rows = [r for r in results if r["kind"] == kind]
        if not rows:
            continue
        n = len(rows)
        lines.append(
            f"{kind:<13} n={n:<3} searched {sum(r['searched'] for r in rows)}/{n}  "
            f"found {sum(r['found'] for r in rows)}/{n}  "
            f"correct {sum(r['correct'] for r in rows)}/{n}  "
            f"model calls {sum(r['calls'] for r in rows) / n:.1f} per question"
        )
    total = len(results)
    lines.append(f"{'all':<13} n={total:<3} correct {sum(r['correct'] for r in results)}/{total}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if not get_settings().has_key:
        print("Needs a real API key in .env (offline, the scripted model always searches).")
        return 2
    runs = int(argv[argv.index("--runs") + 1]) if "--runs" in argv else 1
    results = []
    with tempfile.TemporaryDirectory() as folder:
        for run in range(1, runs + 1):
            for case in load_cases():
                r = run_case(case, Path(folder))
                results.append(r)
                marks = "".join(
                    "Y" if r[k] else "-" for k in ("searched", "found", "correct")
                )
                print(f"run {run} {r['id']} {marks} calls={r['calls']}  {r['answer'][:110]}")
    print("\n(marks: searched / found the expected section / answer correct)\n")
    print(summarize(results))
    return 0


if __name__ == "__main__":  # `python -m ProjectMain.evaluate_agent`
    raise SystemExit(main(sys.argv[1:]))
