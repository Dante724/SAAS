"""Which API keys would lose rights when keys start acting as their creator (security fix wave PR B).

READ-ONLY: it changes nothing. Run it on a copy of production BEFORE PR B is merged, and put the
counts in the PR (owner call B1: the 14-day warn-only window, KEY_ROLE_CAP_ENFORCE_AFTER, is only
switched on if this finds affected keys). It works on a database with or without PR B's migration
(it reads only columns that exist before it).

For every active, unexpired key, per shop:
  a  made by the shop owner                                   unchanged (the owner has every right)
  b  made by someone whose role allows everything the key reaches   unchanged
  c  the creator's role denies something the key's scopes reach     AFFECTED: those calls get 403
  d  the creator is outside their access dates                      AFFECTED: the key stops (401)
  e  already refused today (creator off, no settings right, limited role, missing)   unchanged
  f  (extra flag on a/b/c) broad write made by a non-owner: keeps working, but only the owner can
     rotate it as is (the creator can rotate it to narrower access)
  t  (extra flag) the creator's role has its own status transfer rules: v2 status changes now
     follow them (before, a key had none of its own)

Usage (repo root, venv active, DATABASE_URL pointing at the copy):
    python -m backend.scripts.apikey_role_report            # a summary plus every affected key
    python -m backend.scripts.apikey_role_report --json     # the same as JSON
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime
from types import SimpleNamespace


def _role_ns(row) -> SimpleNamespace:
    perms = row.permissions
    if isinstance(perms, str):
        try:
            perms = json.loads(perms)
        except ValueError:
            perms = {}
    return SimpleNamespace(id=row.id, permissions=perms or {}, perms_explicit=bool(row.perms_explicit),
                           location_scope=row.location_scope, order_scope=row.order_scope,
                           contact_scope=row.contact_scope, warehouse_scope=row.warehouse_scope,
                           account_ids=row.account_ids, hidden_status_keys=row.hidden_status_keys)


def classify(key, creator, role, owner_id, today: date, has_rules: bool = False) -> dict:
    """One key's class and what its creator's role would deny. Pure (unit-tested)."""
    from backend.services.apikeys import ROUTE_PERMS, ApiPrincipal, _block_reason, parse_scopes
    from backend.services.permissions import role_allows
    scopes = parse_scopes(key.scopes)
    out = {"key_id": key.id, "name": key.name, "prefix": key.prefix, "scopes": sorted(scopes),
           "creator": getattr(creator, "name", None), "denied": [], "flags": []}
    if creator is None or not creator.active or getattr(creator, "must_reset_password", False):
        out["cls"] = "e"
        return out
    if creator.id == owner_id:
        out["cls"] = "a"
    elif _block_reason(role):
        out["cls"] = "e"
        return out
    else:
        p = ApiPrincipal(org_id="", key_id=key.id, scopes=scopes)
        denied = sorted({f"{res}:{action} ({perm})" for (res, action), perm in ROUTE_PERMS.items()
                         if res and perm and p.allows(action, res) and not role_allows(role, perm)})
        if "costs:read" in scopes:
            from backend.services.redact import COST_PERM
            if not role_allows(role, COST_PERM):
                denied.append(f"costs:read ({COST_PERM}, already capped today)")
        out["denied"] = denied
        out["cls"] = "c" if any("already capped" not in d for d in denied) else "b"
        if ("write" in scopes or "*" in scopes):
            out["flags"].append("f")
        if has_rules:
            out["flags"].append("t")
    if (creator.access_start and creator.access_start > today) or (creator.access_end and creator.access_end < today):
        out["cls"] = "d"
    return out


async def build(db, today: date | None = None) -> dict:
    """The report, from an open session (read-only queries only)."""
    from sqlalchemy import and_, or_, select

    from backend.models import ApiKey, Employee, Organisation, Role, StatusTransition
    today = today or datetime.utcnow().date()
    now = datetime.utcnow()
    opts = {"skip_tenant_filter": True}
    keys = (await db.execute(select(ApiKey.id, ApiKey.org_id, ApiKey.name, ApiKey.prefix, ApiKey.scopes,
                                    ApiKey.created_by_id).where(
        ApiKey.active == True, or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now))  # noqa: E712
        .execution_options(**opts))).all()
    org_ids = {k.org_id for k in keys}
    emp_ids = {k.created_by_id for k in keys if k.created_by_id}
    orgs = {o.id: o for o in (await db.execute(select(Organisation.id, Organisation.name, Organisation.owner_id)
                                               .where(Organisation.id.in_(org_ids)).execution_options(**opts))).all()} \
        if org_ids else {}
    emps = {e.id: e for e in (await db.execute(select(
        Employee.id, Employee.org_id, Employee.name, Employee.active, Employee.role_id, Employee.access_start,
        Employee.access_end, Employee.must_reset_password).where(Employee.id.in_(emp_ids))
        .execution_options(**opts))).all()} if emp_ids else {}
    role_ids = {e.role_id for e in emps.values() if e.role_id}
    roles = {r.id: _role_ns(r) for r in (await db.execute(select(
        Role.id, Role.permissions, Role.perms_explicit, Role.location_scope, Role.order_scope, Role.contact_scope,
        Role.warehouse_scope, Role.account_ids, Role.hidden_status_keys).where(Role.id.in_(role_ids))
        .execution_options(**opts))).all()} if role_ids else {}
    with_rules = set((await db.execute(select(StatusTransition.role_id).where(and_(
        StatusTransition.role_id.in_(role_ids))).distinct().execution_options(**opts))).scalars()) if role_ids else set()
    shops: dict = {}
    for k in keys:
        creator = emps.get(k.created_by_id)
        if creator is not None and creator.org_id != k.org_id:
            creator = None
        org = orgs.get(k.org_id)
        row = classify(k, creator, roles.get(creator.role_id) if creator else None,
                       org.owner_id if org else None, today, bool(creator and creator.role_id in with_rules))
        shop = shops.setdefault(k.org_id, {"shop": org.name if org else k.org_id, "keys": 0,
                                           "by_class": {c: 0 for c in "abcde"}, "flags": {"f": 0, "t": 0},
                                           "affected": []})
        shop["keys"] += 1
        shop["by_class"][row["cls"]] += 1
        for f in row["flags"]:
            shop["flags"][f] += 1
        if row["cls"] in ("c", "d"):
            shop["affected"].append(row)
    total = {c: sum(s["by_class"][c] for s in shops.values()) for c in "abcde"}
    return {"generated_at": now.isoformat() + "Z", "today": today.isoformat(), "keys": len(keys),
            "by_class": total, "affected_keys": total["c"] + total["d"],
            "flags": {f: sum(s["flags"][f] for s in shops.values()) for f in ("f", "t")},
            "shops": sorted(shops.values(), key=lambda s: -len(s["affected"]))}


def render(rep: dict) -> str:
    c = rep["by_class"]
    lines = [f"API key role report ({rep['generated_at']}): {rep['keys']} active keys in {len(rep['shops'])} shops",
             f"  a owner-made {c['a']} | b role allows all {c['b']} | c role denies some {c['c']} | "
             f"d outside dates {c['d']} | e already refused {c['e']}",
             f"  AFFECTED (c + d): {rep['affected_keys']}  -> "
             + ("enforce on merge (no warn-only window needed)" if rep["affected_keys"] == 0
                else "set KEY_ROLE_CAP_ENFORCE_AFTER to merge date + 14 days and email these shops' owners"),
             f"  f broad write made by a non-owner: {rep['flags']['f']} | t creator role has its own status rules: "
             f"{rep['flags']['t']}"]
    for s in rep["shops"]:
        for a in s["affected"]:
            lines.append(f"  - {s['shop']}: {a['name']} ({a['prefix']}…) by {a['creator']}: class {a['cls']}"
                         + (f", would lose {', '.join(a['denied'])}" if a["denied"] else ""))
    return "\n".join(lines)


async def run(args) -> dict:
    from backend.db.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        rep = await build(db)
        await db.rollback()           # read-only: nothing to keep
    print(json.dumps(rep, indent=2, default=str) if args.json else render(rep))
    return rep


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="apikey_role_report", description=__doc__.splitlines()[0])
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    asyncio.run(run(p.parse_args(sys.argv[1:] if argv is None else argv)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
