# Contributing to toolledger

Thanks for helping. toolledger reads MCP config files and reports on
cost, unused servers, and drift. Its trust headline is the product:
reads your configs, runs nothing, sends nothing. Contributions that
weaken that posture will not be merged, however useful they look.

## Development setup

There is nothing to install. The package uses only the Python standard
library and supports Python 3.10 or later.

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m toolledger scan --help
```

To try the CLI against a fixture home instead of your real configs:

```bash
PYTHONPATH=src python3 -m toolledger scan --home /path/to/fixture-home
```

## Ground rules

- Zero runtime dependencies. If a change seems to need one, open an issue
  first and make the case.
- Never execute a configured MCP server outside opt-in probing, and
  never make a network call. Probing is per server, with the exact
  command shown first and consent required unless `--yes` is passed
  explicitly.
- Never print, log, or store a secret value. Reports carry file path,
  key name, secret type, and length class only. Test fixtures use fake
  planted values, never real credentials, and new output paths need a
  planted-secret test.
- Command arguments are never printed, because arguments can contain
  secrets. Show the command name or URL host only.
- A malformed config file must never crash a scan. Report it per file
  and keep going.
- Keep code comments to a single line, and do not put version numbers in
  comments.
- Honest surfaces only: missing data is labeled unknown, cannot judge,
  or provisional with a capped grade. No placeholder output that looks
  real, and no invented numbers.
- Escape user-controlled strings for every output format (terminal,
  markdown, HTML, SVG, badge, JSON), and add an escaping test with
  planted markup when adding a format.
- The GitHub Action logic lives in `.github/scripts/pr_scorecard.py`
  with tests; keep `action.yml` thin and build argument lists, never
  shell strings.

## Adding a client or config location

Add the location to `discovery.py`, add a fixture-based test in
`tests/test_scan.py`, and update the supported-client list in the
README. Prefer home-relative display paths so reports stay safe to
paste into issues.

## Reporting security issues

See [SECURITY.md](SECURITY.md). If you find a way for a secret value
to leak into any output, treat it as the highest priority bug and
report it privately with a fake planted value that reproduces the
leak, never with a real credential.

## License

By contributing, you agree that your contributions are licensed under
the Apache License 2.0, the same license as the project.
