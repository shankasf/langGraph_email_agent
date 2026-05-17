"""CLI for deployment-time Hostinger DNS + VPS operations.

Run from the backend directory:

    python -m scripts.hostinger_cli vps-list
    python -m scripts.hostinger_cli dns-list --domain callsphere.site
    python -m scripts.hostinger_cli dns-ensure-a --domain callsphere.site \\
        --host mail --ip 1.2.3.4
    python -m scripts.hostinger_cli dns-delete --domain callsphere.site \\
        --record-id 12345
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from app.deploy.hostinger import HostingerClient, HostingerError


def _print(obj: Any) -> None:
    """Pretty-print a JSON-serializable object to stdout."""
    print(json.dumps(obj, indent=2, sort_keys=True, default=str))


async def _cmd_vps_list(_args: argparse.Namespace) -> int:
    client = HostingerClient()
    _print(await client.list_vps())
    return 0


async def _cmd_dns_list(args: argparse.Namespace) -> int:
    client = HostingerClient()
    _print(await client.list_dns_records(args.domain))
    return 0


async def _cmd_dns_ensure_a(args: argparse.Namespace) -> int:
    client = HostingerClient()
    record = await client.ensure_a_record(args.domain, args.host, args.ip, ttl=args.ttl)
    _print(record)
    return 0


async def _cmd_dns_delete(args: argparse.Namespace) -> int:
    client = HostingerClient()
    await client.delete_dns_record(args.domain, args.record_id)
    _print({"deleted": args.record_id, "domain": args.domain})
    return 0


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hostinger_cli", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("vps-list", help="List VPS virtual machines").set_defaults(
        func=_cmd_vps_list
    )

    dns_list = sub.add_parser("dns-list", help="List DNS records for a domain")
    dns_list.add_argument("--domain", required=True)
    dns_list.set_defaults(func=_cmd_dns_list)

    dns_ensure = sub.add_parser(
        "dns-ensure-a", help="Create or update an A record for host.domain"
    )
    dns_ensure.add_argument("--domain", required=True)
    dns_ensure.add_argument("--host", required=True, help="Subdomain label, e.g. 'mail'")
    dns_ensure.add_argument("--ip", required=True)
    dns_ensure.add_argument("--ttl", type=int, default=3600)
    dns_ensure.set_defaults(func=_cmd_dns_ensure_a)

    dns_delete = sub.add_parser("dns-delete", help="Delete a DNS record by id")
    dns_delete.add_argument("--domain", required=True)
    dns_delete.add_argument("--record-id", required=True)
    dns_delete.set_defaults(func=_cmd_dns_delete)

    return p


def main(argv: list[str] | None = None) -> int:
    """Entry point for python -m scripts.hostinger_cli."""
    args = _build_parser().parse_args(argv)
    try:
        return asyncio.run(args.func(args))
    except HostingerError as e:
        print(f"Hostinger API error {e.status}: {e.payload}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
