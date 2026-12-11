"""PR F migration sf01a keeps every shop's effective access: a shop suspended before PR F is still
suspended (now in admin_status) and gets its billing value back from the admin log; every other
shop is untouched. (Upgrade / downgrade / upgrade itself runs on Postgres 16 in CI's migration job.)"""
import importlib.util
import pathlib

import sqlalchemy as sa

_PATH = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / \
    "sf01a_billing_admin_split_kiosk_links_oauth.py"


def _mig():
    spec = importlib.util.spec_from_file_location("sf01a", _PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_billing_after_split():
    m = _mig()
    assert m.billing_after_split({"sub_status": "active"}) == "active"
    assert m.billing_after_split({"sub_status": "past_due"}) == "past_due"
    assert m.billing_after_split({"sub_status": "churned"}) == "churned"
    assert m.billing_after_split({"sub_status": "suspended"}) == "trial"
    assert m.billing_after_split({}) == "trial"
    assert m.billing_after_split(None) == "trial"
    assert m.billing_after_split("garbage") == "trial"


def test_migration_keeps_every_shop_state():
    m = _mig()
    eng = sa.create_engine("sqlite://")
    md = sa.MetaData()
    orgs = sa.Table("organisations", md, sa.Column("id", sa.String, primary_key=True),
                    sa.Column("sub_status", sa.String), sa.Column("admin_status", sa.String, server_default="active"),
                    sa.Column("admin_status_reason", sa.String), sa.Column("admin_status_at", sa.DateTime))
    log = sa.Table("admin_action_log", md, sa.Column("id", sa.Integer, primary_key=True),
                   sa.Column("org_id", sa.String), sa.Column("action", sa.String), sa.Column("outcome", sa.String),
                   sa.Column("before", sa.JSON), sa.Column("reason", sa.String), sa.Column("at", sa.DateTime))
    md.create_all(eng)
    from datetime import datetime
    when = datetime(2026, 11, 1, 9, 0)
    with eng.begin() as c:
        for oid, st in [("paid", "active"), ("trial", "trial"), ("churn", "churned"), ("s_log", "suspended"),
                        ("s_nolog", "suspended"), ("s_refused", "suspended"), ("s_twice", "suspended")]:
            c.execute(orgs.insert().values(id=oid, sub_status=st))
        c.execute(log.insert().values(org_id="s_log", action="suspend", outcome="allowed",
                                      before={"sub_status": "past_due"}, reason="Pumping", at=when))
        c.execute(log.insert().values(org_id="s_refused", action="suspend", outcome="refused",
                                      before={"sub_status": "active"}, reason="No", at=when))
        c.execute(log.insert().values(org_id="s_twice", action="suspend", outcome="allowed",
                                      before={"sub_status": "active"}, reason="First", at=when))
        c.execute(log.insert().values(org_id="s_twice", action="suspend", outcome="allowed",
                                      before={"sub_status": "churned"}, reason="Second", at=when))
        assert m.move_suspended(c) == 4
        rows = {r.id: r for r in c.execute(sa.select(orgs)).all()}
    assert {k: (rows[k].sub_status, rows[k].admin_status) for k in ("paid", "trial", "churn")} == {
        "paid": ("active", "active"), "trial": ("trial", "active"), "churn": ("churned", "active")}
    assert (rows["s_log"].sub_status, rows["s_log"].admin_status, rows["s_log"].admin_status_reason) == \
        ("past_due", "suspended", "Pumping")
    assert rows["s_log"].admin_status_at == when
    assert (rows["s_nolog"].sub_status, rows["s_nolog"].admin_status) == ("trial", "suspended")
    assert rows["s_nolog"].admin_status_reason == "Suspended before PR F" and rows["s_nolog"].admin_status_at
    assert (rows["s_refused"].sub_status, rows["s_refused"].admin_status) == ("trial", "suspended")
    assert (rows["s_twice"].sub_status, rows["s_twice"].admin_status_reason) == ("churned", "Second")
    # every shop that was off is still off; every shop that was live is still live
    assert all(r.admin_status == ("suspended" if k.startswith("s_") else "active") for k, r in rows.items())
