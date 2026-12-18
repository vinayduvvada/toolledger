# GitHub Action: pull request scorecard

The action in this repository (`action.yml`) runs `toolledger check`,
`diff`, and `card` on a pull request and posts one scorecard comment:
grade, cost per client, drift versus the lockfile, and gate results.
The comment carries a hidden marker, so later pushes update the same
comment instead of adding a new one each time. The job fails when the
check gates fail, after the comment is posted, so reviewers always see
the scorecard.

## Example workflow

Commit `toolledger.lock.json` and a `tools.json` definitions file to
your repository first (`toolledger snapshot --tools-file tools.json`),
so CI compares against the reviewed state.

```yaml
name: MCP configuration ledger
on: [pull_request]
permissions:
  contents: read
  pull-requests: write
jobs:
  toolledger:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: vinayduvvada/toolledger@v0.1.0
        with:
          lockfile: toolledger.lock.json
          tools-file: tools.json
          config-paths: |
            .mcp.json
            .cursor/mcp.json
          max-effective-tokens: "8000"
          max-growth-percent: "10"
          fail-on-drift: "true"
          fail-on-plaintext-secrets: "true"
```

The `pull-requests: write` permission is required to post and update
the comment. Without it, the scorecard still lands in the job log and
step summary, and the gates still decide the job result.

Until toolledger is published to PyPI, the default PyPI install cannot
work. Use the from-source fallback, which installs the package from
the action's own checkout:

```yaml
      - uses: vinayduvvada/toolledger@main
        with:
          install-from: source
          lockfile: toolledger.lock.json
          tools-file: tools.json
```

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `lockfile` | `toolledger.lock.json` | Committed lockfile for drift and growth. |
| `tools-file` | empty | JSON tool definitions for cost and tool-level drift. |
| `config-paths` | empty | MCP config files to scan, one per line. Empty means default discovery. |
| `max-effective-tokens` | empty | Fail if a client's effective turn-zero high estimate exceeds this. |
| `max-catalogue-tokens` | empty | Fail if a client's catalogue high estimate exceeds this. |
| `max-growth-percent` | empty | Fail if catalogue cost grew more than this percent versus the lockfile. |
| `fail-on-drift` | `true` | Fail on any drift versus the lockfile. |
| `fail-on-plaintext-secrets` | `true` | Fail on plaintext secrets in config files. |
| `allow-unknown` | `false` | Report gates that cannot be evaluated as skipped instead of failing. |
| `install-from` | `pypi` | `pypi` once published, or `source` for the pre-release fallback. |
| `toolledger-version` | empty | Exact PyPI version to install. Empty means latest. |
| `python-version` | `3.12` | Python version for the runner. |

## How it works

The YAML is thin on purpose. Logic lives in
`.github/scripts/pr_scorecard.py`, which builds argument lists (never
shell strings), runs `check --json`, `diff --json` when a lockfile
exists, and `card --format markdown`, merges them into one comment,
and uses the `gh` CLI to find the marker comment and update it, or
post a new one. On non-pull-request events there is no comment to
post, so the scorecard goes to the step summary and log.

Gates fail closed, matching `toolledger check`: missing cost data or
a missing lockfile fails the relevant gate with a stated reason unless
`allow-unknown` is set. That is deliberate. A green checkmark built on
missing data would be worse than a red one.
