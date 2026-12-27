# Results on the test split

644 purchase entries, 89 exceptions. Rules settled 38 alone (38 correct). The table covers the 51 unclear ones. Model: qwen3:4b-instruct.

| | Rules only | Single | Supervisor |
|---|---|---|---|
| Correct cause | 64.7% | 79.1% (76.5% to 82.4%) | 71.2% (68.6% to 74.5%) |
| Correct side to act | 70.6% | 85.0% (82.4% to 88.2%) | 83.0% (80.4% to 86.3%) |
| Confident but wrong | 3 | 6.7 (5 to 8) | 8.3 (8 to 9) |
| Sent to a person | 21 | 9.7 (9 to 10) | 12 (11 to 13) |
| Real problems kept open (of 46) | 46 | 46 (46 to 46) | 46 (46 to 46) |
| False alarms (of 5 harmless) | 0 | 0 (0 to 0) | 0 (0 to 0) |
| Messages aimed at the wrong party | 0 | 3 (2 to 4) | 2.3 (2 to 3) |
| Model calls per case | 0 | 5.6 (5.55 to 5.65) | 7.5 (7.49 to 7.61) |
| Tokens per case | 0 | 6393 (6320 to 6437) | 8270.7 (8209 to 8336) |
| Model seconds per case | 0 | 124.3 (94.9 to 155.6) | 158.0 (144.1 to 166.3) |

Brackets show the lowest and highest repeat.

- single, citing the law: the search returned a fitting passage for 56.5% of 124 conclusions, and the agent picked one for 52.4%. Taking the first search result without an agent: 14.5%. Code replaced the rest.
- supervisor, citing the law: the search returned a fitting passage for 61.5% of 117 conclusions, and the agent picked one for 54.7%. Taking the first search result without an agent: 12.8%. Code replaced the rest.
- single minus rules: +14.4 points on correct cause, 95% interval -3.9 to 32.7
- supervisor minus rules: +6.5 points on correct cause, 95% interval -13.1 to 26.1
- supervisor minus single: -7.8 points on correct cause, 95% interval -16.3 to 0.7
