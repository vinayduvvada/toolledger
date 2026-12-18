# Cost model

How `toolledger cost` estimates token cost, and what it does not claim.
Assumptions as of December 17, 2026. Clients change turn-zero tool
loading behavior, so treat the deferral table as dated and check it
against your client version.

## Estimation method

Each tool definition is serialized as compact JSON containing only
`name`, `description`, and `inputSchema`, the parts a client puts in
context. The character count is divided by a chars-per-token range:

- Low estimate: characters / 4.5
- High estimate: characters / 3.5

This is a heuristic range, not a tokenizer count. Providers do not
publish a tokenizer for every current model, and the exact count
depends on the model and on how each client frames tool definitions.
toolledger never reports a single fake-precise number.

## Two numbers per client

- Catalogue cost: every configured tool definition, in full.
- Effective turn-zero cost: what the client is modeled to load before
  the first prompt, after deferral behavior.

## Deferral assumptions (as of December 17, 2026)

| Client | Mode | Assumption |
| --- | --- | --- |
| Claude Code | deferred | Tool search defers full definitions; name stubs load at turn zero. |
| Cursor | deferred | Tools load on demand; name stubs are modeled at turn zero. |
| VS Code | deferred | Copilot virtual tools defer full definitions behind name stubs. |
| Claude Desktop | full | Full definitions load at turn zero. |
| Windsurf | full | Full definitions load at turn zero. |
| Codex | unknown | Not documented well enough to model; effective cost spans stub to full. |
| Anything else | unknown | Effective cost spans stub to full. |

A deferred stub is modeled as the tool name plus 4 to 16 characters of
framing overhead, converted with the same chars-per-token range.

Deferred does not mean free forever: once a client loads a tool for
use, its full definition enters context. Effective turn-zero cost is
the starting line, catalogue cost is the ceiling.

## Where tool definitions come from

Tool definitions are not stored in MCP config files. `cost` uses only
data you supply or approve:

- `--tools-file PATH`: JSON you provide (mapping of server name to
  tools, a raw `tools/list` result, or a JSON-RPC response wrapping
  one).
- `--probe`: runs each stdio server once, only after showing the exact
  command and getting your consent, and asks it for `tools/list`.
  Remote servers are never contacted.

With neither, cost is reported as unknown. toolledger does not guess
tool lists or sizes from server names.
