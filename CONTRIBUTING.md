# Contributing to proxsight

Thanks for helping. proxsight is deliberately small: a read-only, auditable MCP server.
Changes that keep it that way are the easiest to merge.

## Setup

You need [uv](https://docs.astral.sh/uv/). It installs the right Python for you.

```bash
git clone https://github.com/viowins/proxsight && cd proxsight
uv sync
```

## Checks

CI runs these on Python 3.11, 3.12 and 3.13. Run them before opening a pull request:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

`uv run ruff format .` fixes formatting. mypy runs in strict mode over `src` and `tests`.

## Tests

- Unit tests mock the Proxmox API with [respx](https://lundberg.github.io/respx/). Every
  request must be mocked; an unmocked request fails the test.
- Every tool needs tests for its normal output, its filters, its error handling, and the
  argument validation that runs before any request.
- `tests/test_security.py` and `tests/test_tls_e2e.py` cover the read-only guarantees,
  secret handling and TLS pinning. Changes to `client.py`, `paths.py` or `config.py`
  usually need a test there too.

### Integration tests (optional)

`tests/test_integration.py` runs a few tools against a real Proxmox VE server. They are
skipped by default. Use a token with `PVEAuditor` only:

```bash
export PROXSIGHT_IT_URL=https://pve.example.com:8006
export PROXSIGHT_IT_TOKEN_ID='proxsight@pve!mcp'
export PROXSIGHT_IT_TOKEN_SECRET=...           # or read -s to keep it out of history
export PROXSIGHT_IT_FINGERPRINT=...             # optional, for self-signed certificates
uv run pytest -m integration -v
```

## Rules for changes

**No real data in the repository.** Fixtures, docs, examples and issues use `example.com`
hosts, the documentation IP ranges (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`)
and made-up names. Never commit real hostnames, IPs, tokens or output copied from a real
server. If you found a bug on a real server, rebuild the response shape with fake values.

**Adding an API endpoint.**

1. Add a template to `TEMPLATES` in `src/proxsight/paths.py`. Every placeholder needs a
   validator in `_VALIDATORS`.
2. The endpoint must be read-only, must only need audit privileges, and must not
   expose secrets, consoles, shells, file contents or command execution.
3. Explain in the pull request why the endpoint is needed and which privilege it requires.
4. Make sure `test_security.py` still passes. It fails if a forbidden path pattern appears in the
   allow-list.

**Tool output** is read by a language model with limited context. Keep it short and
plain text: human units (`GiB`, `%`, `6h 0m ago`), UTC times, one line per object, no raw
JSON. Cap long lists and say what was left out. When a result may be incomplete
(permissions, an unreachable storage, a timeout), say so in the output.

**Tool descriptions and argument descriptions** are part of the interface. Every argument
needs a `Field(description=...)`. `tests/test_server.py` enforces it.

**Write operations** are not accepted into the read-only tool set. Write support is planned as
a separate, opt-in mode; please open an issue to discuss before working on it.

**The README demo** (`docs/assets/demo.svg`) is generated from real tool output against
mocked demo data. If a tool's output changes, regenerate it with
`uv run python scripts/make_demo.py`.

## Commits and pull requests

- One logical change per pull request, with tests.
- Commit messages: imperative mood, short subject line ("Add pbs_gc tool"), details in the
  body.
- Add a line to the `Unreleased` section of `CHANGELOG.md` for user-visible changes.

## Security issues

Do not open a public issue. See [SECURITY.md](SECURITY.md).
