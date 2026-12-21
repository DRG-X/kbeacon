# Contract generation

From the repository root, install the pinned Node dependencies and regenerate the contracts.

```bash
npm --prefix packages/web ci --ignore-scripts --no-audit --no-fund
uv run --locked python tools/contracts/generate.py
uv run --locked python tools/contracts/generate.py --check
npm --prefix packages/web run typecheck
```

The core schema uses `Snapshot` as its root and includes independently addressable
models under `$defs`. The OpenAPI document describes the FastAPI routes available
in this checkout. The web client derives its request and response types from
that document. Update the Python models and routes when changing a contract.

To inspect the API locally, run `uv run --locked uvicorn lens_server.app:app`
and open `/openapi.json` on the loopback server.
