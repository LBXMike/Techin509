# My assistant — scoping brief

## Objectives
The user is my partner, who will use the agent to search for information about fictitious purchases on receipts. Example questions:
- How much did I spend on 10/1/26?
- What items were bought this month?
- How much was this item?

## The gap / need

The user currently has to search through receipts by hand for information that a document retrieval tool could find much more quickly. A database query is limited in the type of information it can pull. A form doesn't help at all, and a dashboard only slightly speeds up the process.

## Key deliverables

A chatbot that can handle the information from 3 fictitious receipts, each with up to 5 items. The chatbot should be able to pull all purchasing data from each receipt, such as price, items, store, and date. It should also tell the user when it can't find the information. The first version is limited to the fictitious data provided.

## Data requirements & constraints

The first version of the chatbot is a proof of concept that uses 3 synthetic receipts stored in the repository at data/receipts/receipts.json. After this version is proven effective, more synthetic receipts will be added to continue testing. When distributed to users, real receipts will stay on the user's local drive and will not be added to the repository. What should never enter the repository is credit card information or other PII. To confirm this, the uploaded data will be verified by a human designer.

## Success measure

Observable test:
First-version success will be based on the chatbot being able to find information about the items listed on the receipts. How much did the milk cost? How many items came from Walmart? What did I get from Walmart?

Pass threshold:
Successfully identifying purchasing information for 10 of the 15 total items listed across the 3 receipts.

2 unsupported questions: What is the 16th item? Can you tell me what I bought on the 4th receipt?

## Peer review and revision

Not required for this assignment (the instructor waived peer review).

---

## Update at final submission (December 2026)

The brief above is the Week 1 scope, kept as written. This section records how the final program
([ProjectMain](../ProjectMain/README.md)) compares with it.

### Success measure: met

Checked with the real model (`gpt-4o-mini`) on 2026-12-05 using the questions in this brief:

| Test from the brief | Result |
|---|---|
| Pass threshold: purchasing information for 10 of the 15 items | **15 of 15** item prices correct |
| How much did the milk cost? / How many items came from Walmart? / What did I get from Walmart? | All correct, with the receipt cited |
| How much did I spend on 10/1/26? | $20.11, with every item |
| Unsupported: "What is the 16th item?", "the 4th receipt" | Both declined ("there isn't a fourth receipt") |

### Deliverables and data requirements

| From the brief | Final program |
|---|---|
| 3 fictitious receipts, up to 5 items each, in `data/receipts/receipts.json` | Same file and shape |
| Pull price, items, store and date | Yes, with sources such as `[source: receipts.json#R1]` |
| Tell the user when it can't find the information | Yes. Citations are also checked: a source the bot didn't actually look up is removed |
| Real receipts stay on the user's local drive | **Added at final submission:** set `RECEIPTS_PATH` in `.env` to a receipts file outside the repo, or in `data/my_receipts/` (git-ignored) |
| No credit card numbers or other personal data in the repo | Receipts record only "card" or "cash". The bot refuses card-detail questions, and a test fails if a key or `.env` is ever committed |
| A human checks uploaded data | Still a human step. The code checks the file's structure, not its content |
| More synthetic receipts after the first version | Not done: still 3 receipts |

### Beyond the original scope

The course added features the brief didn't ask for: six household guides (keeping receipts, returns,
food storage, budgets, checking receipts, shopping routine) with keyword search, an agent that decides when
to search, a `budget_check` tool, date math, conversation logging, and an optional local model (Ollama).
The user and the core job are unchanged: the partner asking about the household's receipts.

### Fixed after this comparison

Checking the program against this brief found three problems, fixed on 2026-12-05:

- **"What items were bought this month?"** was answered with October's receipts in December. Today's date
  and the months the receipts cover are now in every prompt; the bot says "You don't have any receipts from
  December 2026; the latest are from October 2026."
- **"How much was this item?"** got a sensible "which item?" reply, but with an unrelated source line. A
  source is now listed only if the answer shares real words with it.
- **Answers sometimes leaked an internal instruction** ("I still...", "The receipts alone fully answer
  it"). The search check was redesigned so nothing is sent back to the model.

Details and measurements: [ProjectMain/README.md](../ProjectMain/README.md), section "Scope check".
