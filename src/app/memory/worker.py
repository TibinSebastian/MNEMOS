"""Maintenance CLI for the MNEMOS memory store.

Usage:
  python -m app.memory.worker --tenant personal --namespace default stats
  python -m app.memory.worker [scope] reindex [--force] [--limit N]
  python -m app.memory.worker [scope] decay [--half-life-days D] [--floor F]
  python -m app.memory.worker [scope] expire [--ttl-days D]
  python -m app.memory.worker [scope] purge [--older-than-days D]
  python -m app.memory.worker [scope] consolidate [--threshold T] [--limit N]
"""
from __future__ import annotations

import argparse
import json

from app.memory import lifecycle, store


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="mnemos-memory")
    parser.add_argument("--tenant", default="personal")
    parser.add_argument("--namespace", default="default")
    sub = parser.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("reindex")
    r.add_argument("--force", action="store_true")
    r.add_argument("--limit", type=int, default=None)

    d = sub.add_parser("decay")
    d.add_argument("--half-life-days", type=float, default=30.0)
    d.add_argument("--floor", type=float, default=0.05)
    d.add_argument("--delete-below", type=float, default=None)

    e = sub.add_parser("expire")
    e.add_argument("--ttl-days", type=float, default=180.0)

    pu = sub.add_parser("purge")
    pu.add_argument("--older-than-days", type=float, default=0.0)

    co = sub.add_parser("consolidate")
    co.add_argument("--threshold", type=float, default=0.93)
    co.add_argument("--limit", type=int, default=200)

    sub.add_parser("stats")

    args = parser.parse_args(argv)
    t, ns = args.tenant, args.namespace

    if args.cmd == "reindex":
        out = store.reindex(tenant=t, namespace=ns, force=args.force, limit=args.limit)
    elif args.cmd == "decay":
        out = lifecycle.apply_decay(
            tenant=t, namespace=ns, half_life_days=args.half_life_days, floor=args.floor,
            delete_below=args.delete_below,
        )
    elif args.cmd == "expire":
        out = lifecycle.expire(tenant=t, namespace=ns, ttl_days=args.ttl_days)
    elif args.cmd == "purge":
        out = lifecycle.purge_deleted(tenant=t, namespace=ns, older_than_days=args.older_than_days)
    elif args.cmd == "consolidate":
        out = lifecycle.consolidate(tenant=t, namespace=ns, threshold=args.threshold, limit=args.limit)
    else:  # stats
        out = store.counts(tenant=t, namespace=ns)

    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
