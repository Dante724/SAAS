"""F10 (W1-10, probe H1): anyone who could *view* finance could add, edit or delete currencies, and
one wrong rate reprices every foreign quote. Changing currencies and rates now needs the new right
"Manage currencies and rates" (can_manage_currencies). It follows "Create, edit and delete
accounts" (can_manage_accounts), so every role that manages accounts today keeps it; reading the
list and the rate history still needs only can_view_finance.

The data migration p1c01 writes the code onto every role from can_manage_accounts; its downgrade
strips it from every role, so a role saved after a downgrade isn't refused for an unknown code."""
import importlib.util
import json
import pathlib
import sqlite3
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url

from backend.services import permissions as P
from backend.tests import db_isolation
from backend.tests import secfix_c_helpers as C
from backend.tests.test_dbi_migrations import _SUITE_URL, ON_PG, _at, _insert, _ok, _pg, _pg_insert, _two_shops

CODE = "can_manage_currencies"
REV, PREV = "p1c01", "p1b01"


def _role(perms, explicit=True):
    return SimpleNamespace(permissions=perms, perms_explicit=explicit, max_discount_pct=None)


def _mig():
    p = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / "p1c01_manage_currencies_right.py"
    spec = importlib.util.spec_from_file_location("p1c01", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _shop_with_currency(client):
    H, org, loc = await C.shop(client)
    base = (await client.get("/api/finance/currencies", headers=H)).json()["base"]["code"]
    sec = "EUR" if base != "EUR" else "GBP"
    r = await client.post("/api/finance/currencies", headers=H, json={"code": sec, "rate": 1.1})
    assert r.status_code == 201, r.text
    return H, org, loc, sec, r.json()["id"]


# ── the right itself ────────────────────────────────────────────────────────────────────────────

def test_the_right_is_in_the_editor_and_follows_manage_accounts():
    labels = {c: label for group, codes in P.CATALOG.items() for c, label in codes if group == "Finance"}
    assert labels[CODE] == "Manage currencies and rates"
    assert P.FOLLOWS[CODE] == ("can_manage_accounts",)
    assert P._NOT_FOR_STAFF[CODE] is False
    # a role with no stored value yet does what it does with accounts
    assert P.role_allows(_role({"can_manage_accounts": True}), CODE)
    assert not P.role_allows(_role({"can_manage_accounts": False, "can_view_finance": True}), CODE)
    assert P.role_allows(_role({}, explicit=False), CODE)               # legacy deny-wins
    assert not P.role_allows(_role({"can_manage_accounts": False}, explicit=False), CODE)


def test_new_roles_get_it_from_manage_accounts():
    assert P.new_role_permissions("Full access")[CODE] is True
    assert P.new_role_permissions("Manager")[CODE] is True
    assert P.new_role_permissions("Specialist")[CODE] is False
    assert P.new_role_permissions("Partner")[CODE] is False
    assert P.new_role_permissions(None, {"can_manage_accounts": True})[CODE] is True
    assert P.new_role_permissions(None, {"can_view_finance": True})[CODE] is False


@pytest.mark.asyncio
async def test_view_finance_only_role_cannot_add_edit_delete_currency(client, db):
    H, org, loc, sec, cid = await _shop_with_currency(client)
    rid = await C.role(db, org, "Viewer", can_view_finance=True)
    V, _ = await C.staff(client, H, rid, location_id=loc)
    other = "JPY" if sec != "JPY" else "CHF"
    assert (await client.post("/api/finance/currencies", headers=V, json={"code": other, "rate": 0.01})).status_code == 403
    assert (await client.patch(f"/api/finance/currencies/{cid}", headers=V, json={"rate": 9.9})).status_code == 403
    assert (await client.delete(f"/api/finance/currencies/{cid}", headers=V)).status_code == 403
    assert (await client.get("/api/finance/currencies/lookup-rate", headers=V,
                             params={"code": other})).status_code == 403
    # reading stays open to finance viewers
    r = await client.get("/api/finance/currencies", headers=V)
    assert r.status_code == 200 and [i["rate"] for i in r.json()["items"]] == [1.1]
    assert (await client.get(f"/api/finance/currencies/{cid}/history", headers=V)).status_code == 200


@pytest.mark.asyncio
async def test_manage_accounts_role_keeps_currency_rights(client, db):
    """A role made before the right existed (no stored value) that manages accounts keeps it."""
    H, org, loc, sec, cid = await _shop_with_currency(client)
    rid = await C.role(db, org, "Books", can_view_finance=True, can_manage_accounts=True)
    B, _ = await C.staff(client, H, rid, location_id=loc)
    assert (await client.patch(f"/api/finance/currencies/{cid}", headers=B, json={"rate": 1.2})).status_code == 200
    # switched off explicitly in the editor: refused, even with accounts
    rid2 = await C.role(db, org, "Books2", can_view_finance=True, can_manage_accounts=True, **{CODE: False})
    B2, _ = await C.staff(client, H, rid2, location_id=loc)
    assert (await client.patch(f"/api/finance/currencies/{cid}", headers=B2, json={"rate": 1.3})).status_code == 403


@pytest.mark.asyncio
async def test_the_owner_still_manages_currencies(client):
    H, _, _, _, cid = await _shop_with_currency(client)
    assert (await client.patch(f"/api/finance/currencies/{cid}", headers=H, json={"rate": 1.25})).status_code == 200
    assert (await client.get("/api/auth/me", headers=H)).json()["permissions"][CODE] is True


# ── the migration ───────────────────────────────────────────────────────────────────────────────

EXPLICIT_ON = {"can_view_finance": True, "can_manage_accounts": True}
EXPLICIT_OFF = {"can_view_finance": True, "can_manage_accounts": False}
LEGACY_DENY = {"can_manage_accounts": False}
LEGACY_OPEN = {"can_view_finance": False}
ADMIN = {"all": "write"}


def test_frozen_copy_agrees_with_permissions():
    mig = _mig()
    assert mig.FOLLOWS_ON == P.FOLLOWS[CODE] and mig.CODE == CODE
    for case in (EXPLICIT_ON, EXPLICIT_OFF, LEGACY_DENY, LEGACY_OPEN, ADMIN, {}):
        for explicit in (True, False):
            new, _ = mig.grant(dict(case), explicit)
            # the stored value (or its absence) reads exactly as the runtime rule did before
            assert P.role_allows(_role(new, explicit), CODE) == P.role_allows(_role(dict(case), explicit), CODE), \
                (case, explicit)


def _seed(con):
    _two_shops(con)
    for rid, perms, explicit in (("r-on", EXPLICIT_ON, 1), ("r-off", EXPLICIT_OFF, 1),
                                 ("r-leg-deny", LEGACY_DENY, 0), ("r-leg", LEGACY_OPEN, 0), ("r-adm", ADMIN, 0)):
        _insert(con, "roles", {"id": rid, "org_id": "orgA", "name": rid, "perms_explicit": explicit,
                               "permissions": json.dumps(perms)})


def _perms(con):
    return {r[0]: json.loads(r[1]) for r in con.execute("SELECT id, permissions FROM roles")}


def test_p1c01_sqlite_up_down_up(tmp_path):
    path, url = _at(tmp_path, PREV, REV)
    con = sqlite3.connect(path)
    _seed(con)
    con.commit()
    con.close()

    _ok(url, "upgrade", REV)
    con = sqlite3.connect(path)
    perms = _perms(con)
    assert perms["r-on"][CODE] is True and perms["r-off"][CODE] is False
    assert perms["r-leg-deny"][CODE] is False
    assert CODE not in perms["r-leg"]                     # legacy deny-wins: follows at run time
    assert perms["r-adm"] == ADMIN
    # someone switches it on in the editor after the upgrade
    con.execute("UPDATE roles SET permissions = ? WHERE id = 'r-leg'", (json.dumps({**LEGACY_OPEN, CODE: True}),))
    con.commit()
    con.close()

    _ok(url, "downgrade", PREV)
    con = sqlite3.connect(path)
    perms = _perms(con)
    assert all(CODE not in p for p in perms.values()), perms
    assert perms == {"r-on": EXPLICIT_ON, "r-off": EXPLICIT_OFF, "r-leg-deny": LEGACY_DENY,
                     "r-leg": LEGACY_OPEN, "r-adm": ADMIN}
    con.close()

    _ok(url, "upgrade", "head")
    con = sqlite3.connect(path)
    assert _perms(con)["r-on"][CODE] is True
    con.close()


@pytest.mark.skipif(not ON_PG, reason="Postgres run of the p1c01 migration: backend-postgres job")
def test_pg_p1c01_up_down_up():
    suite = make_url(_SUITE_URL)
    url = suite.set(database=f"{suite.database}_p1c{uuid.uuid4().hex[:6]}").render_as_string(hide_password=False)
    db_isolation.run(db_isolation.create_postgres(url, suite.database))
    try:
        _ok(url, "upgrade", PREV)
        _pg(url, _pg_insert(url, "organisations", {"id": "orgA", "name": "A", "account_id": "acct-A"}))
        _pg(url, _pg_insert(url, "roles", {"id": "r-on", "org_id": "orgA", "name": "On", "perms_explicit": True,
                                           "permissions": json.dumps(EXPLICIT_ON)}),
            _pg_insert(url, "roles", {"id": "r-adm", "org_id": "orgA", "name": "admin", "perms_explicit": False,
                                      "permissions": json.dumps(ADMIN)}))

        def perms(rid):
            p = _pg(url, f"SELECT permissions FROM roles WHERE id = '{rid}'")[0][0]
            return p if isinstance(p, dict) else json.loads(p)

        _ok(url, "upgrade", REV)
        assert perms("r-on")[CODE] is True and perms("r-adm") == ADMIN
        _ok(url, "downgrade", PREV)
        assert perms("r-on") == EXPLICIT_ON
        _ok(url, "upgrade", "head")
        assert perms("r-on")[CODE] is True
    finally:
        db_isolation.run(db_isolation.drop_postgres(url, suite.database))
