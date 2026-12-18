# Lockfile format

`toolledger snapshot` writes `toolledger.lock.json` by default
(`--output PATH` to change it). The lockfile is designed to be committed:
it contains no secret values, no command arguments, and no absolute paths
with usernames, and it has no timestamp, so re-snapshotting an unchanged
setup produces a byte-identical file. Writes are atomic (temporary file
plus rename) and the file is created with owner-only permissions
(`0600`) where the platform supports it.

## Top level

| Field | Meaning |
| --- | --- |
| `schema_version` | Lockfile format version. Currently `1`. |
| `kind` | Always `toolledger_lockfile`. |
| `toolledger_version` | Version that wrote the file. Informational. |
| `tool_data` | `full` when every server has tool definitions, `partial` when some do, `none` for a config-level snapshot. |
| `servers` | One entry per configured server, deterministically sorted. |
| `clients` | Per-client totals. Recomputed on load, so hand edits cannot fake them. |

## Server entries

Each server entry records `client`, `name`, `scope`, `source`
(home-relative where possible; absolute paths are reduced to the file
name), `transport`, `endpoint` (command basename or URL host only),
`disabled`, `env_keys` and `header_keys` (names only, never values),
`risk_flags` (code, severity, and for secrets the key name, type, and
length class), and `data_source` (`tools_file`, `probe`, or `unknown`).

When tool definitions were available, `tools` is a list sorted by name.
Each tool entry has:

- `name`
- `description_sha256`: SHA-256 of the description text.
- `input_schema_sha256`: SHA-256 of the canonical JSON of `inputSchema`
  (sorted keys, compact separators).
- `tokens`: the estimated token cost range, `{"low": ..., "high": ...}`,
  using the method in [cost-model.md](cost-model.md).

The server also carries `catalogue_tokens`,
`effective_turn_zero_tokens`, and `effective_basis`.

When no tool definitions were available for a server, `tools` is `null`,
not an empty list. An empty list means the server genuinely reported
zero tools; `null` means unknown, and `diff` and `check` treat the two
differently. Tool-level drift cannot be judged for a server whose
`tools` is `null` on either side.

## Client totals

Each client entry has `servers`, `servers_with_tool_data`, `tool_count`,
`catalogue_tokens`, and `effective_turn_zero_tokens`. Token totals are
`null` unless every server for that client has tool data, because a
partial sum presented as a total would understate the cost. The `check`
cost-limit gates still use partial sums internally: if the known part
alone exceeds a limit, the gate fails.

## Compatibility

`diff` and `check` reject a lockfile whose `schema_version` they do not
understand, with exit code `2`. Missing or malformed lockfiles are also
exit code `2`, with a message saying what is wrong. A missing lockfile
is different from drift and is never reported as drift.
