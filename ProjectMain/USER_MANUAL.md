# ReceiptBot User Manual

ReceiptBot answers questions about your saved receipts (Walmart, Target, Safeway) and your household guides:
keeping receipts, returns and refunds, food storage, budget categories, checking receipts, and shopping
routine. It runs in a terminal. For guide questions it searches the documents itself and tells you which one
it used.

## 1. One-time setup

### 1.1 Use the project's Python (the most common cause of crashes)

Your computer has two Pythons. Only the project's virtual environment (`.venv`) has the `openai` package
the bot needs to reach the model. With the other one, every question fails with
*"this Python doesn't have the 'openai' package"*.

In VS Code:

1. Press **Ctrl+Shift+P**, type **Python: Select Interpreter**, and choose the one that shows **`.venv`**.
2. Close the terminal (trash-can icon) and open a new one with **Ctrl+`**. The prompt should now start
   with `(.venv)`.

If you skip this, always start the bot with the full path, `.venv\Scripts\python`, as shown in section 2.

### 1.2 Set up the API key in `.env`

The `.env` file in the repository folder holds your key. Never commit it or paste it anywhere.

For an **OpenRouter** key (it starts with `sk-or-`), all three lines are needed:

```text
OPENAI_API_KEY=sk-or-...your key...
OPENAI_BASE_URL=https://openrouter.ai/api/v1
CHAT_MODEL=openai/gpt-4o-mini
```

For an **OpenAI** key (starts with `sk-` but not `sk-or-`), only `OPENAI_API_KEY` is needed.

**No key?** Leave `OPENAI_API_KEY=` empty. The bot then runs offline with a stand-in model: commands and
search work, but answers are just quotes from the top search result.

### 1.3 Optional: use your own receipts

The bot reads the 3 sample receipts in `data/receipts/receipts.json`. To use your own, keep them **outside
the repository** (or in `data/my_receipts/`, which Git ignores) and add one line to `.env`:

```text
RECEIPTS_PATH=C:/Users/you/Documents/my_receipts.json
```

The file must have the same shape as the sample file (a `receipts` list; each receipt with `id`, `store`,
`date`, `items`, `subtotal`, `tax`, `total` and `payment`). If something is missing, the bot won't start and
the message names the receipt and field to fix. Never put card numbers in the file: record only "card" or
"cash".

### 1.4 Optional: run a local model with Ollama

Instead of an online model, ReceiptBot can use a model running on your own computer with
[Ollama](https://ollama.com): free, works offline, and your questions never leave the machine. It is
**slower and makes more mistakes** than `gpt-4o-mini` (see "Local vs online" below).

1. Install Ollama and download a model that can use tools (about 2 GB, once):
   ```text
   ollama pull qwen2.5:3b
   ```
2. Add two lines to `.env`. Your online-model lines can stay; `RIBOT_LLM=ollama` takes priority:
   ```text
   RIBOT_LLM=ollama
   OLLAMA_MODEL=qwen2.5:3b
   ```
3. Start the bot as usual. The first line tells you which model is answering:
   `ReceiptBot is ready (local Ollama model qwen2.5:3b at http://localhost:11434).`

To go back to the online model, put `#` in front of `RIBOT_LLM=ollama`.

**Local vs online.** On 10 new questions, 2 runs each, same bot:

| | Correct | Time per question |
|---|---|---|
| `gpt-4o-mini` (online) | 18 of 20 | about 2.6 seconds |
| `qwen2.5:3b` (local, RTX 5060 laptop GPU) | 21 of 40 | about 7.7 seconds |

The local model sometimes skips the search and answers from general knowledge (for example "eggs are good
for 12 weeks"; the guide says 3 to 5), and sometimes gives up on budget questions. Check its answers with
`/trace`. Models that can't use tools (such as `gemma3:1b`) don't work at all.

A bigger local model, `qwen2.5:7b` (4.7 GB), did better than the 3B (17 of 24 vs 14 of 24 on another new set)
but still trailed `gpt-4o-mini` (24 of 24) and took about 11.5 seconds per answer. **Both local models said a
58-day-old receipt was still within the 21-day return deadline.** For date and deadline questions, use the
online model, or check the `days_since` line in `/trace`.

## 2. Starting and stopping

From the repository folder (`H-TECHIN509-2026`, the one that contains `ProjectMain`):

```text
.venv\Scripts\python -m ProjectMain.receipt_bot
```

If you set the interpreter in 1.1 and your prompt shows `(.venv)`, `python -m ProjectMain.receipt_bot`
works too.

You'll see `ReceiptBot is ready.` and a `you >` prompt. Type a question and press Enter.

To quit, type `/exit`, or press **Ctrl+C**.

## 3. Asking questions

Just type in plain English. Some examples that work well:

| Kind | Example |
|---|---|
| Receipts | How much was the milk at Walmart? |
| | What was my total at Target on 2026-10-08? |
| | Did I pay with a card at Safeway? |
| Household guides | How long should I keep grocery receipts? |
| | How many days do we give ourselves to return something? |
| | The ink on my receipt is fading. What should I do? |
| Dates | How many days ago did I shop at Target? |
| Budget | Am I over budget on anything this month? |
| | How much of my grocery budget is left? |
| What it knows | Which documents do you have? |
| Follow-ups | How much was that? (right after a receipt question) |

Example:

```text
you > How much was the milk at Walmart?
bot > The milk at Walmart was $3.49. This is from Receipt R1, dated 2026-10-01.
```

### Sources

Answers name their sources, like `[source: returns_refunds.md#deadline-we-set-ourselves]` (a guide
section), `[source: receipts.json#R1]` (a receipt) or `[source: budget_categories.md]` (budget check).

The bot checks these itself: a source is shown only if the bot actually looked it up while answering, so it
can't point you to a document that doesn't exist. If the model forgot to cite, you'll see
**Sources consulted:** instead. Those are the sections it looked at, which may include some it didn't need.

Budget numbers are **before tax**, because the receipts don't record which items are taxable.

### What it will not do

- **Off-topic questions** ("What's the capital of France?") get a short message listing what it can help with.
  They are not sent to the model.
- **Card details** (number, PIN, CVV) are never given: *"I don't store card information for safety reasons."*
  Asking *how* you paid is fine.
- **Facts it can't find.** It says it doesn't know rather than guess.

## 4. Commands

Type these at the `you >` prompt:

| Command | What it does |
|---|---|
| `/help` | List the commands |
| `/receipts` | List the receipts the bot can see |
| `/search [question]` | Show the matching document sections with scores and sources, without asking the model |
| `/trace` | Show which tools the bot used for its last answer, and what they returned |
| `/history` | Show the conversation the model sees |
| `/log` | Show where this session's log file is, and how many questions it holds |
| `/save [name]` | Save the conversation (default name `latest`) to `ProjectMain/conversations/` |
| `/load [name]` | Load a saved conversation and continue it |
| `/reset` | Clear the conversation and start over |
| `/exit` | Quit |

`/trace` is the best way to see what the bot did. If it shows *Search check*, the bot first answered
without looking at the documents and was sent back to check them; that is normal. For example:

```text
you > /trace
bot > Tools used for the last answer:
  1. search_documents({'query': 'return policy'}) -> No relevant documents found ...
  2. search_documents({'query': 'return window'}) -> [source: returns_refunds.md#deadline-we-set-ourselves] ...
```

## 5. Getting better answers

- **Use the words the guides use.** Search matches exact words. "Faded print" works better than
  "disappearing ink", and "return deadline" works better than "return policy". The bot retries with other
  words, but not always.
- **Date questions: check the math.** The bot looks up household rules reliably now, but it sometimes
  compares dates in its head instead of counting. For "Should I still have this receipt?", look at the
  number of days in `/trace` (the `days_since` line), or ask "How many days ago was that?" first.
- **Check with `/trace`** whenever an answer looks wrong or has no source. If it shows no
  `search_documents` call, the answer did not come from your guides.
- **Long conversations:** the model sees only the last 10 questions and answers. Use `/reset` when you change topics.

## 6. Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| *Can't reach the model: this Python doesn't have the 'openai' package* | Started with the wrong Python | Section 1.1, or start with `.venv\Scripts\python` |
| *Can't reach the model: the API key was rejected (401)* | Wrong key, or an OpenRouter key without `OPENAI_BASE_URL` | Section 1.2. Check for spaces or quotes around the key |
| *Can't reach the model: ... ConnectionError* or *APIConnectionError* | No internet, or the service is down | Check your connection and try again. Your question was not saved |
| *Can't reach Ollama at http://localhost:11434* | Ollama isn't running | Start the Ollama app, or run `ollama serve` |
| *The local model ... isn't downloaded* | The model in `OLLAMA_MODEL` hasn't been pulled | Run the `ollama pull` command the message shows |
| *The local model ... can't use tools* | That model doesn't support tool calling | Use `qwen2.5:3b` or `llama3.2` |
| *No module named 'ProjectMain'* | The terminal is in the wrong folder | `cd` to the `H-TECHIN509-2026` folder (run `pwd` to check) |
| *ReceiptBot can't start: ...* | The receipts file is missing or broken (or `RECEIPTS_PATH` points to the wrong file) | The message names the receipt and field to fix |
| Answers start with *"Based on the documents:"* and just quote text | No API key, so it's in offline mode | Add your key (section 1.2) |
| *I can only help with your saved receipts...* for a fair question | The steering check didn't recognize it | Add a receipt word (store, item, "receipt", "total") or a guide topic |
| *I couldn't finish that within the step limit* | The model asked for more than 4 tool calls | Ask a simpler or more specific question |

None of these errors close the bot. Fix the cause, then ask again.

## 7. Privacy

- Conversations are saved only when you use `/save`, as plain unencrypted JSON in `ProjectMain/conversations/`.
- **Every question is logged** automatically, one file per session in `ProjectMain/logs/`: the question,
  answer, sources and tools used. Logs are plain text, stay on this computer, and are never committed to Git.
  Delete the files whenever you like.
- With a key set, your question, recent conversation, receipts, and the found document sections are sent to
  the model provider.
  With a local Ollama model, nothing is sent anywhere.
- All receipts and documents in this project are synthetic examples.
