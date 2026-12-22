# toolledger

[![PyPI](https://img.shields.io/pypi/v/toolledger)](https://pypi.org/project/toolledger/)
[![Python](https://img.shields.io/pypi/pyversions/toolledger)](https://pypi.org/project/toolledger/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![M8ven Verified](https://m8ven.ai/badge/mcp/vinayduvvada/toolledger?variant=verified)](https://m8ven.ai/mcp/vinayduvvada/toolledger?s=readme)

**Reads your configs, runs nothing, sends nothing.**

toolledger is an MCP configuration ledger. See what your MCP setup
actually costs in each client, which servers you never use, and what
changed behind your back, without running or sending anything. It
never fetches, reads out, prints, stores, or sends your credentials
or auth tokens.

## Quick start

```bash
pipx install toolledger
toolledger scan
toolledger report --open
```

No pipx? `pip install toolledger` in a virtual environment, or run
from a checkout (below). Requires Python 3.10 or later.

`scan` lists every configured MCP server across Claude Code, Claude
Desktop, Cursor, VS Code, Codex, and Windsurf, with risk flags.
`report --open` writes one self-contained HTML page with your grade,
per-client and per-server costs, safety flags with fixes, unused
servers, and changes, in plain words with the technical terms beside
them.

## Why

Every configured MCP tool definition is loaded into context, and a
tool description can change silently between sessions. In one real
setup with 4 servers and 34 tools, toolledger measured 4,806 to
6,172 catalogue tokens, with a single tool costing 897 to 1,153
tokens on its own. Most people have never seen these numbers for
their own setup.

toolledger gives you the ledger: catalogue cost versus effective
turn-zero cost per client, servers with no evidence of use, and a
secret-free lockfile whose per-tool description and schema hashes
catch silent changes, the rug-pull pattern, before you trust them.

## Commands

| Command | What it does |
|---|---|
| `scan` | Discover MCP configs across clients, list servers and risk flags |
| `cost` | Token cost per server and tool, catalogue versus effective |
| `unused` | Servers with no evidence of use in opt-in transcripts |
| `snapshot` | Write a secret-free, commit-safe lockfile |
| `diff` | Drift since the lockfile, grouped by severity |
| `check` | CI gates for cost limits, growth, drift, plaintext secrets |
| `card` | Graded score card with every deduction itemized |
| `report` | Self-contained HTML report page, plain words first |

All commands support `--json`. A pull request scorecard GitHub
Action is included in this repository.

Trying it? Feedback is the point. Run `scan`, then `report --open`,
and share your grade and headline numbers in a GitHub issue. The
report never contains secret values, so it is safe to screenshot.
Please never paste a secret value into an issue.

## What it does, in one picture

![toolledger steps: scan, cost, unused, snapshot, diff, check, card, and report, each with a small icon and plain description. Credentials are never fetched, printed, or stored.](assets/toolledger-operations.png)

## Your credentials stay yours

toolledger will **never fetch, read out, print, store, or send your
credentials or auth tokens**. Plainly:

- It reads MCP config files on your machine, read-only. Nothing is
  uploaded anywhere. There is no account, no telemetry, no cloud.
- If a config contains a value that looks like a password or API
  key, toolledger flags it by file, key name, and length class only.
  The value itself is never printed, never written to the lockfile,
  and never put in the report.
- Command arguments, URL passwords and query strings, and configured
  environment values never appear in any output.
- It runs nothing by default. Probing a server to list its tools
  happens only with your explicit per-server consent, and your
  credentials are never sent to that server by toolledger.
- Reading chat transcripts to find unused servers is opt-in, and
  only tool names and call counts are extracted, never content.

That is the whole point of the headline: reads your configs, runs
nothing, sends nothing.

## What works today: `scan`

`toolledger scan` discovers MCP config files across clients, read-only, and
lists every configured server with its transport, command name or URL host,
and risk flags:

- Claude Code (`~/.claude.json`, project `.mcp.json`, including per-project
  servers nested in `~/.claude.json`)
- Claude Desktop (macOS, Windows, and Linux config paths)
- Cursor (`~/.cursor/mcp.json`, project `.cursor/mcp.json`)
- VS Code (project `.vscode/mcp.json` and user `mcp.json`, `servers` shape)
- Codex (`~/.codex/config.toml`, `[mcp_servers.*]` tables)
- Windsurf (`~/.codeium/windsurf/mcp_config.json`)

Risk flags today:

- Likely plaintext secrets in env vars, headers, or URLs, reported by file,
  key name, secret type, and length class only. Values are never printed
  or stored, and planted-secret tests in the test suite prove it.
- Remote servers over plain HTTP (localhost is exempt).
- Servers launched through a shell (`bash -c` and friends).
- Auto-install runners (`npx -y`, `uvx`, `pipx run`, `pnpm dlx`, `bunx`)
  as an info flag, since unpinned code can change silently.
- Servers with neither a command nor a URL, and malformed entries.

A malformed config file never stops the scan. It is reported as a config
problem and the rest still scan. Output paths are home-relative (`~/...`)
so reports are safe to paste into an issue without leaking your username.
Command arguments are never printed, because arguments can contain secrets.

Example output from a small fixture setup (three fictional servers,
one planted plaintext secret, values never shown):

```text
$ toolledger scan
toolledger scan
Reads your configs, runs nothing, sends nothing.

3 server(s) across 2 client(s); 2 of 13 config location(s) found; 1 warning(s), 1 info flag(s).

Claude Code
  files  [stdio]  npx
    source: ~/.claude.json (user)
    env keys: API_KEY, REGION
    [!] plaintext_secret: Plaintext api_key in env var API_KEY (long value) in ~/.claude.json; move it to an environment reference or secret store.
    [i] auto_install_runner: Server is fetched and run by npx at launch; pin a version so the code cannot change silently.
  github  [stdio]  github-server
    source: ~/.claude.json (user)
    env keys: GITHUB_TOKEN

Cursor
  docs  [http]  docs.example.com
    source: ~/.cursor/mcp.json (user)

1 plaintext secret(s) flagged by key name only. Values were not printed or stored.
```

## What works today: `cost`

`toolledger cost` estimates the token cost of MCP tool definitions per
server and per tool, with two numbers per client: catalogue cost (every
configured tool in full) and effective turn-zero cost (what the client
is modeled to load before the first prompt, after deferral behavior
like Claude Code tool search or Copilot virtual tools).

Tool definitions are not stored in config files, so `cost` only uses
data you supply or approve. With neither source, every cost is reported
as unknown and the report tells you how to get numbers. Nothing is
guessed from server names.

Supply definitions yourself:

```bash
toolledger cost --tools-file tools.json
```

Accepted JSON shapes: a mapping of server name to a list of tools (or
to `{"tools": [...]}`), a raw MCP `tools/list` result
(`{"tools": [...]}`), a JSON-RPC response wrapping one
(`{"result": {"tools": [...]}}`), or a bare list of tools. Raw shapes
carry no server name; if more than one server is configured, say which
one they belong to with `--server NAME`.

```json
{
  "files": [
    {
      "name": "read_file",
      "description": "Read a file from disk.",
      "inputSchema": {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"]
      }
    }
  ]
}
```

Or opt into probing:

```bash
toolledger cost --probe
```

Probing is the one place toolledger can run something, and it is off by
default. For each stdio server it shows the exact command first, with
secret-looking arguments redacted and env var names listed (never
values), and runs it once only if you answer yes. `--yes` skips the
prompts, only when you pass it explicitly. A probe uses no shell, a
scrubbed environment (a minimal inherited set plus the server's own
configured env, with `${VAR}` references expanded from your
environment), a timeout (`--timeout`, default 10 seconds), and a stdout
byte cap; the process group is killed on overrun. It speaks MCP
JSON-RPC over stdio (`initialize`, then `tools/list` with pagination).
Remote HTTP and SSE servers are never contacted and no credentials are
sent anywhere. Server error text is never echoed back, so a server
cannot leak a configured secret through the report.

Costs are honest ranges, not fake-precise counts. Each tool is
serialized as compact JSON of name, description, and `inputSchema`,
then divided by 4.5 (low) to 3.5 (high) chars per token. The deferral
assumptions per client, with an as-of date and the stub model, are in
[docs/cost-model.md](docs/cost-model.md) and in the `--json` output.
Clients change turn-zero loading, so the assumptions are dated.

Same fixture setup as the scan example, with tool definitions supplied:

```text
$ toolledger cost --tools-file tools.json
toolledger cost
Estimated token cost of MCP tool definitions. Ranges, not exact counts.

Catalogue cost 156-201 tokens across 4 known tool(s) across client configs; effective turn-zero cost 15-32 tokens.

Claude Code
  catalogue 120-155 tokens; effective turn-zero 11-24 tokens (deferred); 3 tool(s)
  files: catalogue 83-107, effective 7-16 tokens, 2 tool(s) [tools_file]
    write_file: 44-57 tokens
    read_file: 39-50 tokens
  github: catalogue 37-48, effective 4-8 tokens, 1 tool(s) [tools_file]
    search_code: 37-48 tokens

Cursor
  catalogue 36-46 tokens; effective turn-zero 4-8 tokens (deferred); 1 tool(s)
  docs: catalogue 36-46, effective 4-8 tokens, 1 tool(s) [tools_file]
    search_docs: 36-46 tokens
```

Real setups are usually far larger; the gap between catalogue and
effective turn-zero cost is the number to watch.


## What works today: `unused`

`toolledger unused` reports which configured servers show evidence of
use in local transcripts you explicitly opt into reading:

```bash
toolledger unused --include-transcripts
toolledger unused --evidence-dir path/to/transcripts --days 30
```

`--include-transcripts` reads Claude Code transcripts under
`~/.claude/projects`. `--evidence-dir` adds directories of JSONL
transcripts in the same shape; because you vouched for them, they count
as evidence covering all clients. `--days N` limits evidence to files
modified in the last N days.

Only structured MCP tool-use records are counted, and only the server
name, tool name, and call count are kept. Transcript content, prompts,
and tool arguments are never stored or printed, and free text that
merely mentions a tool name does not count as use. Results are labeled
evidence-based, not proof: servers from clients the evidence does not
cover are marked "no coverage" rather than unused, and with no evidence
source enabled the command says it cannot judge instead of labeling
everything unused. Add `--tools-file` to price the catalogue cost of
servers with no evidence of use.

## What works today: `snapshot` and `diff`

`toolledger snapshot` writes a secret-free lockfile,
`toolledger.lock.json` by default, recording every server, its transport,
command name or URL host, env and header key names, and risk flags. When
tool definitions are supplied with `--tools-file` or `--probe` (the same
sources as `cost`, with the same consent rules), it also records each
tool name with a SHA-256 hash of its description and input schema, plus
its token cost range:

```bash
toolledger snapshot --tools-file tools.json
toolledger diff --tools-file tools.json
```

The lockfile is safe to commit: no secret values, no command arguments,
no absolute paths with usernames, deterministic ordering, and no
timestamp, so re-snapshotting an unchanged setup produces an identical
file and reports `unchanged`. Writes are atomic. Without tool data the
snapshot is config-level only and says so plainly; `tools` is `null` in
the lockfile, never an empty list pretending the server has no tools.
The format is documented in [docs/lockfile.md](docs/lockfile.md).


`toolledger diff` compares the current setup against the lockfile and
reports drift grouped by severity: servers and tools added or removed,
tool description and schema changes, endpoint (command or host) changes,
env and header key name changes, risk flags appearing or clearing,
disabled state changes, and catalogue and effective cost deltas per
client. Description and schema changes, a changed endpoint, and a new
plaintext secret are high severity. This is the rug-pull and
tool-poisoning early warning: a tool you approved can quietly start
telling the model something different, and the hash change catches it
even when the tool name stays the same.

When either side lacks tool data for a server, diff says tool-level
drift cannot be judged for that server instead of claiming no drift.
Two lockfiles can be compared directly, with no config reading:

```bash
toolledger diff --against old.lock.json --current-file new.lock.json
```

Exit code is `0` with no drift, `1` when drift is found, and `2` for a
missing or malformed lockfile.

## What works today: `check`

`toolledger check` runs CI gates over the current setup:

```bash
toolledger check --tools-file tools.json \
  --max-effective-tokens 8000 \
  --max-growth-percent 10 \
  --fail-on-drift \
  --fail-on-plaintext-secrets
```

Gates: `--max-effective-tokens N` and `--max-catalogue-tokens N` (per
client, against the high estimate), `--max-growth-percent P` (catalogue
growth versus the lockfile), `--fail-on-drift`, and
`--fail-on-plaintext-secrets`. With no gates specified, the
plaintext-secret gate runs, plus the drift gate when a lockfile exists,
and the report says which gates ran. It never silently passes with zero
gates evaluated.

Gates fail closed: a gate that cannot be evaluated, such as a cost limit
with unknown cost or growth with no lockfile tool data, fails with an
explicit reason. Pass `--allow-unknown` to report such gates as skipped
instead. That is a deliberate trade-off for CI: missing data should be a
visible decision, not a green checkmark.

Settings can live in a `toolledger.toml` file in the current directory
(`--config-file PATH` to point elsewhere), and flags override the file:

```toml
[check]
max_effective_tokens = 8000
max_growth_percent = 10
fail_on_drift = true
fail_on_plaintext_secrets = true
lockfile = "toolledger.lock.json"
```

Config files use the standard library `tomllib`, which needs Python
3.11 or later. On Python 3.10, a present config file produces a clear
error and command-line flags still work.

In GitHub Actions, prefer the scorecard Action in this repository,
which runs the gates and posts one updating pull request comment. See
[docs/github-action.md](docs/github-action.md) for the workflow,
inputs, and required permissions. Until the package is published to
PyPI, use its `install-from: source` fallback.

Commit `toolledger.lock.json` and the `tools.json` definitions file so
CI compares against the reviewed state. In CI, `--tools-file` is the
right source; `--probe --yes` also works where running the servers is
acceptable.

## What works today: `card`

`toolledger card` combines scan, cost, unused evidence, and drift into
one score card with a transparent A to F grade. The rubric is
published in [docs/grading.md](docs/grading.md): plaintext secrets
deduct heavily, other risk flags, effective cost bands, no-evidence
cost share, and drift deduct by severity, and every deduction is
listed on the card.

Missing data never inflates the grade. When cost or drift cannot be
judged, the card is labeled provisional and the score is capped (no
cost data at all caps at C; partial cost data or unjudged drift caps
at B), with the reasons listed. With no servers found there is no
grade, rather than a flattering A for an empty setup.

```bash
toolledger card --tools-file tools.json --include-transcripts
toolledger card --probe --format markdown
toolledger card --format html --output card.html
toolledger card --format svg --output card.svg --badge badge.svg
toolledger card --json
```

Formats: terminal (default, plain text, color only on a terminal with
`NO_COLOR` unset), markdown for pull request comments, a single
self-contained HTML file with inline CSS and no scripts or external
resources, a standalone SVG card, and `--json`. `--output PATH`
writes atomically to a file instead of stdout. `--badge PATH` also
writes a shields-style static SVG badge (label `toolledger`, value
grade plus heaviest-client effective tokens, color by grade),
generated locally with no network. Commit the badge file and reference
it from your README with a relative path:

```markdown
![toolledger](toolledger-badge.svg)
```

A provisional grade shows an asterisk in the badge value, for example
`B* 3.4k tok`. Output is deterministic for identical input; pass
`--date YYYY-MM-DD` to show a date. Server and tool names are escaped
for HTML, SVG, badge, and markdown, and secret values never appear in
any format.

Same fixture setup as above, after `snapshot` and with transcript
evidence enabled (the planted plaintext secret drives the grade):

```text
$ toolledger card --tools-file tools.json --include-transcripts
toolledger card
MCP configuration ledger. Reads your configs, runs nothing, sends nothing.

Grade: D (69/100)
3 server(s) across 2 client(s), 4 known tool(s).
WARNING: 1 plaintext secret(s) in config files, flagged by key name only. Values were not printed or stored.

Client            Servers  Tools  Catalogue      Effective
Claude Code             2      3        120-155          11-24
Cursor                  1      1          36-46            4-8
Token ranges are estimates; effective is turn-zero cost.

Unused: 1 server(s) with no evidence of use, 1 used, 1 with no evidence coverage; no-evidence catalogue cost 37-48 tokens
Drift: none versus toolledger.lock.json

Deductions
  -25  1 plaintext secret(s) in config files
  -1  1 info flag(s) such as auto-install runners
  -5  Catalogue cost of servers with no evidence of use is 24% of known catalogue cost
```

The GitHub Action in this repository posts this card as one updating
pull request comment with gate results and drift. See
[docs/github-action.md](docs/github-action.md).

## What works today: `report`

`toolledger report` writes one self-contained HTML file,
`toolledger-report.html` by default, that visualizes the whole setup.
Open it in any browser. It is the page to look at when the terminal
output is not enough:

- Grade and score, with deductions ordered by points recoverable and
  a plain note on what to fix for each one. A provisional grade says
  what data is missing and what supplying it would uncap.
- Catalogue versus effective turn-zero cost per client as paired
  bars, so the deferral gap is visible, with the numbers also in a
  table. Clients with no tool data show as unknown, never as zero.
- Per-server cost bars, expandable to per-tool bars, heaviest tools
  called out, and unpriced servers in their own section with how to
  get numbers. A filter box narrows the server list; the page is
  fully readable with JavaScript disabled.
- Risk flags grouped by severity, each with what it means and what
  to do about it. Unused-server evidence and drift versus the
  lockfile get their own sections, with honest not-assessed and
  no-lockfile states instead of empty space.

```bash
toolledger report --tools-file tools.json --include-transcripts
toolledger report --probe --open
toolledger report --output ~/Desktop/mcp-report.html
```

Inline CSS and SVG only: no external resources, no fonts, no images,
no network needed to view it, and a Content-Security-Policy meta tag
blocks external loads. Light and dark mode follow the system setting,
it fits a phone screen, and it prints cleanly. Same inputs as `card`
(discovery, `--tools-file`, `--probe` with consent, evidence options,
`--against`, `--date`); `--open` opens the file in your default
browser, only when passed. Output is deterministic for identical
input. A generated example from a fictional four-client fixture is in
[examples/report-example.html](examples/report-example.html).

## Use it from your AI assistant

This repository also packages toolledger as an agent skill
(`skills/toolledger/SKILL.md`) with plugin manifests for Claude
(`.claude-plugin/`) and Cursor (`.cursor-plugin/`). The skill teaches
an AI coding assistant to run the audit for you: scan read-only first,
explain catalogue versus effective cost as ranges, check for unused
servers only with your transcript opt-in, and treat changed tool
descriptions as drift worth your attention. It asks before installing
anything, never probes servers without your consent, and never prints
secret values.

Status, honestly: the packaging is built and tested, but the package
is not published to PyPI yet, so there is no working one-line skill
install today. Install from GitHub as shown at the top.

## Usage

From a checkout, with no dependencies to install (Python 3.10 or later,
standard library only):

```bash
PYTHONPATH=src python3 -m toolledger scan
PYTHONPATH=src python3 -m toolledger cost --tools-file tools.json
PYTHONPATH=src python3 -m toolledger unused --include-transcripts
PYTHONPATH=src python3 -m toolledger snapshot --tools-file tools.json
PYTHONPATH=src python3 -m toolledger diff --tools-file tools.json
PYTHONPATH=src python3 -m toolledger check --fail-on-drift
PYTHONPATH=src python3 -m toolledger card --tools-file tools.json --include-transcripts
PYTHONPATH=src python3 -m toolledger report --tools-file tools.json --include-transcripts --open
```

Or install the checkout into your environment:

```bash
pip install .
toolledger scan
toolledger scan --json
toolledger scan --config path/to/mcp.json --config path/to/other.json
toolledger cost --probe
toolledger unused --include-transcripts --days 30
```

Options:

- `--config PATH` (repeatable): scan only these files instead of discovery.
- `--home PATH`: search a different home directory. Mainly for tests.
- `--project-dir PATH`: project directory for `.mcp.json`, `.cursor`, and
  `.vscode` configs. Defaults to the current directory.
- `--json`: machine-readable output with a stable `schema_version`.
- `cost` adds `--tools-file`, `--server`, `--probe`, `--yes`, and
  `--timeout`. `unused` adds `--include-transcripts`, `--evidence-dir`,
  `--days`, `--tools-file`, and `--server`.
- `snapshot`, `diff`, `check`, `card`, and `report` accept the same
  `--tools-file`, `--server`, `--probe`, `--yes`, and `--timeout`
  tool-source options. `snapshot` adds `--output`; `diff` adds
  `--against` and `--current-file`; `check` adds the gate flags,
  `--allow-unknown`, `--lockfile`, and `--config-file`; `card` adds
  the evidence options, `--against`, `--format`, `--output`,
  `--badge`, and `--date`; `report` adds the evidence options,
  `--against`, `--output`, `--open`, and `--date`.

Exit codes: `0` means the command completed cleanly, `1` means the
report was produced but something needs attention (a config file missing
when named with `--config`, malformed, or skipped; a tools file that
could not be matched; a probe that failed, timed out, or was
unsupported; no evidence files found; drift found by `diff`; or a failed
`check` gate; or a `card` or `report` with config errors, drift,
or plaintext secrets). Declining a probe prompt is not a problem and exits `0`. Usage
errors exit with `2`, as usual for argparse, and so do a missing or
malformed lockfile and an invalid check config file.

Note on Codex TOML: parsing uses the standard library `tomllib`, which
needs Python 3.11 or later. On Python 3.10 the Codex config is reported as
skipped and everything else still scans.

## How this compares

Context-cost tracking for MCP already exists, and some of it is good.
This table is based on research from December 2026; check each
project for its current state, and use whichever fits your need.

| Tool | What it does well | Where toolledger differs |
| --- | --- | --- |
| mcpweigh | Per-server and per-tool context weighing across clients, cost-limit gate, snapshot diff, HTML report | Effective turn-zero cost per client with deferral modeling, unused-server evidence, score card and badge, no-execution trust posture |
| ctx-burn | Context cost tracking for MCP setups | Cross-client catalogue versus effective comparison, drift lockfile, CI gates, card |
| mcp-scope | Context token profiling for MCP servers | Unused evidence, drift and rug-pull warnings, grade and badge |
| mcpdrift | Drift lockfiles for tool definitions | Cost and unused reporting, score card, PR Action |
| MCP doctor and health-check CLIs | Config discovery and server health checks | Layer above health: cost, unused, drift, and grading, without running servers by default |

toolledger aims at the combination none of them cover together:
effective turn-zero cost per client (accounting for clients that defer
tool loading), unused-server evidence, drift lockfile and CI gates, a
shareable score card and badge, and later a team profile and a Spring
and enterprise bridge, all under a strict no-execution, no-network,
no-telemetry trust posture.

## Security posture

- No server is executed by default. Probing happens only with
  `--probe` on `cost`, `snapshot`, `diff`, `check`, or `card`, per
  server, after
  the exact command is shown and you consent (or pass `--yes`
  explicitly). No shell, scrubbed environment, timeout, output cap,
  process group killed on overrun.
- No network calls, no telemetry, no accounts, no cloud storage.
  Remote servers are never contacted.
- Transcripts are read only when you opt in, and only MCP tool names
  and counts are extracted. Content is never stored or printed.
- Secret values are never printed or stored. Reports carry file path, key
  name, secret type, and length class only.
- URL credentials and query strings are stripped; only the host is shown.
- Config files are read-only inputs. The only files toolledger writes
  are its own lockfile, card, and badge outputs, atomically. The
  lockfile holds hashes and key names, never secret values or command
  arguments. Card formats escape user-controlled names, and secret
  values appear in none of them.
- Full policy and reporting instructions: [SECURITY.md](SECURITY.md).
  Method and format docs: [cost model](docs/cost-model.md),
  [lockfile](docs/lockfile.md), [grading](docs/grading.md),
  [GitHub Action](docs/github-action.md).

Found a case where a secret value can leak into output? That is the most
important bug class for this project. Please report it privately as
described in [SECURITY.md](SECURITY.md), with a fake planted value,
never a real credential.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Tests use the standard library
`unittest` runner, so there is nothing to install:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

Apache-2.0. See [LICENSE](LICENSE).
