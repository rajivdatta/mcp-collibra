#!/usr/bin/env python3
"""Collibra Core REST MCP server.

Pairs with the existing `powerbi` / `powerbi-modeling-mcp` servers: those read the
Power BI semantic model (tables, columns, measures, DAX); this one owns the Collibra
side so a Claude session can push that detail onto the report's Collibra asset page.

Auth: Collibra Core REST 2.0, username/password session (cookie + CSRF token), with
automatic re-login on 401. Credentials come from a local .env (see .env.example).

Three tiers of tools:
  * read/discovery  - ping, find/get assets, list metamodel (asset/attribute/relation
                      types, domains, communities), plus a generic GET explorer.
  * write           - create asset, set attribute, add relation, bulk Import API + job
                      polling. Blocked when COLLIBRA_READONLY is truthy.
  * generic         - collibra_request(): low-level escape hatch for any endpoint.
"""

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Optional

import httpx
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv(Path(__file__).with_name(".env"))


def _log(msg: str) -> None:
    sys.stderr.write(f"[collibra-mcp] {msg}\n")
    sys.stderr.flush()


def _bool_env(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


BASE_URL = (os.environ.get("COLLIBRA_BASE_URL") or "").rstrip("/")
USERNAME = os.environ.get("COLLIBRA_USERNAME") or ""
PASSWORD = os.environ.get("COLLIBRA_PASSWORD") or ""
VERIFY_SSL = _bool_env("COLLIBRA_VERIFY_SSL", True)
READONLY = _bool_env("COLLIBRA_READONLY", False)
API = f"{BASE_URL}/rest/2.0"


class CollibraClient:
    """Thin Collibra Core REST client with session (cookie + CSRF) auth."""

    def __init__(self) -> None:
        self._client = httpx.Client(timeout=httpx.Timeout(90.0), verify=VERIFY_SSL)
        self._csrf: Optional[str] = None
        self._lock = threading.Lock()

    def login(self) -> dict:
        if not BASE_URL or not USERNAME or not PASSWORD:
            raise RuntimeError(
                "Collibra not configured. Set COLLIBRA_BASE_URL, COLLIBRA_USERNAME "
                "and COLLIBRA_PASSWORD in mcp-collibra/.env"
            )
        resp = self._client.post(
            f"{API}/auth/sessions",
            json={"username": USERNAME, "password": PASSWORD},
        )
        resp.raise_for_status()
        data = resp.json() if resp.content else {}
        # CSRF token is required on state-changing calls under cookie auth.
        self._csrf = data.get("csrfToken") or self._csrf
        _log(f"Authenticated to {BASE_URL} as {USERNAME}")
        return data

    def request(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
        json_body: Any = None,
    ) -> Any:
        method = method.upper()
        if READONLY and method != "GET":
            raise RuntimeError(
                f"COLLIBRA_READONLY is on - refusing {method} {path}. "
                "Set COLLIBRA_READONLY=false in .env to allow writes."
            )
        url = path if path.startswith("http") else f"{API}/{path.lstrip('/')}"

        def _do() -> httpx.Response:
            headers = {}
            if method != "GET" and self._csrf:
                headers["X-CSRF-TOKEN"] = self._csrf
            return self._client.request(
                method, url, params=params, json=json_body, headers=headers
            )

        with self._lock:
            if self._csrf is None and (USERNAME and PASSWORD):
                self.login()
            resp = _do()
            if resp.status_code in (401, 403):
                _log(f"{resp.status_code} on {method} {path} - re-authenticating")
                self.login()
                resp = _do()

        if resp.status_code >= 400:
            raise RuntimeError(
                f"Collibra {method} {path} -> {resp.status_code}: {resp.text[:1000]}"
            )
        if not resp.content:
            return {"status": resp.status_code}
        ctype = resp.headers.get("content-type", "")
        return resp.json() if "json" in ctype else resp.text


client = CollibraClient()
mcp = FastMCP("collibra")


def _resolve_asset_type_id(type_name: Optional[str], type_id: Optional[str]) -> Optional[str]:
    if type_id:
        return type_id
    if not type_name:
        return None
    res = client.request(
        "GET", "assetTypes", params={"name": type_name, "nameMatchMode": "EXACT", "limit": 1}
    )
    results = res.get("results", []) if isinstance(res, dict) else []
    return results[0]["id"] if results else None


# --------------------------------------------------------------------------- #
# Read / discovery tools
# --------------------------------------------------------------------------- #
@mcp.tool()
def collibra_ping() -> dict:
    """Verify connectivity and auth. Returns the current Collibra session/user and base URL."""
    client.login()
    current = client.request("GET", "auth/sessions/current")
    return {"baseUrl": BASE_URL, "readonly": READONLY, "session": current}


@mcp.tool()
def collibra_find_assets(
    name: Optional[str] = None,
    type_name: Optional[str] = None,
    type_id: Optional[str] = None,
    domain_id: Optional[str] = None,
    name_match: str = "ANYWHERE",
    limit: int = 50,
) -> dict:
    """Search assets by name and/or asset type and/or domain.

    name_match: EXACT | START | END | ANYWHERE. Pass type_name (e.g. 'Report',
    'Data Set', 'Column') and it is resolved to its id automatically.
    """
    params: dict[str, Any] = {"limit": limit}
    if name:
        params["name"] = name
        params["nameMatchMode"] = name_match
    resolved = _resolve_asset_type_id(type_name, type_id)
    if resolved:
        params["typeId"] = resolved
    if domain_id:
        params["domainId"] = domain_id
    return client.request("GET", "assets", params=params)


@mcp.tool()
def collibra_get_asset(
    asset_id: str, include_attributes: bool = True, include_relations: bool = True
) -> dict:
    """Get one asset, optionally with all its attributes and relations."""
    out: dict[str, Any] = {"asset": client.request("GET", f"assets/{asset_id}")}
    if include_attributes:
        out["attributes"] = client.request(
            "GET", "attributes", params={"assetId": asset_id, "limit": 1000}
        )
    if include_relations:
        out["relations"] = client.request(
            "GET", "relations", params={"sourceId": asset_id, "limit": 1000}
        )
        out["relations_incoming"] = client.request(
            "GET", "relations", params={"targetId": asset_id, "limit": 1000}
        )
    return out


@mcp.tool()
def collibra_get_attributes(asset_id: str, limit: int = 1000) -> dict:
    """List all attributes (Description, Definition, custom fields, ...) of an asset."""
    return client.request("GET", "attributes", params={"assetId": asset_id, "limit": limit})


@mcp.tool()
def collibra_list_asset_types(name: Optional[str] = None, limit: int = 500) -> dict:
    """List asset types in the operating model (e.g. Report, Data Set, Table, Column, Measure)."""
    params: dict[str, Any] = {"limit": limit}
    if name:
        params["name"] = name
        params["nameMatchMode"] = "ANYWHERE"
    return client.request("GET", "assetTypes", params=params)


@mcp.tool()
def collibra_list_attribute_types(name: Optional[str] = None, limit: int = 500) -> dict:
    """List attribute types (Description, Definition, DAX expression, etc.)."""
    params: dict[str, Any] = {"limit": limit}
    if name:
        params["name"] = name
        params["nameMatchMode"] = "ANYWHERE"
    return client.request("GET", "attributeTypes", params=params)


@mcp.tool()
def collibra_list_relation_types(limit: int = 1000) -> dict:
    """List relation types (source type, role/co-role, target type) - the lineage edges."""
    return client.request("GET", "relationTypes", params={"limit": limit})


@mcp.tool()
def collibra_list_domains(name: Optional[str] = None, limit: int = 500) -> dict:
    """List domains. Writes target a domain, so this finds where Edge put the PBI assets."""
    params: dict[str, Any] = {"limit": limit}
    if name:
        params["name"] = name
        params["nameMatchMode"] = "ANYWHERE"
    return client.request("GET", "domains", params=params)


@mcp.tool()
def collibra_list_communities(name: Optional[str] = None, limit: int = 500) -> dict:
    """List communities (top of the Collibra hierarchy)."""
    params: dict[str, Any] = {"limit": limit}
    if name:
        params["name"] = name
        params["nameMatchMode"] = "ANYWHERE"
    return client.request("GET", "communities", params=params)


@mcp.tool()
def collibra_get(path: str, params_json: Optional[str] = None) -> Any:
    """Generic read-only GET against any /rest/2.0 path. Use for ad-hoc discovery.

    path: e.g. 'assetTypes', 'assets/<id>', 'jobs/<id>'.
    params_json: optional JSON object string of query params.
    """
    params = json.loads(params_json) if params_json else None
    return client.request("GET", path, params=params)


# --------------------------------------------------------------------------- #
# Write tools (blocked when COLLIBRA_READONLY is truthy)
# --------------------------------------------------------------------------- #
@mcp.tool()
def collibra_create_asset(
    name: str,
    type_id: str,
    domain_id: str,
    display_name: Optional[str] = None,
    status_id: Optional[str] = None,
) -> dict:
    """Create an asset (e.g. a Measure/Column under a Data Set domain)."""
    body: dict[str, Any] = {"name": name, "typeId": type_id, "domainId": domain_id}
    if display_name:
        body["displayName"] = display_name
    if status_id:
        body["statusId"] = status_id
    return client.request("POST", "assets", json_body=body)


@mcp.tool()
def collibra_set_attribute(
    asset_id: str,
    type_id: str,
    value: str,
    attribute_id: Optional[str] = None,
) -> dict:
    """Set an attribute value on an asset (e.g. Description, DAX expression).

    Pass attribute_id to update an existing attribute; omit it to add a new one.
    """
    if attribute_id:
        return client.request(
            "PATCH", f"attributes/{attribute_id}", json_body={"value": value}
        )
    return client.request(
        "POST", "attributes", json_body={"assetId": asset_id, "typeId": type_id, "value": value}
    )


@mcp.tool()
def collibra_add_relation(source_id: str, target_id: str, type_id: str) -> dict:
    """Create a relation between two assets (lineage / report-uses-dataset edge)."""
    return client.request(
        "POST",
        "relations",
        json_body={"sourceId": source_id, "targetId": target_id, "typeId": type_id},
    )


@mcp.tool()
def collibra_import_json(operations_json: str, simulation: bool = False) -> dict:
    """Bulk idempotent upsert via the Collibra Import API.

    operations_json: a JSON array string of import commands (assets, attributes,
    relations identified by name+domain). This is the preferred path for syncing
    many measures/tables/columns at once. Returns a job; poll with collibra_job_status.
    simulation=True validates without persisting (dry run).
    """
    operations = json.loads(operations_json)
    params = {"simulation": "true"} if simulation else None
    return client.request("POST", "import/json", params=params, json_body=operations)


@mcp.tool()
def collibra_job_status(job_id: str) -> dict:
    """Get the status/result of an async job (e.g. an import submitted above)."""
    return client.request("GET", f"jobs/{job_id}")


@mcp.tool()
def collibra_request(
    method: str,
    path: str,
    params_json: Optional[str] = None,
    body_json: Optional[str] = None,
) -> Any:
    """Low-level escape hatch for any Core REST call (subject to COLLIBRA_READONLY).

    method: GET/POST/PATCH/PUT/DELETE. path: e.g. 'assets'. params_json/body_json:
    optional JSON strings. Use only when a typed tool above does not cover the call.
    """
    params = json.loads(params_json) if params_json else None
    body = json.loads(body_json) if body_json else None
    return client.request(method, path, params=params, json_body=body)


if __name__ == "__main__":
    _log(f"Starting Collibra MCP (base={BASE_URL or 'UNSET'}, readonly={READONLY})")
    mcp.run()
