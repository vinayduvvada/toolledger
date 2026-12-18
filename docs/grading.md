# Grading rubric

`toolledger card` grades an MCP setup from A to F. The grade is a
transparent deduction rubric, not a model judgment: every deduction is
listed on the card with its points, and this document is the full
rubric. If a deduction ever surprises you, the card shows exactly
which rule fired.

## Score and bands

The score starts at 100. Deductions below subtract points, the
provisional caps below limit the maximum, and the result maps to a
grade:

| Score | Grade |
| ---: | :---: |
| 90 to 100 | A |
| 80 to 89 | B |
| 70 to 79 | C |
| 60 to 69 | D |
| 0 to 59 | F |

With no MCP servers found there is nothing to grade: the card shows
"No servers found" and no score, instead of a flattering A for an
empty setup.

## Deductions

| Rule | Points |
| --- | --- |
| Plaintext secret in a config file | -25 each, capped at -50 |
| Other risk warning (plain HTTP remote, shell-wrapped command, missing command or URL, malformed entry) | -5 each, capped at -20 |
| Info flag (auto-install runner, disabled server) | -1 each, capped at -5 |
| Config file that could not be read | -10 each, capped at -20 |
| Effective turn-zero cost, heaviest client, high estimate | see bands below |
| Catalogue cost share of servers with no evidence of use | see bands below |
| High-severity drift versus the lockfile | -10 each, capped at -20 |
| Warning drift versus the lockfile | -3 each, capped at -9 |
| Info drift versus the lockfile | -1 each, capped at -3 |

Effective turn-zero cost bands use the heaviest client's high
estimate, because that is what one session actually pays before the
first prompt. Summing across clients would double-count the same
server configured in two clients.

| Heaviest client effective high estimate | Points |
| ---: | ---: |
| up to 2,000 tokens | 0 |
| up to 5,000 | -5 |
| up to 10,000 | -10 |
| up to 20,000 | -20 |
| up to 40,000 | -30 |
| over 40,000 | -40 |

No-evidence cost share applies only when transcript evidence is
enabled (`--include-transcripts` or `--evidence-dir`) and the
no-evidence servers could be priced. The share is their catalogue
high estimate divided by the known catalogue high estimate:

| No-evidence share | Points |
| ---: | ---: |
| under 10% | 0 |
| under 25% | -5 |
| under 50% | -10 |
| 50% or more | -15 |

## Provisional caps: missing data never inflates the grade

A clean-looking card built on missing data would be a lie, so
incomplete data caps the score and labels the card provisional, with
the reasons listed:

| Missing data | Score cap | Best grade |
| --- | ---: | :---: |
| Cost unknown for every server (no `--tools-file`, no `--probe`) | 79 | C |
| Cost unknown for some servers | 89 | B |
| No lockfile, so drift was not judged | 89 | B |
| Tool-level drift cannot be judged for some servers | 89 | B |

Unused evidence is optional and does not cap the grade. When it is
not enabled, the card says "not assessed" instead of pretending every
server is used.

## What the grade is not

- It is not a security audit. Risk flags are heuristics over config
  files; a server with no flags can still be malicious, and a flagged
  plaintext secret might be a deliberate local test value.
- Token numbers are ranges from a chars-per-token heuristic, not
  tokenizer counts. See [cost-model.md](cost-model.md).
- Effective cost uses a dated per-client deferral model. Clients
  change turn-zero tool loading, so the model carries an as-of date
  and the card output names the method.
