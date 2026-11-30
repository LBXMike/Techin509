# ProjectMain: ReceiptBot (Project 2 and later work)

Project 2 continues the [Project 1 ReceiptBot](../README.md#project-1-receiptbot-my-assistant).
**Everything for Project 2 and later work (including [Week 8 retrieval](#6-week-8-document-retrieval)) is in this `ProjectMain/` folder.** Project 1's files were not changed, so
they can still be graded as submitted. Project 2 reuses two Project 1 pieces as-is:
the assistant profile (`ribot/receipt_profile.py`) and the starter `ChatBot` class (`ribot/chatbot.py`).

Run from the repository root (offline, no API key needed):

```text
python -m ProjectMain.receipt_bot          # chat with ReceiptBot (now with /save and /load)
python -m pytest ProjectMain/tests         # run all tests here (125 tests)
```

**Study guide:** [STUDY_GUIDE.md](../STUDY_GUIDE.md) (in the main folder) explains every function in Projects 1 and 2 and
each Python technique they use, tagged by where it appears in the course.

## Where each requirement is

| Requirement | Where |
|---|---|
| Identify repeated or tightly coupled logic | [What I found](#1-what-i-found-in-the-project-1-code) below |
| Refactor into functions with clear inputs, outputs, responsibilities; keep memory | [`receipt_bot.py`](receipt_bot.py), [`receipts.py`](receipts.py), [function contracts](#2-function-contracts) below |
| Error handling for invalid input / malformed data | Malformed receipts file: [`receipts.py`](receipts.py). Corrupted or unsafe conversation files: [`conversation_store.py`](conversation_store.py). Empty and too-long input: `validate_input()` |
| Serialize a conversation and read it back | `/save` and `/load` commands; [`conversation_store.py`](conversation_store.py) |
| Tests | [`tests/`](tests/): 68 tests for refactored functions, memory, save/load round trips, and malformed files |
| One design choice and one limitation | [Design choices](#3-design-choices) and [Limitations](#4-limitations) below |

## Example session

```text
you > My name is Mike.
bot > Nice to meet you, Mike! ...
you > /save demo
bot > Saved 2 message(s) to conversations/demo.json.
you > /exit

(program restarted)

you > /load demo
bot > Loaded 2 message(s) from conversations/demo.json.
you > What is my name?
bot > You told me earlier — your name is Mike. ...
you > /load ../etc
bot > Not loaded: Invalid name '../etc'. Use 1-40 letters, numbers, '-' or '_' (no spaces or dots).
```

## 1. What I found in the Project 1 code

| # | Problem in Project 1 | Why it matters | Fix in Project 2 |
|---|---|---|---|
| 1 | **Commands were defined twice**: once in a `COMMANDS` dict (for `/help`) and again in an `if cmd == ...` chain in `handle_input()`. | Adding a command took two edits, and the help text could drift from what actually works. | One table, `COMMANDS`, maps each name to a description *and* a handler function. `/help` is generated from it. |
| 2 | **`handle_input()` did three jobs**: checking input, running commands, and talking to the model. | Hard to test or change one part without the others. | Split into `validate_input()`, `parse_command()`, one `cmd_*()` handler per command, and `ask()`. `handle_input()` only routes. |
| 3 | **Receipts were re-read from disk** every time the prompt was built and every time `/receipts` ran, using a hard-coded path. | The bot was tied to one file; tests could not supply different data. | Receipts load once in `new_session()` and are stored in a `Session`. Tests pass their own receipts and a temporary save folder. |
| 4 | **The receipt loader trusted the file.** A missing field caused a `KeyError` deep inside formatting code. | A typo in the data crashed the program with a confusing traceback. | `validate_receipts()` checks every field and raises `ReceiptDataError` naming the receipt and field. `main()` prints it and exits cleanly. |
| 5 | **The starter `ChatBot` keeps the conversation twice** (`history` and `logger.turns`), and `reset()` only clears `history`. | Two copies of memory can disagree. | Project 2 treats `bot.history` as the single source of truth; save/load and `/history` use only that. (The starter class was left unchanged; see limitations.) |

## 2. Function contracts

Each function has one job. Functions that can fail raise a specific error type; only the command
handlers and `main()` turn errors into messages for the user.

| Function | Input | Output | Raises |
|---|---|---|---|
| `receipts.load_receipts(path)` | path to JSON file | list of validated receipts | `ReceiptDataError` (missing file, bad JSON, missing/invalid fields) |
| `receipts.validate_receipts(data)` | parsed JSON | the same list | `ReceiptDataError` |
| `receipt_bot.new_session(receipts=None, conversations_dir=...)` | optional receipts and save folder | `Session` with a bot whose history is `[system message]` | `ReceiptDataError` if receipts must be loaded and are bad |
| `receipt_bot.validate_input(raw)` | raw text typed by user | cleaned text | `InvalidInputError` (empty, over 500 characters) |
| `receipt_bot.parse_command(text)` | `"/save october"` | `("/save", "october")` | — |
| `receipt_bot.handle_input(session, raw)` | session, raw text | `Reply(text, keep_running)` | never; all errors become a reply |
| `receipt_bot.restore_turns(session, turns)` | session, saved turns | none; history becomes `[current system message] + turns` | — |
| `conversation_store.conversation_path(name, folder)` | short name | `folder/name.json` | `ConversationFileError` (unsafe name) |
| `conversation_store.save_conversation(history, path)` | full history, path | path written | `OSError` if the disk write fails |
| `conversation_store.load_conversation(path)` | path | list of user/assistant turns | `ConversationFileError` (missing, bad JSON, wrong version, bad messages) |

**Memory behavior is preserved:** every question still goes through `ChatBot.reply()`, which appends
the question and answer to `history` and sends the whole list to the model. Tests confirm the bot
recalls earlier turns before and after a save/load, including in a brand-new session.

## 3. Design choices

**Save only the conversation, not the system prompt.** A saved file holds just the user and assistant
turns. On `/load`, they are placed behind a freshly built system message (the current profile and receipts).
- *Why:* files stay small and readable, and a loaded conversation always follows the current rules and
  receipts. It also blocks a hand-edited file from slipping in new instructions: `load_conversation()`
  rejects any message whose role is not `user` or `assistant`.

**One command table.** `COMMANDS` holds each command's description and handler together, so `/help`
can never list a command that doesn't exist, and adding a command is one entry plus one function.

**Fail without losing work.** If `/load` fails (missing file, corrupted JSON, wrong format), the
current conversation is left exactly as it was. Invalid input and commands are never added to history.

**Safe file names.** `/save` and `/load` accept only letters, numbers, `-` and `_`, so a name like
`../outside` cannot write or read files outside `ProjectMain/conversations/`. That folder is ignored by
Git because saved conversations could contain personal questions.

## 4. Limitations

- **A loaded conversation may not match changed receipts.** Because the system prompt is rebuilt from
  the *current* receipts, an old answer in a loaded conversation (for example, "milk was $3.49") can
  disagree with the receipts if the data file was edited since the save. The file records `saved_at`
  but not which receipts were used.
- **History grows without limit.** Every turn is sent to the model each time. A very long conversation
  will eventually exceed the model's context window; there is no trimming or summarizing yet.
- **All receipts go into the prompt.** This works for 3 receipts and 15 items, but would not scale to
  hundreds of receipts; that would need the retrieval (search) approach from later weeks.
- **Saves overwrite without asking.** `/save october` replaces an existing `october.json` silently,
  and saved files are plain, unencrypted JSON.
- **The starter `ChatBot` still has two copies of memory.** Its `logger.turns` is not cleared by
  `reset()` or updated by `/load`. Project 2 never reads the logger, but the class itself was not fixed
  because it belongs to the course starter.
- **Offline mode doesn't really read receipts.** Without an API key, the stand-in model gives
  placeholder answers (it only demonstrates memory with "my name is ..."). Real answers need a key in `.env`.

## 5. Week 7 studio: steering check (issue #1)

*Added by Florence (studio developer).* Before a question reaches the model, `handle_input()` now checks
whether it is about the receipts. Off-topic questions get a steering message built from the receipts data
(the store names and two example questions), and are not sent to the model or saved to history. Questions
that mention a card get a fixed reply, "I don't store card information for safety reasons.", for the same
reasons.

A question counts as on topic if it contains a store name, a receipt date, an item's noun (the part of the
item name before the first comma, so "eggs" but not "large"), or a general receipt word such as "total" or
"spend". Two more cases pass: questions with "my name" (so the memory demo keeps working), and follow-ups
such as "How much was that?" when the question just before was on topic and the new one contains a cue word
(that, it, this, those, these, them, one). New tests: `tests/test_p2_steering.py`.

**Limitation:** matching is by exact words, so "egg" doesn't match "Eggs" and "October 8" doesn't match
2026-10-08. A cue word can also let an unrelated question through right after a receipt question, and
follow-ups only look back one question.

**Follow-up fixes (Mike):** "pay", "item", "store" and "shop" (and their forms) now count as receipt words,
so questions like "How much did I pay?" reach the model. A card question about *how* a receipt was paid
("Did I pay with a card at Walmart?") now reaches the model, because the receipts record the payment method.
Questions asking for card details (number, PIN, CVV, expiration) still get the fixed card reply.

## 6. Week 8: document retrieval

ReceiptBot can now search a small document collection and show where each result came from.
Everything runs offline, with no API key:

```text
python -m ProjectMain.retrieval "How long do we keep grocery receipts?"   # one search
python -m ProjectMain.evaluate_retrieval                                  # all results below
python -m ProjectMain.evaluate_retrieval --tune                           # how the threshold was chosen
python -m ProjectMain.receipt_bot                                         # then: /search [question]
```

| Requirement | Where |
|---|---|
| Small, non-sensitive corpus | [`documents/`](documents/): 6 synthetic household guides, plus the 3 synthetic receipts. 9 documents, 35 chunks |
| Chunking strategy and tradeoffs | [`corpus.py`](corpus.py), [Chunking](#chunking) |
| Retrieval with source metadata | [`retrieval.py`](retrieval.py), `/search` in [`receipt_bot.py`](receipt_bot.py) |
| 3+ representative questions and 1 out-of-domain | [Example questions](#example-questions) |
| Golden set of 10+ questions with expected sources | [`eval/golden_set.json`](eval/golden_set.json) (20 questions: 15 answerable, 5 not) |
| Measured results | [Results](#results), full output in [`eval/results.txt`](eval/results.txt) |

### Chunking

**One chunk is one complete idea.** Each receipt is one chunk. Each `## ` section of a guide is one chunk,
tagged with its file name, title, and heading. Sections over 120 words are split between sentences, with
one sentence of overlap. (No section is that long today; the tests cover this case.)

| Choice | Gain | Cost |
|---|---|---|
| Whole receipt, not one chunk per item | "How much was the milk at Walmart?" finds the item, store, date, and total together | Results show all 5 items; long receipts would need splitting |
| Split on headings, not every 300 characters | Never cuts a sentence or joins two topics; the heading is a readable citation | Depends on well-organized documents; chunk sizes vary |
| Overlap only when a section is too long | No duplicate text in the results | An answer spread over two sections comes back as two chunks |
| Hidden "ask-words" on receipts (spend, bought, cost...) | "How much did I spend" matches a receipt that only says "Total" | Hand-picked words that need upkeep |

### How search works

- **BM25 score sets the order.** It is keyword matching where rare words count more. Dates are normalized,
  so `10/8/26`, `October 8`, and `2026-10-08` match. Simple endings are trimmed (opened, opening, open).
- **Coverage decides whether to answer.** Coverage is the share of the question's important words found in a
  chunk. Below 0.40, search returns nothing. A pure ranking always returns *something*, even for "capital of France".
- Each result has its rank, chunk ID, document title, section, score, coverage, and text.

### Example questions

| Question | Top result | Correct? |
|---|---|---|
| How much did I spend on 10/1/26? | `receipts.json#R1` (Walmart, total $20.11) | Yes |
| How long should I hold on to grocery receipts? | `receipt_filing.md#how-long-to-keep-them` (90 days) | Yes |
| How many days do we give ourselves to return something? | `returns_refunds.md#deadline-we-set-ourselves` (21 days) | Yes |
| What is the capital of France? *(out of domain)* | No results | Yes |
| How much did I spend at Costco? *(sounds in domain)* | No results | Yes |
| The ink on my receipt is disappearing. What now? | No results; should be `checking_receipts.md#faded-print` | **No** |

### Results

A result counts only if it comes from the right file **and** contains the text that answers the question.

| | hit@1 | recall@3 | MRR | Unanswerable refused | Answerable wrongly refused |
|---|---|---|---|---|---|
| v1, golden set (first run) | 60% | 67% | 0.62 | 5/5 | 4/15 |
| v2, golden set | 53% | 73% | 0.62 | 5/5 | 3/15 |
| v1, fresh set | 44% | 44% | 0.44 | 3/4 | 3/9 |
| **v2, fresh set** | **56%** | **56%** | **0.56** | **3/4** | **3/9** |

**Why two sets.** The golden set was written before any search code, and the threshold was chosen on a
separate [tuning set](eval/tuning_set.json). The first run showed general problems ("get" was treated as an
important word; "opened" did not match "opening"). Fixing them after seeing golden failures means the golden
set can no longer judge v2 fairly. So the [fresh set](eval/fresh_set.json) was written **before** the fix.
**The bold row is the fairest estimate of the current version.**

**Compared with alternatives** (v2, same documents, each with its own threshold from the tuning set):

| Variant | Golden recall@3 | Fresh recall@3 |
|---|---|---|
| **BM25 + section chunks (used)** | **73%** | **56%** |
| BM25 + section chunks, no ask-words | 60% | 44% |
| BM25 + fixed 300/50 character chunks | 67% | 44% |
| Course offline embedder + section chunks | 27% | 0% |
| Course offline embedder + fixed chunks | 33% | 0% |

The gap between section and fixed chunks is one question on each set, so it is weak evidence. The offline
embedder is penalized by the threshold, but it also trails with no threshold (60% golden, 44% fresh).

### What fails, and why

- **Different wording (g13, g15, f08, f09).** "Ink is disappearing" shares no useful words with "Faded print".
  Keyword search cannot connect them. A real embedding model is the likely fix; it has not been tested here.
- **The threshold is a tradeoff (g10, g12, f04).** These answers were found, then refused for low coverage.
  With no threshold, golden recall@3 rises to 87% and fresh to 67%, but only 3/5 and 1/4 unanswerable
  questions are refused. For a bot that must never invent a purchase, I chose to refuse more often.
- **Related topic, missing fact (f13).** "How long is the dishwasher warranty?" returns the warranty-receipt
  rule. Word overlap cannot tell that the dishwasher is not mentioned.
- **Irregular words (f03).** "Pay" does not match "paid", so a question about card payments misses the receipts.
- **Small, self-written test.** One author wrote the documents and the questions, and one question moves the
  fresh score by 11 points. Dates also ignore the year, which is safe only while all receipts are from 2026.
- **`/search` only finds documents.** It does not write answers. The chat model still gets all receipts in its
  prompt and does not see the guides. Connecting search to the model (the Week 8 agent loop) is the next step,
  along with treating retrieved text as data, not instructions.
