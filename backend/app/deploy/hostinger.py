"""Async client for the Hostinger developer API (DNS + VPS)."""
from __future__ import annotations

from typing import Any

import httpx

from ..config import get_settings


class HostingerError(RuntimeError):
    """Raised on non-2xx responses from the Hostinger API."""

    def __init__(self, status: int, payload: Any) -> None:
        super().__init__(f"Hostinger API {status}: {payload!r}")
        self.status = status
        self.payload = payload


class HostingerClient:
    """Thin async wrapper around Hostinger's DNS + VPS endpoints."""

    # Paths verified against https://developers.hostinger.com/ (Postman
    # collection 36145449-4a733c4f-...). The base URL already ends in `/api`,
    # so paths here are relative to that.
    DNS_RECORDS_PATH = "/domains/v1/portfolio/{domain}/dns/records"
    DNS_RECORD_PATH = "/domains/v1/portfolio/{domain}/dns/records/{record_id}"
    VPS_LIST_PATH = "/vps/v1/virtual-machines"
    VPS_GET_PATH = "/vps/v1/virtual-machines/{vps_id}"

    def __init__(
        self,
        token: str | None = None,
        base_url: str | None = None,
        *,
        timeout: float = 20.0,
    ) -> None:
        s = get_settings()
        self._token = token or s.hostinger_api_token
        self._base = (base_url or s.hostinger_api_base).rstrip("/")
        if not self._token:
            raise RuntimeError("HOSTINGER_API_TOKEN is not configured")
        self._timeout = timeout

    # ---------- internals ----------

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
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
        url = f"{self._base}{path}"
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.request(
                method, url, headers=self._headers(), json=json, params=params
            )
        if resp.status_code == 204 or not resp.content:
            payload: Any = None
        else:
            try:
                payload = resp.json()
            except ValueError:
                payload = resp.text
        if resp.status_code >= 300:
            raise HostingerError(resp.status_code, payload)
        return payload

    @staticmethod
    def _records_from(payload: Any) -> list[dict[str, Any]]:
        """Normalize list responses; Hostinger wraps under `data` in some cases."""
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for key in ("data", "records", "items"):
                v = payload.get(key)
                if isinstance(v, list):
                    return v
        return []

    # ---------- DNS ----------

    async def list_dns_records(self, domain: str) -> list[dict[str, Any]]:
        """List all DNS records for a domain."""
        payload = await self._request(
            "GET", self.DNS_RECORDS_PATH.format(domain=domain)
        )
        return self._records_from(payload)

    async def create_dns_record(
        self,
        domain: str,
        *,
        type: str,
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
        records = await self.list_dns_records(domain)
        existing = None
        for r in records:
            r_type = (r.get("type") or "").upper()
            r_name = r.get("name") or ""
            if r_type != "A":
                continue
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
        if rid is None:
            raise HostingerError(0, {"msg": "matched record has no id", "record": existing})
        return await self.update_dns_record(
            domain, rid, type="A", name=host, content=ip, ttl=ttl
        )
