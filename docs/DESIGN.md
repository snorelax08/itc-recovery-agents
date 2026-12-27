# Design

## Who it is for
An accountant at a small or mid-size Indian business who compares the purchase register with GSTR-2B every month. Tax credit on an invoice can be used only if the supplier reported it and it reached GSTR-2B ([Rule 36(4)](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html)). Finding mismatches is easy. Working out why, and who must act, is slow.

## Workflow
1. Upload five files: purchase register, GSTR-2B, supplier filing status, IMS actions, notes. The last three are optional.
2. **Plain code** matches the easy invoices and settles mismatches that structured records explain fully.
3. **Agents** look only at unclear cases: notes to read, claims that clash with records, or nothing that settles it.
4. A **guardrail in code** rejects any answer whose cited rows do not support it.
5. The app shows the rupees affected, who must act, the rows that prove it, and a draft message.
6. A **person** approves, edits or rejects each message. Nothing is ever sent.

## Agents
| Part | Job | Uses a model? |
|---|---|---|
| Supervisor | Briefs the investigator; settles disagreements, or passes them to a person | Yes, only when there is a real choice |
| Investigator | Calls five read-only tools, then answers in a fixed format that can only cite records it has seen | Yes |
| Guardrail | Checks ids exist, were seen, and support the cause | No |
| Evidence checker | Answers the same case blind, as a second opinion | Yes |
| Drafter | Writes the supplier message | Yes, then code blocks unknown figures and the supplier's wrong ones |

The single-agent version is the same without the supervisor and checker. Model, tools, guardrail, drafter and budget are identical, so the comparison isolates the extra agents.

**The model never does arithmetic and never sets a rupee figure.** Tools return comparisons that code has already worked out.

**After the test:** the single agent won, so it is the recommended mode. The supervisor stays in the repo as a measured comparison.

## Stack, and why each part is here
Counts are from 21 job postings read on 25 December 2026.

| Choice | Real need | Postings |
|---|---|---|
| Python | Data work and agents | 20 |
| FastAPI | Upload, review and approval API | 18 ask for backend or REST skills |
| LangGraph | Saved state after each step, so a crash loses nothing | 8 name it |
| Postgres (SQLite on a laptop) | Runs, steps and an append-only decision log | 10 ask for SQL |
| Own step log with a viewer | See exactly how each answer was reached | 11 ask for monitoring or tracing |
| MCP server | Same tools usable from any MCP client | 6 |
| Docker, GitHub Actions | One-command start; free place to run the evaluation | 9 each |
| Rule search over official GST rules | Every explanation cites its source | 16 ask for RAG skills |
| Open model through an OpenAI-compatible API | Zero cost, and any provider can be swapped in | 18 ask for LLM skills |

Left out: Langfuse (heavy to host for one user; the step log covers the need) and a vector database (14 rule cards do not need one; `eval/retrieval.py` measures keyword against embedding search).

## Data
Everything is synthetic. GSTINs contain a PAN type letter that does not exist, so none can belong to a real business. The generator writes the answer key to a separate path, and a test fails if the runtime package ever mentions it. Development and test data use different seeds **and different wording**, so tuning on one cannot leak into the other.

## Tests
Unit tests for matching, guardrail and message checks. A crash test that kills a real process and compares the result with an uninterrupted run, on SQLite and Postgres. Tool outages injected at 10% during the evaluation.

## Risks
| Risk | What we do |
|---|---|
| Extra agents do not help | Measure it and say so |
| A note tries to instruct the model | Notes are labelled untrusted; records outrank notes; code checks evidence; injection cases are in the test set |
| Synthetic data is tidier than real books | Stated as the main limitation |
| GST rules change | Rule cards carry sources; the April 2027 proposal is marked as a proposal |

## Not building
Filing returns, logging in to the GST portal, sending messages, deciding legal eligibility of credit, reading invoice images, user accounts.
