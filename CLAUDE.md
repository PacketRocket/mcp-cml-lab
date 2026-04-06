# mcp-cml-lab

MCP server for Cisco Modeling Labs 2.9. Exposes CML operations as MCP tools.

## Setup

```bash
uv venv .venv && uv pip install -e .
```

## Running

Environment variables required:
- `CML_URL` - Big CML server URL (UCS, heavy nodes)
- `CML_SMALL_URL` - Small CML server URL (lightweight, always on)
- `CML_PASS` - CML password (shared by both servers)
- `CML_USER` - CML username (default: `admin`)
- `CML_SSL_VERIFY` - SSL verification (default: `false`)

```bash
CML_URL=https://cml-big.example.com CML_SMALL_URL=https://cml-small.example.com CML_PASS=secret mcp-cml-lab
```

## Architecture

- Single-file MCP server: `src/mcp_cml_lab/server.py`
- Uses `virl2_client` (official Cisco CML Python SDK) for all CML operations
- Uses `mcp[cli]` with FastMCP for the MCP server framework
- Dual CML server support: "big" (UCS) and "small" (lightweight, always on)
- Lazy client initialization on first tool call per server

## Dual CML servers

- **Big CML** (`server="big"`): UCS-hosted, for heavy node types (CSR1000v, IOSXRv9000, NX-OSv, ASAv, Cat8000v, Cat9000v, etc.)
- **Small CML** (`server="small"`): Lightweight (16GB/8vCPU), always on, for alpine, IOL, IOL-XE, IOSvL2, unmanaged_switch, external_connector, and containers
- Tools that create labs accept a `server` parameter to choose which CML
- Tools that operate on existing `lab_id` auto-detect which server has the lab
- `lab_list` and `lab_find_by_title` default to `server="all"` to search both

## Key conventions

- All tool functions follow the pattern: `{resource}_{action}` (e.g., `lab_create`, `node_start`)
- Lab operations require `lab_id`, node operations require `lab_id` + `node_id`
- The `_get_client(server)` helper manages per-server CML connections
- The `_get_lab()` helper auto-detects which server owns the lab
