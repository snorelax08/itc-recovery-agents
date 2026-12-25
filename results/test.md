# Results on the test split

644 purchase entries, 89 exceptions. Rules settled 38 alone (38 correct). The table covers the 51 unclear ones. Model: qwen3:4b-instruct.

| | Rules only | Single | Supervisor |
|---|---|---|---|
| Correct cause | 64.7% | 79.7% (78.4% to 80.4%) | 69.9% (68.6% to 72.5%) |
| Correct side to act | 70.6% | 85.6% (84.3% to 86.3%) | 82.4% (80.4% to 84.3%) |
| Confident but wrong | 3 | 7 (7 to 7) | 9.3 (8 to 10) |
| Sent to a person | 21 | 8.3 (8 to 9) | 11.3 (11 to 12) |
| Real problems kept open (of 46) | 46 | 46 (46 to 46) | 46 (46 to 46) |
| False alarms (of 5 harmless) | 0 | 0 (0 to 0) | 0 (0 to 0) |
| Messages aimed at the wrong party | 0 | 3.7 (3 to 4) | 2.7 (2 to 3) |
| Model calls per case | 0 | 4.0 (3.98 to 4.04) | 6.0 (5.98 to 6.08) |
| Tokens per case | 0 | 5192.3 (5124 to 5252) | 7158.7 (7139 to 7179) |
| Model seconds per case | 0 | 93.6 (77.4 to 103.7) | 124.0 (118.2 to 135.2) |

Brackets show the lowest and highest repeat.

- single minus rules: +15.0 points on correct cause, 95% interval -3.3 to 33.3
- supervisor minus rules: +5.2 points on correct cause, 95% interval -14.4 to 25.5
- supervisor minus single: -9.8 points on correct cause, 95% interval -19.0 to -1.3
