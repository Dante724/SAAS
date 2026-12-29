"""H-37's migration (poapp01): the "Approve purchase orders" right (can_approve_purchase_orders)
is written on every role from "Manage company settings" (services/permissions.LATER_FOLLOWS), so
nobody who could approve over-limit POs today loses that, and the downgrade strips it.
"""
import importlib.util
import itertools

from backend.services import permissions as P
from backend.tests.test_sec_e_migration import VERSIONS

CODE = "can_approve_purchase_orders"


def _module():
    spec = importlib.util.spec_from_file_location(
        "_mig_poapp01", VERSIONS / "poapp01_po_approval_right.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_catalogue_and_follows():
    assert CODE in P.ALL_CODES
    assert P.LATER_FOLLOWS[CODE] == ("can_manage_settings",)


def test_migration_copy_matches_the_service():
    mig = _module()
    assert mig.FOLLOWS == {CODE: P.LATER_FOLLOWS[CODE]} and mig.OPT_IN == P.OPT_IN
    samples = [{}, {"all": "write"}, {"can_manage_settings": True}, {"can_manage_settings": False},
               {CODE: False, "can_manage_settings": True},
               {c: True for c in P.ALL_CODES - {CODE}},
               {c: False for c in P.ALL_CODES - {CODE}}]
    for perms, explicit in itertools.product(samples, (True, False)):
        assert mig.grant(perms, explicit) == P.grant_later_codes(perms, explicit, [CODE])
