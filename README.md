# ITC Recovery

Finds GST credit stuck between a purchase register and GSTR-2B, works out why, and drafts supplier messages for a person to approve. Plain code does the easy work, AI agents take only the unclear cases, and every answer points to the rows that prove it.

I built three versions and tested them on the same unseen cases. **One agent beat the supervisor team.** The numbers and the reason are below.

![A case where the second opinion led the supervisor astray](docs/screenshot.png)

**Try it without installing:** download [`docs/index.html`](docs/index.html) and open it. It holds two recorded test runs. All data is made up.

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
  G -->|supported| D[Drafter]
  D --> R
  R --> P[Person approves,<br>edits or rejects]
  subgraph Supervisor version adds
    S[Supervisor brief] -.-> I
    G -.-> C[Blind second opinion] -.-> T[Supervisor settles<br>disagreements] -.-> D
  end
```
- **The model never does arithmetic.** Tools return comparisons that code has worked out, and code computes every rupee figure.
- **Answers can cite only records that were looked up.** The output format enforces it, then the guardrail checks that those records support the cause.
- **Notes are untrusted.** Official records outrank anything someone wrote.
- **Nothing is ever sent.** Approving a message only saves the decision.

## Results
51 unclear cases from a test set that was not run or scored until the prompts and code were frozen (commit `694eb56`). Test notes use different wording from development notes, including Hinglish. Both AI versions use the same model (`qwen3:4b-instruct`), tools, guardrail and budget. Three repeats each; brackets show the lowest and highest.

| | Rules only | Single agent | Supervisor team |
|---|---|---|---|
| Correct cause | 64.7% | **79.7%** (78.4 to 80.4) | 69.9% (68.6 to 72.5) |
| Correct side to act | 70.6% | **85.6%** (84.3 to 86.3) | 82.4% (80.4 to 84.3) |
| Wrong without saying "not sure", of 51 | **3** | 7 | 9.3 (8 to 10) |
| Passed to a person, of 51 | 21 | 8.3 | 11.3 |
| Messages aimed at the wrong party | **0** of 20 | 3.7 of 29 | 2.7 of 24.7 |
| Model calls per case | 0 | 4.0 | 6.0 |
| Tokens per case | 0 | 5,192 | 7,159 |
| Model seconds per case (free CPU runner) | 0 | 94 | 124 |

All three found all 46 real problems and raised no false alarm on the 5 harmless ones. The matcher flagged none of the 400 clean invoices, and settled 38 further exceptions with 38 correct. Running cost was ₹0.

**What this supports**
- Supervisor against single agent: 9.8 points **worse** (95% interval 1.3 to 19.0 worse).
- Single agent against rules: 15 points better, but the interval runs from 3.3 worse to 33.3 better. That is promising, **not proven**, on 51 cases.
- Rules are the most cautious. The agent settles more cases and makes more mistakes, which is why a person approves every message.

**Why the supervisor lost.** The investigator's first answer was usually right. When the blind second opinion disagreed, the supervisor's ruling spoiled 13 right answers and fixed 2 ([`results/why.json`](results/why.json)). One small model playing every role adds noise, not expertise. A stronger or different model as checker might change this; I have not tested that.

**Where the single agent fails.** It labelled every retail (B2C) misreport as "reported under another GSTIN". That is still the supplier's job to fix, but the label is wrong. It also confused restyled duplicates and wrong invoice numbers.

**A bug found after the test.** 7 of the 161 supplier messages had the right cause but asked the supplier to change the invoice to the *wrong* number. Code now rejects any draft that repeats the supplier's wrong figure and writes both sides itself. The table above is from before this check; it changes only message text, not causes or who must act. Messages in the recorded demo have been put through it.

**Reliability**
- 114 process kills across 60 runs, using a scripted stand-in for the model: no step lost, repeated or changed ([`results/crash_drill.json`](results/crash_drill.json)).
- 128 tool failures injected during the test: every case still finished.
- An early version trusted LangGraph's `snapshot.next` when resuming. If the process died between a step's result and its checkpoint, the evidence check was silently skipped. The crash test caught it.

**Rule search.** For 28 questions, the right rule was in the top 3 for 23 with keywords, 24 with embeddings, 25 with both merged. The app uses keywords, because that needs no second model.

## Run it
Needs Python 3.11 or newer.
```
git clone https://github.com/snorelax08/itc-recovery-agents
cd itc-recovery-agents
pip install -e .
python -m itc
```
Open http://127.0.0.1:8000. The recorded runs load on their own, and fixed rules work without a model.

**To use the agents**, install [Ollama](https://ollama.com), run `ollama pull qwen3:4b-instruct`, set `LLM_BASE_URL=http://127.0.0.1:11434/v1`, and start again. Any OpenAI-compatible service works with `LLM_MODEL` and `LLM_API_KEY`.

**With Postgres in Docker:** `docker compose up --build`

**From an MCP client:** `python -m itc.mcp_server demo/inputs`

**Tests:** `pip install -e ".[dev]"` then `pytest`

**Repeat the evaluation:** run the `evaluate` workflow on GitHub, then `python -m eval.score --split test <folder>`. Raw answers and every step are on the [`eval-raw`](../../tree/eval-raw/51796037960) branch.

## Limits
- All data is synthetic and I wrote both the problems and the rules. Real registers are messier, so expect lower scores.
- One small model and 51 unclear cases. Percentages can move with either.
- The GSTR-2B file is a trimmed version of the portal's layout, for one month and one buyer GSTIN.
- No user accounts. Run it on your own machine, not on the open internet.
- It does not decide whether credit is legally allowed. Not tax advice.
- The GST Council has proposed changes to this process from the April 2027 return ([press release](https://gstcouncil.gov.in/sites/default/files/2026-10/press_release.pdf)). They have no legal force until notified.

More in [docs/DESIGN.md](docs/DESIGN.md). The font is [Mukta](web/fonts/OFL.txt), under the SIL Open Font License.
