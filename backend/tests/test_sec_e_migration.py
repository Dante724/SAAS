"""PR E's migration (e1a1): files remember their job or customer (backfill), and the two read rights
are copied from today's access. SQLite, against a database built by the migrations."""
import importlib.util
import itertools
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from backend.services import permissions as P

REPO = Path(__file__).resolve().parents[2]
VERSIONS = REPO / "backend" / "migrations" / "versions"
ON_PG = (os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).startswith("postgresql")


def _module():
    spec = importlib.util.spec_from_file_location("_mig_e1a1", VERSIONS / "e1a1_scope_media_owner_and_view_rights.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_copy_matches_the_service():
    mig = _module()
    assert mig.VIEW_FOLLOWS == P.VIEW_FOLLOWS and mig.OPT_IN == P.OPT_IN
    samples = [{}, {"all": "write"}, {"can_reply_customer": True}, {"can_manage_chats": True},
               {"can_create_tickets": False}, {"can_reply_customer": False, "can_manage_chats": False},
               {"can_view_chats": False, "can_reply_customer": True},
               {c: True for c in P.ALL_CODES - set(P.VIEW_FOLLOWS)},
               {c: False for c in P.ALL_CODES - set(P.VIEW_FOLLOWS)}]
    for perms, explicit in itertools.product(samples, (True, False)):
        assert mig.grant(perms, explicit) == P.grant_view_codes(perms, explicit)


def test_grant_view_codes_rules():
    g = P.grant_view_codes
    # explicit roles: copied from what they could read
    assert g({"can_reply_customer": True}, True)[0] == {"can_reply_customer": True, "can_view_chats": True,
                                                        "can_view_leads": False}
    assert g({}, True)[0] == {"can_view_chats": False, "can_view_leads": False}      # the exploit role
    # legacy deny-wins roles: written only when everything followed is off
    assert g({}, False) == ({}, False)
    assert g({"can_create_tickets": False}, False)[0] == {"can_create_tickets": False, "can_view_leads": False}
    assert g({"can_reply_customer": False}, False) == ({"can_reply_customer": False}, False)   # manage_chats on
    assert g({"all": "write"}, False) == ({"all": "write"}, False)
    once, _ = g({"can_manage_chats": True}, True)
    assert g(once, True) == (once, False)


def _alembic(url, *args):
    env = dict(os.environ, ENVIRONMENT="test", SEED_DEMO="false", DATABASE_URL=url)
    env.pop("TEST_DATABASE_URL", None)
    r = subprocess.run([sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", *args],
                       cwd=REPO, env=env, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, f"alembic {args} failed:\n{r.stderr[-3000:]}"


def _insert(con, table, values):
    for _cid, name, typ, notnull, default, pk in con.execute(f"PRAGMA table_info('{table}')"):
        if notnull and default is None and not pk and name not in values:
            t = (typ or "").upper()
            values[name] = 0 if any(k in t for k in ("INT", "BOOL", "NUM", "FLOAT", "REAL")) else ""
    con.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                list(values.values()))


@pytest.mark.skipif(ON_PG, reason="SQLite file database; the PG upgrade/downgrade is checked by hand on PG16")
def test_backfill_and_role_rights(tmp_path):
    path = tmp_path / "e1a1.db"
    url = f"sqlite+aiosqlite:///{path}"
    _alembic(url, "upgrade", "al1a1")
    con = sqlite3.connect(path)
    _insert(con, "organisations", {"id": "orgA", "name": "Shop A", "account_id": "acct-A"})
    _insert(con, "organisations", {"id": "orgB", "name": "Shop B", "account_id": "acct-B"})
    _insert(con, "locations", {"id": "locA", "org_id": "orgA", "name": "Main"})
    _insert(con, "clients", {"id": "cA", "org_id": "orgA", "name": "Client"})
    for b, org in (("b-intake", "orgA"), ("b-mark", "orgA"), ("b-sig", "orgA"), ("b-feed", "orgA"),
                   ("b-check", "orgA"), ("b-rec", "orgA"), ("b-client", "orgA"), ("b-logo", "orgA"),
                   ("b-both", "orgA"), ("b-other-shop", "orgB")):
        _insert(con, "media_blobs", {"id": b, "org_id": org, "backend": "db", "size_bytes": 1})
    _insert(con, "orders", {"id": "oA", "org_id": "orgA", "client_id": "cA", "location_id": "locA",
                            "intake_photos": json.dumps(["b-intake", "b-other-shop", "b-both"]),
                            "intake_markups": json.dumps({"b-intake": "b-mark"}), "signature_blob_id": "b-sig"})
    _insert(con, "event_feed_items", {"id": "f1", "org_id": "orgA", "entity_type": "order", "entity_id": "oA",
                                      "item_type": "photo", "media_blob_id": "b-feed"})
    _insert(con, "event_feed_items", {"id": "f2", "org_id": "orgA", "entity_type": "client", "entity_id": "cA",
                                      "item_type": "photo", "media_blob_id": "b-client"})
    _insert(con, "event_feed_items", {"id": "f3", "org_id": "orgA", "entity_type": "client", "entity_id": "cA",
                                      "item_type": "photo", "media_blob_id": "b-both"})
    _insert(con, "order_checklist_items", {"id": "ci1", "org_id": "orgA", "order_id": "oA",
                                           "label": "x", "file_ids": json.dumps(["b-check"])})
    _insert(con, "recommendations", {"id": "r1", "org_id": "orgA", "order_id": "oA", "title": "t",
                                     "media_data": "media:b-rec"})
    _insert(con, "roles", {"id": "r-explicit", "org_id": "orgA", "name": "Desk", "perms_explicit": 1,
                           "permissions": json.dumps({"can_reply_customer": True, "can_create_tickets": True})})
    _insert(con, "roles", {"id": "r-off", "org_id": "orgA", "name": "Off", "perms_explicit": 1,
                           "permissions": json.dumps({})})
    _insert(con, "roles", {"id": "r-legacy", "org_id": "orgA", "name": "Legacy", "perms_explicit": 0,
                           "permissions": json.dumps({"can_create_tickets": False})})
    con.commit()
    con.close()

    _alembic(url, "upgrade", "e1a1")
    con = sqlite3.connect(path)
    owners = {b: (o, c) for b, o, c in con.execute("SELECT id, order_id, client_id FROM media_blobs")}
    for b in ("b-intake", "b-mark", "b-sig", "b-feed", "b-check", "b-rec", "b-both"):
        assert owners[b] == ("oA", None), b               # the job first: b-both is on the job and the client
    assert owners["b-client"] == (None, "cA")
    assert owners["b-logo"] == (None, None)                # nothing names it: shop-wide, as before
    assert owners["b-other-shop"] == (None, None)          # another shop's id on this job never binds
    perms = {r: json.loads(p) for r, p in con.execute("SELECT id, permissions FROM roles")}
    assert perms["r-explicit"]["can_view_chats"] is True and perms["r-explicit"]["can_view_leads"] is True
    assert perms["r-off"] == {"can_view_chats": False, "can_view_leads": False}
    assert perms["r-legacy"]["can_view_leads"] is False and "can_view_chats" not in perms["r-legacy"]
    con.close()

    _alembic(url, "downgrade", "-1")
    con = sqlite3.connect(path)
    assert "order_id" not in {c[1] for c in con.execute("PRAGMA table_info('media_blobs')")}
    assert json.loads(con.execute("SELECT permissions FROM roles WHERE id = 'r-off'").fetchone()[0]) == {}
    con.close()
    _alembic(url, "upgrade", "e1a1")
