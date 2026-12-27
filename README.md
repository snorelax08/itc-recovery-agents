# ITC Recovery

Finds GST credit stuck between a purchase register and GSTR-2B, works out why, and drafts supplier messages for a person to approve. Plain code does the easy work, AI agents take only the unclear cases, and every answer points to the rows that prove it and the exact section of GST law behind it.

I built three versions and tested them on the same unseen cases. **One agent scored higher than the supervisor team, at lower cost.** The numbers and the reason are below.

![A case the single agent worked out: the difference, the proof, the message and the law](docs/screenshot.png)

**[Open the live demo](https://snorelax08.github.io/itc-recovery-agents/)**, no installation needed. It holds two recorded test runs. All data is made up.

## The problem
An Indian business can use the tax credit on a purchase only if the supplier reported the invoice and it reached GSTR-2B ([Rule 36(4)](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html)). Spotting a mismatch is easy. Knowing whether the supplier, your own team or nobody has to act means reading filing records, IMS actions and messages, one invoice at a time.

## How it works
```mermaid
flowchart LR
  F[Purchase register, GSTR-2B,<br>filing status, IMS, notes] --> M[Matcher<br>plain code]
  M -->|559 of 644 entries match| OK[Done]
  M -->|38 of 89 exceptions<br>settled by records| R[Result with evidence]
  M -->|51 unclear| I[Investigator<br>5 read-only tools]
  I --> G{Guardrail<br>plain code}
  G -->|not supported| I
  G -->|supported| L[Law search<br>cites the exact section]
  L --> D[Drafter]
  G -->|nothing settles it| Q[Question to the supplier]
  Q -->|reply added| I
  D --> R
  R --> P[Person approves,<br>edits or rejects]
  subgraph Supervisor version adds
    S[Supervisor brief] -.-> I
    G -.-> C[Blind second opinion] -.-> T[Supervisor settles<br>disagreements] -.-> L
  end
```
- **The model never does arithmetic.** Tools return comparisons that code has worked out, and code computes every rupee figure.
- **Answers can cite only records that were looked up.** The output format enforces it, then the guardrail checks that those records support the cause.
- **A bill settles who is wrong.** Both sides were copied from it, so if bill details are on file, code compares them with both and no agent is needed.
- **It asks instead of guessing.** When nothing settles a case, it drafts a question. Add the reply and that case is worked out again.
- **The law shown is the official text**, never the model's version of it.
- **Notes are untrusted.** Official records outrank anything someone wrote.
- **Nothing is ever sent.** Approving a message only saves the decision.

## Results
51 unclear cases from the test set, run after the prompts and code were frozen (commit `95996b1`). Test notes use different wording from development notes, including Hinglish. Both AI versions use the same model (`qwen3:4b-instruct`), tools, guardrail and budget. Three repeats each; brackets show the lowest and highest.

| | Rules only | Single agent | Supervisor team |
|---|---|---|---|
| Correct cause | 64.7% | **79.1%** (76.5 to 82.4) | 71.2% (68.6 to 74.5) |
| Correct side to act | 70.6% | **85.0%** (82.4 to 88.2) | 83.0% (80.4 to 86.3) |
| Wrong without saying "not sure", of 51 | **3** | 6.7 (5 to 8) | 8.3 (8 to 9) |
| Passed to a person, of 51 | 21 | 9.7 | 12 |
| Messages aimed at the wrong party | **0** of 20 | 3 of 27.3 | 2.3 of 24 |
| Model calls per case | 0 | 5.6 | 7.5 |
| Tokens per case | 0 | 6,393 | 8,271 |
| Model seconds per case (free CPU runner) | 0 | 124 | 158 |

All three kept all 46 real problems open and raised no false alarm on the 5 harmless ones. The matcher flagged none of the 400 clean invoices, and settled 38 further exceptions with 38 correct. Running cost was ₹0.

**What this supports**
- Supervisor against single agent: 7.8 points lower, but the 95% interval runs from 16.3 lower to 0.7 higher. **Not proven on this run alone.** An earlier run on nearly the same cases gave 9.8 lower (1.3 to 19.0). The team never came out ahead on average, and it used 29% more tokens.
- Single agent against rules: 14.4 points better, interval 3.9 worse to 32.7 better. Promising, **not proven**, on 51 cases.
- Rules are the most cautious. The agent settles more cases and makes more mistakes, which is why a person approves every message.

**Why the supervisor lost.** The investigator's first answer was usually right. When the blind second opinion disagreed, the supervisor's ruling spoiled 16 right answers and fixed 1 ([`results/why.json`](results/why.json)). One small model playing every role adds noise, not expertise. A stronger or different model as checker might change this; I have not tested that.

**Where the single agent fails.** It labelled every retail (B2C) misreport as "reported under another GSTIN". That is still the supplier's job to fix, but the label is wrong. It also confused restyled duplicates and some wrong invoice numbers.

**About the reruns.** The first test run was at commit `694eb56`. The same 51 cases were run again after the law search was added and the GSTINs in the data got valid check digits, so this set is no longer unseen by me. I did not change anything to fit it.

### Citing the law (RAG)
The library is 125 passages of official text from the CGST Act and Rules, cut at clause level, plus 13 summaries of portal guidance for what the law does not mention, such as IMS.

| Right passage in the top 5 | 34 questions | 20 fresh questions |
|---|---|---|
| Keywords | 27 | 11 |
| Embeddings (`embeddinggemma`) | 27 | 17 |
| **Both merged** | **29** | **18** |

The fresh questions were written after the search was tuned, so they are the fair number. The app uses keywords alone unless you set `EMBED_MODEL`.

For each conclusion the agent words its own search and picks one passage from five. In the test the single agent picked a fitting passage **52%** of the time. Taking the first result without an agent gives 15%. Code checks every pick against a list and replaces the ones that do not fit, so the citation you see always comes from that list.

- On development data this went from 19% to 67%. The biggest gain came from showing each clause with its section title: Section 37(3) alone says "details under sub-section (1)", and the agent could not tell what that meant.
- The search is the weak part: a fitting passage was among the five only 57% of the time. For our own booking mistakes the agent kept searching for how to *correct* a return instead of what an invoice must show.
- With 13 fixed causes, a lookup table could supply every citation. The agent's search earns its place only if the causes grow or people ask free questions.

### On somebody else's data
Testing only on data I made is a weak test, so I ran the fixed rules on 120 synthetic cases by [another author](https://huggingface.co/datasets/broman23/gst-recon-synthetic): Tally-style registers and GSTR-2B files with planted problems.

- The first run found 95 of 97 planted problems. It also exposed a bug: whenever a GSTIN differed, my rules said our books were wrong, *with certainty*. The bills showed that was the full story in only 12 of 18 cases, because suppliers sometimes report from their registration in another state. My own data could not show this, since I had built the same wrong idea into it.
- Now the GSTIN check digit settles real typing mistakes, and the rest stay open. After fixes, all 90 checkable problems are found and 281 clean bills are left alone. It also caught 4 mistyped invoice numbers that the data does not flag ([`results/outside.json`](results/outside.json)). I had seen the file by then, so treat that as a regression check, not a score.
- Given the bill details, code can say who is wrong in 22 of 23 amount mismatches. Without them it can settle none.
- This tests finding problems, not the agents: that data has no messages or filing records to read.

**Reliability**
- 114 process kills across 60 runs, using a scripted stand-in for the model: no step lost, repeated or changed ([`results/crash_drill.json`](results/crash_drill.json)).
- 128 tool failures injected during the test: every case still finished.
- An early version trusted LangGraph's `snapshot.next` when resuming. If the process died between a step's result and its checkpoint, the evidence check was silently skipped. The crash test caught it.

## Run it
Needs Python 3.11 or newer.
```
git clone https://github.com/snorelax08/itc-recovery-agents
cd itc-recovery-agents
pip install -e .
python -m itc
```
Open http://127.0.0.1:8000. The recorded runs load on their own, and fixed rules work without a model.

**To use the agents**, install [Ollama](https://ollama.com), run `ollama pull qwen3:4b-instruct`, set `LLM_BASE_URL=http://127.0.0.1:11434/v1`, and start again. Any OpenAI-compatible service works with `LLM_MODEL` and `LLM_API_KEY`. For the better law search, also run `ollama pull embeddinggemma` and set `EMBED_MODEL=embeddinggemma`.

**Your own files:** `purchase_register.csv` (this app's columns or a Tally export) and `gstr2b.json` are enough to start. `bills.csv`, `filing_status.csv`, `ims_actions.csv` and `notes.csv` are optional; see [`demo/inputs`](demo/inputs) for the columns. `bills.csv` uses the same columns as the register.

**With Postgres in Docker:** `docker compose up --build`

**From an MCP client:** `python -m itc.mcp_server demo/inputs`

**Tests:** `pip install -e ".[dev]"` then `pytest`

**Repeat the evaluation:** run the `evaluate` workflow on GitHub, then `python -m eval.score --split test <folder>`. Raw answers and every step are on the [`eval-raw`](../../tree/eval-raw/52159816121) branch.

## Limits
- All data is synthetic, and I wrote the problems and rules for the main test. No company has used this. Real registers are messier, so expect lower scores.
- Bills must be typed or exported into a file. It does not read scans or photos.
- Debit and credit notes in a Tally register are not matched, and neither is cess. The page says when something was left out.
- The list of which law fits which cause is mine. No tax professional has reviewed it.
- One small model and 51 unclear cases. Percentages can move with either.
- The GSTR-2B file is a trimmed version of the portal's layout, for one month and one buyer GSTIN.
- No user accounts. Run it on your own machine, not on the open internet.
- It does not decide whether credit is legally allowed. Not tax advice.
- The GST Council has proposed changes to this process from the April 2027 return ([press release](https://gstcouncil.gov.in/sites/default/files/2026-10/press_release.pdf)). They have no legal force until notified.

More in [docs/DESIGN.md](docs/DESIGN.md). The font is [Mukta](web/fonts/OFL.txt), under the SIL Open Font License.
