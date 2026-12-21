# mcp-collibra — Collibra MCP server

A local [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server for the
**Collibra Core REST API (2.0)**. It lets an MCP client (Claude Desktop, Claude Code,
VS Code, …) read and write Collibra assets, attributes and relations.

The main use case: push **Power BI semantic-model detail** (tables, columns, measures,
DAX, descriptions) onto a report's Collibra asset page. Collibra Edge keeps the basic
inventory and lineage in sync; this server fills in the rich detail Edge does not push.
It pairs with a Power BI MCP server that reads the model, such as
[mcp-powerbi](https://github.com/rajivdatta/mcp-powerbi).

**Read-only by default.** Every write tool refuses while `COLLIBRA_READONLY=true`
(the shipped value).

## Tools

**Read / discovery**

| Tool | What it does |
| --- | --- |
| `collibra_ping` | Verify the connection and sign-in |
| `collibra_find_assets` | Search assets, optionally by asset type name or id |
| `collibra_get_asset` | One asset's details |
| `collibra_get_attributes` | All attributes on an asset |
| `collibra_list_asset_types` | Asset types in the metamodel |
| `collibra_list_attribute_types` | Attribute types in the metamodel |
| `collibra_list_relation_types` | Relation types (for lineage mapping) |
| `collibra_list_domains` | Domains |
| `collibra_list_communities` | Communities |
| `collibra_get` | Generic GET against any Core API path (explorer) |

**Write** (blocked while `COLLIBRA_READONLY=true`)

| Tool | What it does |
| --- | --- |
| `collibra_create_asset` | Create an asset |
| `collibra_set_attribute` | Set an attribute value on an asset |
| `collibra_add_relation` | Relate two assets |
| `collibra_import_json` | Bulk, idempotent upsert through the Import API; `simulation=true` validates without saving |
| `collibra_job_status` | Status of an import job |
| `collibra_request` | Generic call for anything the other tools don't cover |

## Prerequisites

- **Python 3.10+**
- A Collibra instance and a **service account** with read access, plus write
  privileges on the domains you intend to update

## Setup

### 1. Install

```powershell
git clone https://github.com/rajivdatta/mcp-collibra.git
cd mcp-collibra
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Configure `.env`

```powershell
copy .env.example .env
```

| Variable | Purpose |
| --- | --- |
| `COLLIBRA_BASE_URL` | Your instance, e.g. `https://yourcompany.collibra.com` (no trailing slash, no `/rest/2.0`) |
| `COLLIBRA_USERNAME` / `COLLIBRA_PASSWORD` | Service account for the Core REST API |
| `COLLIBRA_READONLY` | `true` (default) blocks all writes. Set to `false` only once your mapping is verified. |
| `COLLIBRA_VERIFY_SSL` | `true` (default). Set to `false` only if your instance uses a certificate this machine does not trust. |

`.env` is git-ignored — credentials never leave your machine.

### 3. Register with your MCP client

On Windows, point the client at `run_collibra.cmd`. It switches to the repo folder, uses
the venv's Python, and sends server logs to a file in `%TEMP%` so they don't interfere
with the MCP connection.

**Claude Code:**

```powershell
claude mcp add collibra --scope user -- "C:\path\to\mcp-collibra\run_collibra.cmd"
```

**Claude Desktop** (`%APPDATA%\Claude\claude_desktop_config.json`, or
Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "collibra": {
      "command": "C:\\path\\to\\mcp-collibra\\run_collibra.cmd",
      "args": []
    }
  }
}
```

On macOS/Linux, use the venv's Python and `collibra_mcp.py` directly, e.g.
`"command": "/Users/you/mcp-collibra/.venv/bin/python"`,
`"args": ["/Users/you/mcp-collibra/collibra_mcp.py"]`.

Restart the client (fully quit Claude Desktop from the tray icon; run `/mcp` in Claude
Code), then call `collibra_ping` to verify the sign-in.

## Auth

Username/password session against `/rest/2.0/auth/sessions`. The session cookie and
CSRF token are captured on login and reused; a 401/403 triggers one automatic
re-login. SSL verification is on by default.

## Recommended workflow

1. **Discover what Edge created** — `collibra_list_asset_types`,
   `collibra_list_relation_types`, then `collibra_find_assets(type_name="...")` for a
   sample report. This shows the asset types, attribute types and lineage relations to
   map onto.
2. **Map Power BI → Collibra** — decide which model objects become which assets and
   attributes.
3. **Dry run** — set `COLLIBRA_READONLY=false`, run
   `collibra_import_json(..., simulation=true)` and check the result.
4. **Commit** — run the same import without `simulation`, then check it with
   `collibra_job_status`.

## License

MIT — see [LICENSE](LICENSE).
