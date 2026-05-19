"""Async client for the Hostinger developer API (DNS + VPS)."""
# Module docstring — single-purpose statement of what this client wraps.

from __future__ import annotations
# PEP 563 lazy annotations.

from typing import Any
# `Any` for the loose JSON payloads coming back from the Hostinger API.

import httpx
# `httpx` is the async-capable HTTP client used throughout. Compared to
# `requests`, it integrates cleanly with `await` and supports HTTP/2.

from ..config import get_settings


class HostingerError(RuntimeError):
    """Raised on non-2xx responses from the Hostinger API."""
    # Custom exception subclassing RuntimeError. Carries the status code
    # and payload so callers can branch on them.

    def __init__(self, status: int, payload: Any) -> None:
        super().__init__(f"Hostinger API {status}: {payload!r}")
        # `super().__init__(...)` sets the base exception's `args`, used
        # for `str(exc)`. `!r` uses repr() — shows quotes / escapes for
        # easier debugging.
        self.status = status
        self.payload = payload
        # Storing as attributes (not just args) so structured handlers can
        # access them without parsing the string.


class HostingerClient:
    """Thin async wrapper around Hostinger's DNS + VPS endpoints."""
    # Class docstring — purpose statement.

    # Paths verified against https://developers.hostinger.com/ (Postman
    # collection 36145449-4a733c4f-...). The base URL already ends in `/api`,
    # so paths here are relative to that.
    DNS_RECORDS_PATH = "/domains/v1/portfolio/{domain}/dns/records"
    # Class-level string template. `{domain}` is a `str.format` placeholder
    # — kept as a class constant so the URL surface is auditable.
    DNS_RECORD_PATH = "/domains/v1/portfolio/{domain}/dns/records/{record_id}"
    VPS_LIST_PATH = "/vps/v1/virtual-machines"
    VPS_GET_PATH = "/vps/v1/virtual-machines/{vps_id}"

    def __init__(
        self,
        token: str | None = None,
        base_url: str | None = None,
        *,
        # `*,` — everything after this is keyword-only (PEP 3102). Forces
        # callers to write `HostingerClient(timeout=...)` instead of
        # accidentally positional, which scales better as we add params.
        timeout: float = 20.0,
    ) -> None:
        s = get_settings()
        self._token = token or s.hostinger_api_token
        # `or` short-circuits to the explicit arg when truthy.
        self._base = (base_url or s.hostinger_api_base).rstrip("/")
        # Strip trailing slash so we can always concatenate with a
        # leading-slash path below.
        if not self._token:
            raise RuntimeError("HOSTINGER_API_TOKEN is not configured")
            # Fail-fast at construction — better than a 401 mid-deploy.
        self._timeout = timeout

    # ---------- internals ----------

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            # Bearer token auth — Hostinger's documented scheme.
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        # The single network primitive — all CRUD methods funnel through
        # this. Centralizing means timeout, auth, and error handling are
        # consistent.
        url = f"{self._base}{path}"
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            # `async with` ensures the client (and its connection pool) is
            # cleaned up on exit, including on exception.
            resp = await client.request(
                method, url, headers=self._headers(), json=json, params=params
            )
        if resp.status_code == 204 or not resp.content:
            payload: Any = None
            # 204 No Content — by spec there's no body, treat as None.
        else:
            try:
                payload = resp.json()
            except ValueError:
                payload = resp.text
                # Some Hostinger error responses are plain text — fall back
                # to a string so we still surface something useful.
        if resp.status_code >= 300:
            raise HostingerError(resp.status_code, payload)
            # All non-2xx → custom typed exception with status + body.
        return payload

    @staticmethod
    # `@staticmethod`: pure function, no self needed. Could live at module
    # level, but bundling it on the class keeps the helper colocated with
    # the only caller that cares.
    def _records_from(payload: Any) -> list[dict[str, Any]]:
        """Normalize list responses; Hostinger wraps under `data` in some cases."""
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for key in ("data", "records", "items"):
                # Try each common wrapper key — Hostinger's API isn't
                # perfectly consistent across endpoints.
                v = payload.get(key)
                if isinstance(v, list):
                    return v
        return []
        # Fallback: unknown shape → empty list, callers can branch on it.

    # ---------- DNS ----------

    async def list_dns_records(self, domain: str) -> list[dict[str, Any]]:
        """List all DNS records for a domain."""
        payload = await self._request(
            "GET", self.DNS_RECORDS_PATH.format(domain=domain)
        )
        # `.format(domain=...)` substitutes the `{domain}` placeholder.
        return self._records_from(payload)

    async def create_dns_record(
        self,
        domain: str,
        *,
        type: str,
        # `type` shadows the builtin — fine as a parameter name since the
        # builtin isn't used inside. Kept because that's the API field name.
        name: str,
        content: str,
        ttl: int = 3600,
    ) -> dict[str, Any]:
        """Create a new DNS record."""
        body = {"type": type, "name": name, "content": content, "ttl": ttl}
        return await self._request(
            "POST", self.DNS_RECORDS_PATH.format(domain=domain), json=body
        )

    async def update_dns_record(
        self, domain: str, record_id: str | int, **fields: Any
    ) -> dict[str, Any]:
        # `**fields: Any` — variable kwargs. Caller specifies whichever
        # fields to update; we forward them as the body.
        """Update an existing DNS record by id."""
        return await self._request(
            "PUT",
            self.DNS_RECORD_PATH.format(domain=domain, record_id=record_id),
            json=fields,
        )

    async def delete_dns_record(self, domain: str, record_id: str | int) -> None:
        """Delete a DNS record by id."""
        await self._request(
            "DELETE", self.DNS_RECORD_PATH.format(domain=domain, record_id=record_id)
        )

    # ---------- VPS ----------

    async def list_vps(self) -> list[dict[str, Any]]:
        """List all VPS virtual machines on the account."""
        payload = await self._request("GET", self.VPS_LIST_PATH)
        return self._records_from(payload)

    async def get_vps(self, vps_id: int | str) -> dict[str, Any]:
        """Fetch one VPS by id."""
        return await self._request("GET", self.VPS_GET_PATH.format(vps_id=vps_id))

    # ---------- convenience ----------

    async def ensure_a_record(
        self, domain: str, host: str, ip: str, *, ttl: int = 3600
    ) -> dict[str, Any]:
        """Upsert an A record for `host.domain` -> `ip`. Returns the record."""
        # High-level helper combining list + create/update — idempotent so
        # callers can run it on every deploy without worrying about state.
        records = await self.list_dns_records(domain)
        existing = None
        for r in records:
            r_type = (r.get("type") or "").upper()
            # `.upper()` for case-insensitive type comparison.
            r_name = r.get("name") or ""
            if r_type != "A":
                continue
                # Skip non-A records — only A records can satisfy this upsert.
            # Hostinger names may be either the bare host ("mail") or FQDN
            # ("mail.callsphere.site") or "@" for apex. Normalize both sides.
            if r_name in (host, f"{host}.{domain}", f"{host}.{domain}."):
                existing = r
                break
        if existing is None:
            return await self.create_dns_record(
                domain, type="A", name=host, content=ip, ttl=ttl
            )
        rid = existing.get("id") or existing.get("record_id")
        # Hostinger varies the id field name across endpoints — try both.
        if rid is None:
            raise HostingerError(0, {"msg": "matched record has no id", "record": existing})
            # `status=0` indicates a local invariant violation, not an HTTP
            # error. Callers can branch on the zero code.
        return await self.update_dns_record(
            domain, rid, type="A", name=host, content=ip, ttl=ttl
        )
