# Security policy

toolledger reads MCP config files, which often sit next to real
credentials. Its trust headline is the product: reads your configs,
runs nothing, sends nothing.

## Design commitments

- No server is executed by default. Probing happens only with
  `--probe`, per server, after the exact command is shown with
  secret-looking arguments redacted and you consent, or when you pass
  `--yes` explicitly. Probes use no shell, a scrubbed environment, a
  timeout, and an output cap, and the process group is killed on
  overrun.
- No network calls. Remote MCP servers are never contacted, no
  credentials are sent anywhere, and there is no telemetry, account,
  or cloud storage.
- Secret values are never printed or stored. Reports, lockfiles,
  cards, badges, and PR comments carry file path, key name, secret
  type, and length class only. URL credentials and query strings are
  stripped; only the host is shown. Command arguments are never
  printed.
- Transcripts are read only when you opt in, and only MCP tool names
  and call counts are extracted. Content is never stored or printed.
- Config files are read-only inputs. toolledger writes only its own
  lockfile, card, and badge outputs, atomically.
- Zero runtime dependencies, so the supply chain is the Python
  standard library plus this package.

## Reporting a vulnerability

The most important bug class for this project is a secret value
leaking into any output: text, JSON, lockfile, card, badge, or PR
comment. Terminal or markup injection through a crafted server or
tool name is the second.

Please report security issues privately through GitHub Security
Advisories on this repository ("Report a vulnerability" under the
Security tab) once the repository is public. Include a reproduction
with a fake planted value, never a real credential. If you already
pasted real output somewhere public, rotate the credential first,
then report.

Supported versions: the latest release only, once releases exist.
This is a pre-release project; there are no supported versions yet.
