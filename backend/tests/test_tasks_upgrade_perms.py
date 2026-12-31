"""Tasks upgrade — the three new sensitive task-comment / recurrence rights.

All three are OPT-IN: off for every existing and new role until the owner grants them, so the
default-private-note promise holds and lower roles see none of the new controls (hidden app-wide).
"""
from backend.models import Role
from backend.services import permissions as P

NEW_CODES = ("can_edit_task_recurrence", "can_delete_others_comments",
             "can_make_task_comment_customer_visible")


def test_new_task_codes_are_in_the_catalogue_tasks_group():
    tasks_group = {code for code, _label in P.CATALOG.get("Tasks", [])}
    for code in NEW_CODES:
        assert code in P.ALL_CODES, code
        assert code in tasks_group, f"{code} should live in the Tasks catalogue group"


def test_new_task_codes_are_opt_in():
    for code in NEW_CODES:
        assert code in P.OPT_IN, f"{code} must be OPT_IN so it is off until granted"


def test_opt_in_codes_are_off_for_a_fresh_full_access_role():
    # Full access turns on every code except the OPT_IN ones — so even an admin-ish role
    # does not get the customer-visible toggle / others'-comment delete / recurrence by default.
    r = Role(name="full", permissions=P.new_role_permissions("Full access"), perms_explicit=True)
    for code in NEW_CODES:
        assert P.role_allows(r, code) is False, f"{code} should start OFF"


def test_opt_in_codes_are_off_for_a_legacy_role_too():
    legacy = Role(name="old", permissions={"can_assign_staff": True}, perms_explicit=False)
    for code in NEW_CODES:
        assert P.role_allows(legacy, code) is False


def test_granting_turns_a_code_on():
    perms = P.new_role_permissions("Full access")
    perms["can_edit_task_recurrence"] = True
    r = Role(name="full", permissions=perms, perms_explicit=True)
    assert P.role_allows(r, "can_edit_task_recurrence") is True
    assert P.role_allows(r, "can_delete_others_comments") is False
