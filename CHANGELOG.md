# Changelog

All notable changes to toolledger are recorded here. The format follows
Keep a Changelog, and versions follow Semantic Versioning once the first
release is published.

## [0.1.2] - 2026-12-19

### Changed

- README full update: PyPI install in quick start, badges, why
  section with measured numbers, commands table.
- Skill cleanup: published-on-PyPI wording, pinned install updated.
- Root `plugin.json` Agent Plugins manifest for Copilot marketplace intake.

## [0.1.0] - 2026-12-18

First public release: scan, cost, unused, snapshot, diff, check,
card, and report with per-operation tabs, plus skill and plugin
packaging and the pull request scorecard GitHub Action.

### Added

- Skill and plugin packaging: `skills/toolledger/SKILL.md` teaches an
  AI coding assistant to run the audit (consent before install,
  read-only default, probe and transcript opt-in, secret redaction),
  with Claude plugin and marketplace manifests in `.claude-plugin/`
  and a Cursor manifest in `.cursor-plugin/`, all leading with drift
  and unused-server detection.
- `toolledger report`: visual HTML dashboard in one self-contained
  file (`toolledger-report.html` by default, `--output` and `--open`
  supported). Grade with deductions ordered by points recoverable,
  catalogue versus effective turn-zero cost per client as inline SVG
  bars, per-server and per-tool cost bars, risk flags with
  plain-language fixes, unused evidence, and drift sections. No
  external resources, readable with JavaScript disabled, light and
  dark mode, deterministic output. Example in
  `examples/report-example.html`.

- `toolledger card`: score card combining scan, cost, unused
  evidence, and drift, with a transparent A to F deduction rubric
  (`docs/grading.md`). Missing cost or drift data labels the card
  provisional and caps the score. Terminal, markdown, self-contained
  HTML, and SVG formats plus `--json`; `--output` writes atomically;
  `--badge` writes a locally generated shields-style SVG badge.
  User-controlled names are escaped per format and secret values
  appear in no format.
- GitHub Action (`action.yml`): composite action that runs check,
  diff, and card and posts or updates one marker-based pull request
  scorecard comment. Installs from PyPI once published, with a
  from-source fallback for pre-release use. See
  `docs/github-action.md`.
- SECURITY.md, issue and pull request templates, packaging metadata
  and `MANIFEST.in`.

- `toolledger snapshot`: deterministic, secret-free lockfile
  (`toolledger.lock.json`) of servers, transports, key names, risk
  flags, and, with `--tools-file` or `--probe`, tool names with
  description and schema SHA-256 hashes and token cost ranges. Atomic
  write, owner-only permissions, unchanged detection, safe to commit.
  Config-level snapshots record tool data as unknown, not zero.
- `toolledger diff`: drift report versus the lockfile, grouped by
  severity. Description and schema changes, endpoint changes, and new
  plaintext secrets are high severity. Two-lockfile mode with
  `--current-file`; tool-level drift that cannot be judged is reported
  as such instead of as no drift.
- `toolledger check`: CI gates for per-client effective and catalogue
  cost limits, catalogue growth percent versus the lockfile, unreviewed
  drift, and plaintext secrets. Gates fail closed on missing data
  unless `--allow-unknown` is passed. Settings can live in a `[check]`
  table in `toolledger.toml`; flags override the file.

- `toolledger cost`: per-server and per-tool token cost estimates as
  ranges with the method named, catalogue and effective turn-zero cost
  per client under a documented deferral model. Tool definitions come
  from `--tools-file` JSON or opt-in `--probe` (per-server consent,
  exact command shown with secret-looking args redacted, no shell,
  scrubbed environment, timeout, output cap). Without a data source,
  cost is reported as unknown.
- `toolledger unused`: evidence-based unused-server reporting from
  opted-in local transcripts. Only MCP tool names and counts are
  extracted; content is never stored or printed. No-coverage and
  cannot-judge states replace false unused labels.
- Generic descriptor settled as "MCP configuration ledger" across the
  README, package description, and help text.

- Scaffold: zero-dependency Python package (3.10 or later),
  `toolledger` entry point, `python -m toolledger`, CI on Python 3.10
  to 3.13.
- `toolledger scan`: read-only discovery of MCP configs across Claude
  Code, Claude Desktop, Cursor, VS Code, Codex, and Windsurf, with
  transport, command name or URL host, env and header key names, and
  risk flags per server.
- Plaintext secret flagging by file, key name, type, and length class
  only. Secret values are never printed or stored.
- `--config`, `--home`, `--project-dir`, and `--json` options, with
  documented exit codes.
