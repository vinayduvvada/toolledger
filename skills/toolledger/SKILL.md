---
name: toolledger
description: Audit an MCP setup with the toolledger CLI, an MCP configuration ledger. Use when the user asks what their MCP servers cost in context tokens, which configured MCP servers they never use, whether an MCP tool description or schema changed (drift, rug pull), or wants a read-only audit of Claude Code, Claude Desktop, Cursor, VS Code, Codex, or Windsurf MCP configs, a lockfile, CI gates, or a score card. Leads with drift detection and unused-server detection. Read-only by default, executes nothing, sends nothing.
license: Apache-2.0
compatibility: Requires Python 3.10 or later and pipx for installation. Works on macOS, Linux, and Windows.
metadata:
  author: Vinay
  homepage: https://github.com/vinayduvvada/toolledger
---

# toolledger: MCP configuration ledger

toolledger reads MCP client configuration files and reports three things:
what the configured tools cost in context tokens per client, which
configured servers show no evidence of use, and what changed since a
saved lockfile (tool drift). It reads configs, runs nothing, and sends
nothing. There is no telemetry, no account, and no network use in the
default workflow.

## Safety rules, always

- Never print, paste, or summarize secret values. toolledger flags
  likely plaintext secrets by file, key name, type, and length class
  only. Keep it that way in anything you show the user or write to a
  file. If a config file you open yourself contains a secret value, do
  not repeat it.
- Never edit the user's MCP config files without explicit approval for
  the specific change. This skill audits and proposes; the user decides.
- Never run `toolledger cost --probe` or any `--probe` flag without the
  user's explicit consent for probing. Probing launches the configured
  MCP servers locally to ask for their tool lists. toolledger shows the
  exact command and asks per server; do not pass `--yes` unless the
  user told you to skip the prompts.
- Never read transcripts without explicit opt-in. The `--include-transcripts`
  and `--evidence-dir` flags read local session transcripts to count tool
  use. Ask first, explain that only server and tool names and counts are
  extracted, and never quote transcript content back.
- Redact private paths when sharing output outside the conversation.
  toolledger already prints home-relative paths; keep usernames and
  absolute home paths out of anything pasted into issues or chats.
- Install nothing without consent, and never install from an unpinned
  or unofficial source. See the install step below.

## Step 1: check whether toolledger is installed

Run:

```bash
toolledger --version
```

If it prints a version, continue to Step 2.

If it is not installed, ask the user before installing anything. Say
what will be installed, from where, and that it is a local CLI with no
telemetry. Only after the user agrees, install a pinned version:

```bash
pipx install "toolledger==0.1.0"
```

Use the latest released version the user approves if 0.1.0 is not
current. If pipx is missing, explain the options and let the user
choose; do not install pipx or Python for them without consent.

Maintainer note: toolledger is pre-release at the time this skill was
written and may not be on PyPI yet. If the pinned install fails because
the package is not published, stop and tell the user plainly. Do not
fall back to installing from a random fork, a URL, or a shell script.
Running from a local checkout the user provides is fine.

## Step 2: scan, read-only

```bash
toolledger scan --json
```

This discovers MCP configs across Claude Code, Claude Desktop, Cursor,
VS Code, Codex, and Windsurf, and lists every configured server with
transport, command name or URL host, and risk flags. Nothing is
executed. Summarize for the user: servers per client, any plaintext
secret flags (by key name only), non-HTTPS remotes, shell-wrapped
commands, and auto-install runners. Exit code 1 means config problems
were found and reported; the scan still completed. Exit code 2 is a
usage error; fix the flags, do not retry blindly.

## Step 3: cost, with honest unknowns

```bash
toolledger cost --json
```

Tool definitions are not stored in config files, so without a data
source toolledger reports cost as unknown and says how to get real
numbers. Never invent a cost for a server marked unknown.

Two ways to get real tool definitions, in order of preference:

1. A tools file the user already has:
   `toolledger cost --tools-file tools.json --json`
2. Probing, only with explicit consent as described in the safety
   rules: `toolledger cost --probe --json`. Probing is stdio only,
   shows each command first, uses a scrubbed environment, and never
   contacts remote servers.

Interpretation: each client gets a catalogue cost (every configured
tool in full) and an effective turn-zero cost (what the client is
modeled to load before the first prompt, after deferred tool loading
such as Claude Code tool search). Token counts are ranges from a
documented heuristic, not exact tokenizer counts. Report them as
ranges and name the method when the user asks how sure the numbers are.

## Step 4: unused servers, opt-in evidence only

Only if the user agrees to transcript reading:

```bash
toolledger unused --include-transcripts --json
```

This counts MCP tool calls in local Claude Code transcripts. Only
server names, tool names, and counts are extracted. Labels matter:
"no evidence of use" is not proof a server is unused, "no coverage"
means the evidence does not cover that client, and "cannot judge"
means no evidence source was enabled. Present the labels as they are.
Propose removals as suggestions for the user to approve, never as
automatic cleanup. Adding `--tools-file` prices the no-evidence
servers, which is usually the number the user cares about.

## Step 5: drift, lockfile, and CI gates

Create or update the lockfile when the user wants a baseline:

```bash
toolledger snapshot
toolledger diff --json
toolledger check --json
```

The lockfile (`toolledger.lock.json`) is deterministic and safe to
commit: no secrets, no command arguments, no usernames, per-tool
description and schema hashes when tool data is available. `diff`
reports added or removed servers and tools, changed descriptions or
schemas (treat these as high severity; a silently changed tool
description is the rug-pull pattern), new risk flags, and cost deltas.
If tool data is missing on one side, diff says drift cannot be judged
for those servers; do not claim the setup is clean. `check` runs CI
gates (cost limits, growth percent, drift, plaintext secrets) and
fails closed when a gate cannot be evaluated.

## Step 6: score card and report

```bash
toolledger card
toolledger report --output toolledger-report.html
```

`card` prints a graded score card (terminal, markdown, HTML, SVG, or
JSON) with every deduction itemized. Missing cost or drift data caps
the grade and labels it provisional; explain the cap instead of
presenting the grade as final. `report` writes one self-contained HTML
dashboard the user can open locally. Offer `--open` only if the user
wants the browser opened.

## How to present results

Lead with the findings the user can act on, in this order: drift or
changed tool descriptions, plaintext secrets by key name, servers with
no evidence of use and what they cost, then the heaviest clients by
effective turn-zero cost. Keep token numbers as ranges. State what was
not assessed (for example, unused without transcript opt-in, or cost
without tool data) in one short line. End with concrete next steps the
user can approve, such as removing a named server, moving a secret to
an environment reference, or committing the lockfile and adding the
check gate to CI.
