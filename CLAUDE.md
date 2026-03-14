# mcp-cml-lab

MCP server for Cisco Modeling Labs 2.9. Exposes CML operations as MCP tools.

## Setup

```bash
uv venv .venv && uv pip install -e .
```

## Running

Environment variables required:
- `CML_URL` - CML server URL (e.g., `https://192.168.1.1`)
- `CML_PASS` - CML password
- `CML_USER` - CML username (default: `admin`)
- `CML_SSL_VERIFY` - SSL verification (default: `false`)

```bash
CML_URL=https://cml.example.com CML_PASS=secret mcp-cml-lab
```

## Architecture

- Single-file MCP server: `src/mcp_cml_lab/server.py`
- Uses `virl2_client` (official Cisco CML Python SDK) for all CML operations
- Uses `mcp[cli]` with FastMCP for the MCP server framework
- Lazy client initialization on first tool call

## Key conventions

- All tool functions follow the pattern: `{resource}_{action}` (e.g., `lab_create`, `node_start`)
- Lab operations require `lab_id`, node operations require `lab_id` + `node_id`
- The `_get_client()` helper manages the singleton CML connection
- The `_get_lab()` helper joins an existing lab by ID
