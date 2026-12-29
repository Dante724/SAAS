"""RBAC v2 — the permission catalog (grounded in the Orderry roles research).

Role.permissions is a flat {perm_key: bool} dict. Roles are explicit allow-lists
(perms_explicit): a code is granted only when set to True, so new codes start off.
Legacy roles are snapshotted to an allow-list that grants exactly what they granted
before (see make_explicit), so existing roles don't change.
"""


# module -> [(code, label), ...]. Codes are stable; labels are for the UI.
CATALOG = {
    "General": [
        ("can_make_client_payments", "Make payments from the customer's balance"),
        ("can_view_purchase_price", "View the purchase price of products"),
        ("can_set_discount", "Give discounts (jobs, the till, coupons)"),
        ("can_set_discount_type", "Set the discount type"),
        ("can_set_cost_price", "Set the cost price in documents"),
        ("can_see_profit", "See estimated profit"),
        ("display_in_managers", "Display in the Managers list"),
        ("display_in_assignees", "Display in the Assignee list"),
        ("can_send_sms", "Send SMS"),
        ("can_make_calls", "Place phone calls (click-to-call)"),
        ("can_see_asset_cost", "See an asset cost"),
        ("can_config_exceptional_commissions", "Configure exceptional commissions"),
        ("can_view_own_compensation", "View their own compensation"),
    ],
    "Workflows": [
        ("can_create_tickets", "Create work orders"),
        ("can_edit_tickets", "Edit work orders"),                 # owner 24 Dec 2026 (EDIT_FOLLOWS)
        ("can_view_leads", "See inquiries"),                      # PR E (owner call E6)
        ("can_view_comeback_alerts", "See repeat-visit (comeback) alerts on work orders"),
        ("can_create_estimates", "Create estimates"),
        ("can_transfer_tickets", "Transfer work orders"),
        ("can_delete_tickets", "Delete work orders"),
        ("can_assign_staff", "Assign managers and technicians"),
        ("can_create_clients", "Create and edit contacts (incl. from outbound calls)"),
        ("can_view_client_info", "View the contact info"),
        ("can_view_asset_info", "View the asset info"),
        ("can_view_item_prices", "View prices of labors, services, products"),
        ("can_view_invoices_tab", "View the Invoices and payments tab"),
        ("can_edit_closed_ticket", "Edit closed work orders"),
        ("can_manage_shared_filters", "Create, edit and delete shared filters"),
        ("can_add_custom_service", "Add custom services outside Catalog"),
        ("can_add_custom_product", "Add custom products outside Catalog"),
        ("can_add_services", "Add services to a job"),
        ("can_add_products", "Add products and parts to a job"),
        ("can_approve_discount", "Approve discounts and price changes with their PIN"),
        ("can_add_without_stock", "Add products without deduction"),
        ("can_create_payment_links", "Create payment links"),
        ("can_change_kit_print", "Change how a kit prints on a job"),
        ("can_change_kit_price", "Change a fixed kit price on a job"),
        ("can_print_itemised_copy", "Print an itemised copy for the customer"),
        ("can_close_tickets", "Finish (close) jobs"),
        ("can_take_payments", "Take payments at the till and on jobs (cash, card, pay link)"),
        ("can_use_sense_suggestions", "See Tekly Sense suggestions on jobs"),
        ("can_approve_agent_sends", "Approve automatic customer messages (Tekly Sense)"),
    ],
    "Inventory": [
        ("can_manage_inventory", "Manage inventory (stock, POs, receiving)"),
        ("can_export_products", "Export products"),               # F15 (p1d01 stored it)
        ("can_create_purchase_orders", "Create purchase orders"),
        ("can_reserve_stock", "Reserve stock for a job"),
        ("can_override_reservation", "Use stock reserved for another job (admin override)"),
        ("can_receive_inventory_alerts", "Receive low-stock & job-unblocked alerts"),
    ],
    # Orderry parity (article 9145981): asset actions are their own group. Tekly only models asset
    # write-off as its own right today (owner call, Dec 2026 — alongside Orderry's Assets group);
    # other asset rights (view, convert) stay where they are until they're split out too.
    "Assets": [
        ("can_write_off_assets", "Write off assets"),
    ],
    # Orderry parity (article 9145981): stock write-offs are their own permission group, split out
    # of "Manage inventory" so a role can handle stock without being able to destroy it.
    "Write-offs": [
        ("can_view_write_offs", "View write-offs"),
        ("can_create_write_offs", "Create write-offs"),
        ("can_edit_write_offs", "Edit write-offs"),
        ("can_delete_write_offs", "Delete write-offs (restores the stock)"),
    ],
    "Catalog": [
        ("can_view_labors", "View labors, services, categories"),
        ("can_edit_labors", "Edit labors, services, categories"),
        ("can_delete_labors", "Delete labors, services, categories"),
        ("can_convert_product_to_asset", "Convert a serialized product into an asset"),
        ("can_convert_asset_to_product", "Convert an asset into a catalog product"),
        ("can_create_products", "Create new products"),
        ("can_edit_products", "Edit products"),
        ("can_delete_products", "Delete products"),
        ("can_merge_products", "Merge duplicate products"),   # P2-05 (rv03 stored it)
        ("can_track_serials", "Enable serial tracking for existing products"),
        ("can_manage_bundles", "Create/edit/delete bundles"),
    ],
    "Sales": [
        ("can_create_sales", "Create sales"),
        ("can_delete_sales", "Delete sales"),
        ("can_sell_services", "Sell services"),
        ("can_edit_sale_price", "Change prices at the till"),
        # PR C1: the "Yes" half of the three-way rights (LEVELS). Off = "Needs approval" at the till.
        ("can_edit_sale_price_no_approval", "Change prices without a manager's PIN"),
        ("can_discount_no_approval", "Give discounts without a manager's PIN (up to the max discount)"),
        ("can_export_sales", "Export the sales"),
        ("can_take_card_payments", "Take card payments on a card reader"),
    ],
    "Memberships": [
        ("can_sell_memberships", "Sell membership plans"),
        ("can_apply_membership_benefits", "Apply plan benefits on work orders"),
        ("can_change_memberships", "Pause, cancel, switch or move a membership"),
        ("can_manage_membership_plans", "Set up membership plans and settings"),
    ],
    "Invoices": [
        ("can_view_invoices", "View invoices"),
        ("can_create_invoices", "Create invoices"),
        ("can_edit_invoices", "Edit invoices"),
        ("can_delete_invoices", "Delete invoices"),
        ("can_edit_issued_invoices", "Edit issued invoices"),
        ("can_view_credit_notes", "View credit notes"),
        ("can_create_credit_notes", "Create and edit draft credit notes"),
        ("can_issue_credit_notes", "Issue and cancel credit notes"),
    ],
    "Finance": [
        ("can_create_incomes", "Record income"),
        ("can_transfer_money", "Transfer money"),
        ("can_create_expenses", "Record expenses"),
        ("can_retroactive_cash", "Create cash entries retroactively"),
        ("can_view_cashflow", "View the cash flow"),
        ("can_view_cashflow_any_period", "View the cash flow for any period"),
        ("can_view_cashbox", "View the cash drawer / cashboxes"),
        ("can_export_accountant", "Export the accountant pack (CSV)"),
        ("can_correct_transactions", "Correct account transactions"),
        ("can_delete_transactions", "Delete account transactions"),
        ("can_manage_accounts", "Create, edit and delete accounts"),
        ("can_manage_currencies", "Manage currencies and rates"),
        ("can_view_balance", "See balance"),
        ("can_create_returns", "Create returns"),
        ("can_delete_refunds", "Delete refunds"),
        ("can_refund_card_payments", "Refund card-reader payments"),
        ("can_refund_cash", "Refund in cash"),
        ("can_refund_cashless", "Refund by bank or transfer"),
        ("can_override_fx_rate", "Change the exchange rate on a transfer (within 2%)"),
        ("can_export_gift_card_codes", "Export full gift-card codes"),
    ],
    "Payroll": [
        ("can_view_payroll", "View payroll calculation"),
        # QA 21 Dec 2026 (H1): this sat under Administration, so switching the Payroll group off
        # in the role editor left it on.
        ("can_manage_payroll", "Manage payroll runs and schedules"),
        ("can_view_own_payroll", "See their own earnings (My earnings)"),
        ("can_accrue_payroll", "Confirm pay"),
        # PR D: confirm hand-logged time ("Requests") and approve timesheets. Never your own.
        ("can_approve_time", "Approve staff hours"),
        ("can_create_penalties", "Create penalties"),
        ("can_create_bonuses", "Create bonuses"),
        ("can_export_payroll", "Export the payroll"),
    ],
    "Settings": [
        ("can_manage_settings", "Manage company settings"),
        ("can_manage_roles", "Manage roles and permissions"),
        ("can_manage_employees", "Manage employees"),
        ("can_manage_terminals", "Add and remove card readers"),
        ("can_manage_campaigns", "Run marketing campaigns"),     # owner 24 Dec 2026 (LATER_FOLLOWS)
    ],
    "Checklists": [
        ("can_manage_checklist_templates", "Manage checklist templates"),
        ("can_create_checklist", "Add checklists to work orders"),
        ("can_edit_checklist", "Fill in / edit checklists"),
        ("can_delete_checklist", "Delete checklists from work orders"),
    ],
    # Security phase 2: codes the API already enforced but the role editor couldn't set
    # (rbac._validate rejected them), plus reports/client-data codes.
    "Reports & data": [
        ("can_view_reports", "Run and export reports (incl. custom reports)"),
        ("can_export_clients", "Export the contact list"),
        ("can_delete_clients", "Delete and merge contacts"),
        ("can_export_whole_shop", "Export all shop data"),        # PR E enforces it (al1a1 stored it)
    ],
    "Administration": [
        ("can_view_finance", "Use finance: invoices, payments, cash shifts"),
        ("can_manage_staff", "Manage staff schedules and resources"),
        ("can_delete_orders", "Delete and archive work orders"),
        ("can_recommend", "Create recommendations on work orders"),
        ("can_publish_recommend", "Send recommendations to customers"),
        ("can_approve_rec_for_customer", "Approve recommendations on the customer's behalf (by phone)"),
        ("can_reply_customer", "Reply to customers from the inbox"),
    ],
    "Chats": [
        ("can_view_chats", "See customer chats"),                 # PR E (owner call E6)
        ("can_manage_chats", "Change chat status and mark chats as spam"),
    ],
}

# All valid codes (flat), for validation.
ALL_CODES = {code for group in CATALOG.values() for code, _ in group}

# ── al1a1: the role-rights framework (security fix wave, PR L) ────────────────────────────────
# New rights are stored on every role NOW (one data migration, so nobody loses what they use
# today), but a key only enters CATALOG, and so the role editor, in the PR that enforces it: the
# editor never shows a switch that does nothing (tests/test_permission_catalog.py).
# code -> (editor group, plain label, the PR that enforces it and moves it into CATALOG)
PENDING_CODES: dict[str, tuple[str, str, str]] = {
    "can_refund_to_balance": ("Finance", "Refund as store credit", "C"),
    "can_refund_gift_card": ("Finance", "Refund to a gift card", "C"),
    # Enforced already (services/activity_view hides pay without it), but PR L changes nothing
    # anyone can see: the switch appears in the editor with the activity screen.
    "can_view_pay_in_activity_log": ("Payroll", "See pay amounts in the activity log", "C/E (screen)"),
}
# Every code a role may store: the editor's codes plus the pending ones.
STORED_CODES = ALL_CODES | set(PENDING_CODES)

# Tri-state rights are two booleans: the base code (not "No") and its *_no_approval code.
#   No = base False; Needs approval = base True, no_approval False; Yes = both True.
LEVELS: dict[str, tuple[str, str]] = {
    "sale_discount": ("can_set_discount", "can_discount_no_approval"),
    "sale_price": ("can_edit_sale_price", "can_edit_sale_price_no_approval"),
}
LEVEL_LABELS = {"sale_discount": ("Sales", "Give discounts"), "sale_price": ("Sales", "Change prices")}
# Numeric limits are role columns. max_discount_pct NULL = the shop's discount approval limit applies.
LIMITS: dict[str, dict] = {"max_discount_pct": {"group": "Sales", "label": "Max discount %", "min": 0, "max": 100}}

# Owner call 3 (PR L): gift-card code export is the owner's alone. "Full access" roles (and the
# shop creator's legacy {"all": "write"} role) don't get it unless this is switched on.
FULL_ACCESS_GETS_GIFT_CARD_EXPORT = False
_OWNER_ONLY = () if FULL_ACCESS_GETS_GIFT_CARD_EXPORT else ("can_export_gift_card_codes",)
# The rights only the shop owner has (auth.is_shop_owner): no role, not even the creator's legacy
# {"all": "write"} admin role or a "Full access" one, is given them unless someone grants them.
OWNER_ONLY: frozenset = frozenset(_OWNER_ONLY)

# How each new right is set from what the role has today (the migration and new roles alike).
# A tuple means all of them.
FOLLOWS: dict[str, tuple[str, ...]] = {
    "can_discount_no_approval": ("can_set_discount",),
    "can_edit_sale_price_no_approval": ("can_edit_sale_price",),
    "can_refund_cash": ("can_create_returns",),
    "can_refund_cashless": ("can_create_returns",),
    "can_refund_to_balance": ("can_create_returns",),
    "can_refund_gift_card": ("can_create_returns",),
    "can_override_fx_rate": ("can_transfer_money",),
    "can_export_whole_shop": ("can_manage_settings", "can_export_clients"),
    "can_view_pay_in_activity_log": ("can_view_payroll",),
    "can_approve_time": ("can_manage_payroll",),
    "can_export_gift_card_codes": (),            # nobody but the owner (owner call 3)
    # F10 (migration p1c01): one wrong rate reprices every foreign quote, so changing currencies
    # and rates is no longer open to anyone who can view finance; whoever manages accounts keeps it.
    "can_manage_currencies": ("can_manage_accounts",),
}
# The rights migration al1a1 wrote (its frozen copy must keep matching these). Later rights in
# FOLLOWS are written by their own migration (p1c01: can_manage_currencies).
AL1_CODES = ("can_discount_no_approval", "can_edit_sale_price_no_approval", "can_refund_cash",
             "can_refund_cashless", "can_refund_to_balance", "can_refund_gift_card", "can_override_fx_rate",
             "can_export_whole_shop", "can_view_pay_in_activity_log", "can_approve_time",
             "can_export_gift_card_codes")

# Rights added after al1a1, each written on every role by its own migration (FOLLOWS above is the
# frozen al1a1 set: its migration keeps a copy that must match). Read exactly like FOLLOWS.
LATER_FOLLOWS: dict[str, tuple[str, ...]] = {
    "can_export_products": ("can_manage_inventory",),    # F15, migration p1d01
    # P2-05, migration rv03_merge_products: a merge can't be undone, so it is for owner/admin roles
    # (those who manage roles and may delete products); the owner always has it.
    "can_merge_products": ("can_manage_roles", "can_delete_products"),
    # Owner 24 Dec 2026: writing and sending campaigns had ridden on "Manage company settings". No
    # migration: a role with no value yet follows that right (role_allows), so nobody gains or loses
    # anything, and a new role gets it from that right unless the editor sends it.
    "can_manage_campaigns": ("can_manage_settings",),
    # Orderry parity (article 9145981), migration h51_writeoff_rights: asset write-off and the stock
    # write-off group were all gated by "Manage inventory". Each new right is written on every role
    # from can_manage_inventory, so nobody who writes off stock or assets today loses it; new lower
    # (Specialist/Partner) roles get them OFF (the optional-off default, _NOT_FOR_STAFF).
    "can_write_off_assets": ("can_manage_inventory",),
    "can_view_write_offs": ("can_manage_inventory",),
    "can_create_write_offs": ("can_manage_inventory",),
    "can_edit_write_offs": ("can_manage_inventory",),
    "can_delete_write_offs": ("can_manage_inventory",),
}

# e1a1 (PR E): the two read rights for chats and inquiries. Each is ON when ANY of today's codes
# that already needed to read them is on (replying to or managing chats; creating tickets), so
# only a role with all of them off loses anything: the exploit (isolation ML3).
VIEW_FOLLOWS: dict[str, tuple[str, ...]] = {
    "can_view_chats": ("can_reply_customer", "can_manage_chats"),
    "can_view_leads": ("can_create_tickets",),
}

# Owner 24 Dec 2026: "Edit work orders". Before it, any role that could open a job could change it.
# A role with no value yet keeps editing if it does any job work today (it would have needed to);
# a role with none of these (payroll only, say) can read jobs but not change them.
EDIT_FOLLOWS: dict[str, tuple[str, ...]] = {
    "can_edit_tickets": ("can_create_tickets", "can_close_tickets", "can_assign_staff", "can_add_services",
                         "can_add_products", "can_edit_closed_ticket", "can_transfer_tickets"),
}

# Every catalogue code is enforced somewhere; tests/test_permission_catalog.py keeps it that way.

def permission_errors(perms) -> list:
    """Problems with a role's permissions dict, empty when valid. Valid = known codes only,
    each set to a real boolean. Anything else would be stored but silently ignored by
    enforcement (which only honours an explicit False), so it must be rejected."""
    if not isinstance(perms, dict):
        return ["permissions must be an object of {code: true|false}"]
    errors = []
    unknown = sorted(set(perms) - STORED_CODES)
    if unknown:
        errors.append(f"Unknown permission codes: {unknown}")
    not_bool = sorted(k for k, v in perms.items() if k in STORED_CODES and not isinstance(v, bool))
    if not_bool:
        errors.append(f"Permission values must be true or false: {not_bool}")
    for level, (base, direct) in LEVELS.items():
        if perms.get(base) is False and perms.get(direct) is True:
            errors.append(f"{direct} needs {base}: a right can't be 'without approval' while it is off")
    return errors


# Seed templates (deny-lists per template; anything not listed = allowed).
# Money, payroll, exports and destructive deletes are off for anyone who isn't running the
# shop: a technician or outside partner must not pay themselves, move money or bulk-export
# customers just because a newer code defaulted to "on".
_NOT_FOR_STAFF = {
    "can_view_finance": False, "can_view_cashflow": False, "can_view_cashflow_any_period": False,
    "can_transfer_money": False, "can_delete_transactions": False, "can_correct_transactions": False,
    "can_retroactive_cash": False, "can_manage_accounts": False, "can_manage_currencies": False,
    "can_view_payroll": False, "can_manage_payroll": False, "can_accrue_payroll": False,
    "can_export_payroll": False, "can_create_bonuses": False, "can_create_penalties": False,
    "can_approve_time": False,
    "can_config_exceptional_commissions": False,
    "can_view_reports": False, "can_export_accountant": False, "can_export_clients": False,
    "can_export_sales": False,
    "can_delete_clients": False, "can_delete_orders": False, "can_delete_sales": False,
    "can_delete_refunds": False, "can_delete_products": False, "can_delete_invoices": False,
    "can_delete_tickets": False, "can_issue_credit_notes": False,
    # H-06 (Orderry parity): a technician/partner has no catalog or price editing. Orderry gates
    # these as distinct rights — "Can create new product", "Can edit products" (name/price/stock
    # control), "Can create purchase orders" — so the desk owns the catalog while the bench keeps
    # can_manage_inventory (receiving/transfers/stock counts) and can_add_products (parts on a job).
    # Write-offs (asset + stock) are now their own rights too (h51); supplier creation still rides
    # can_manage_inventory (flagged separately, out of scope here).
    "can_create_products": False, "can_edit_products": False,
    "can_create_purchase_orders": False,
    # Orderry parity (article 9145981): write-off is its own right, OFF for the bench by default
    # (our template choice, not documented Orderry role defaults). Stock handling stays via
    # can_manage_inventory; destroying stock/assets is the desk's call.
    "can_write_off_assets": False, "can_view_write_offs": False, "can_create_write_offs": False,
    "can_edit_write_offs": False, "can_delete_write_offs": False,
    "can_refund_card_payments": False, "can_manage_terminals": False,
    "can_view_purchase_price": False, "can_see_profit": False, "can_set_cost_price": False,
    "can_see_asset_cost": False,
    # QA 31 Oct 2026: the template still showed cash balances, every invoice and credit note,
    # and let a technician give a 100% discount. Billing stays with the desk.
    "can_view_balance": False, "can_view_cashbox": False, "can_export_whole_shop": False,
    "can_view_invoices": False, "can_create_invoices": False, "can_edit_invoices": False,
    "can_edit_issued_invoices": False, "can_view_credit_notes": False, "can_create_credit_notes": False,
    "can_create_incomes": False, "can_create_expenses": False, "can_create_returns": False,
    "can_approve_discount": False, "can_set_discount_type": False,
    # PR C1 (owner call C2): discounts and price changes at the till are "Needs approval" (a
    # manager's PIN), never "No"; on jobs and coupons that still means no (they need "Yes").
    "can_set_discount": True, "can_discount_no_approval": False,
    "can_edit_sale_price_no_approval": False,
    "can_refund_cash": False, "can_refund_cashless": False, "can_override_fx_rate": False,
    "can_make_client_payments": False,
    "can_take_payments": False, "can_create_payment_links": False,
    # QA 18 Dec 2026: the job's Invoices and payments tab showed money controls while its
    # invoice list refused them (the seeded technician role already hid it). New roles only.
    "can_view_invoices_tab": False,
}
TEMPLATES = {
    "Full access": {"can_use_sense_suggestions": True, "can_approve_agent_sends": True},   # nothing denied
    "Manager": {"can_delete_transactions": False, "can_manage_roles": False,
                "can_use_sense_suggestions": True},
    "Partner": {"can_manage_settings": False, "can_manage_roles": False,
                "can_manage_employees": False, "can_make_calls": False, **_NOT_FOR_STAFF,
                "can_manage_membership_plans": False, "can_change_memberships": False},
    # QA wave 3: a technician added a line to a delivered, paid job and it owed money again.
    # Reopening or changing a finished job is the desk's call (migration ce144w3).
    "Specialist": {"can_manage_settings": False, "can_manage_roles": False,
                   "can_manage_employees": False, **_NOT_FOR_STAFF, "can_edit_closed_ticket": False,
                   "can_manage_membership_plans": False, "can_change_memberships": False},
}


if FULL_ACCESS_GETS_GIFT_CARD_EXPORT:   # owner call 3 flipped: new "Full access" roles get it too
    TEMPLATES["Full access"]["can_export_gift_card_codes"] = True

# Who may read the role list (the role editor, the invite form, payroll's per-role filter). A
# technician read every role's permissions (QA 31 Oct 2026); their own come from /auth/me.
ROLE_READERS = ("can_manage_roles", "can_manage_employees", "can_view_payroll")

# Codes that were always opt-in (only an explicit True grants them), even for legacy roles.
OPT_IN = {"can_override_reservation", "can_change_kit_price", "can_use_sense_suggestions", "can_approve_agent_sends",
          "can_export_gift_card_codes"}


def role_allows(role, perm_key: str) -> bool:
    """The one permission check, for a role.

    No role = nothing (audit SEC-11: it used to mean "the owner", so a caller that loaded a role by
    id and got None, a deleted or dangling role, granted everything). The shop owner is decided by
    `auth.has_perm` (is_shop_owner), never here.

    Explicit roles (perms_explicit) are default-deny: only a code set to True is granted, so
    a permission added later stays off until someone turns it on. Legacy roles keep the old
    deny-wins rule (granted unless set to False) until they're snapshotted."""
    if not role:
        return False
    perms = role.permissions or {}
    if not getattr(role, "perms_explicit", False) and perms.get("all") == "write":
        return perm_key not in _OWNER_ONLY   # the shop creator's legacy "admin" role: everything
    follows = FOLLOWS.get(perm_key) if perm_key in FOLLOWS else LATER_FOLLOWS.get(perm_key)
    if follows is not None and perm_key not in perms:
        # al1a1: a new right the role has no value for (a role made after the migration, which keeps
        # new_role_permissions' contract) is what it follows today; gift-card export follows nothing.
        like = follows
        return bool(like) and all(role_allows(role, c) for c in like)
    if perm_key in VIEW_FOLLOWS and perm_key not in perms:
        # e1a1: a role with no value yet reads what it could already see
        return any(role_allows(role, c) for c in VIEW_FOLLOWS[perm_key])
    if perm_key in EDIT_FOLLOWS and perm_key not in perms:
        return any(role_allows(role, c) for c in EDIT_FOLLOWS[perm_key])
    if getattr(role, "perms_explicit", False) or perm_key in OPT_IN:
        return perms.get(perm_key) is True
    return perms.get(perm_key) is not False


def effective_permissions(role) -> dict:
    """{code: bool} for every catalogue code, as role_allows sees it."""
    return {code: role_allows(role, code) for code in sorted(ALL_CODES)}


def explicit_permissions(role) -> dict:
    """Snapshot a role into an allow-list that grants exactly what it grants today (the stored
    pending codes included, so a later snapshot can't silently switch one off)."""
    return {code: role_allows(role, code) for code in sorted(STORED_CODES)}


def full_access_permissions() -> dict:
    """Every code granted, opt-in ones included (the shop creator's admin role), except what is the
    owner's alone (owner call L3). The owner has every right anyway (auth.is_shop_owner)."""
    return {code: code not in _OWNER_ONLY for code in ALL_CODES}


def discount_allowed(role) -> bool:
    """Discounts outright ("Yes"): what jobs, coupons and a client's standing discount need. A role
    at "Needs approval" gives a discount only at the till, with a manager's PIN."""
    return role_allows(role, "can_set_discount") and role_allows(role, "can_discount_no_approval")


def price_edit_allowed(role) -> bool:
    return role_allows(role, "can_edit_sale_price") and role_allows(role, "can_edit_sale_price_no_approval")


def grant_c1_levels(perms: dict, explicit: bool) -> tuple[dict, bool]:
    """Migration c1a1 (owner call C2): a role that may not discount (or change prices) becomes
    "Needs approval": the till never enforced either right, so no sale that works today is refused,
    it asks for a manager's PIN instead. Outside the till nothing changes, because jobs, coupons and
    a client's standing discount need the "Yes" level (discount_allowed / price_edit_allowed), which
    such a role still doesn't have. A role that may is left as it is. The shop creator's admin role
    ({"all": "write"}) is left alone. Returns (new permissions, changed?)."""
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)
    for base, direct in LEVELS.values():
        off = perms.get(base) is not True if explicit else perms.get(base) is False
        if off:
            perms[base] = True
            perms[direct] = False
    return perms, perms != before


def _follow(perms: dict, allows) -> dict:
    """The al1a1 rights for a role, each from the codes it follows (FOLLOWS)."""
    return {code: bool(like) and all(allows(c) for c in like)
            for code, like in FOLLOWS.items() if code in AL1_CODES}


def make_explicit(role) -> bool:
    """Convert a legacy role in place (idempotent). Returns True if it changed."""
    if getattr(role, "perms_explicit", False):
        return False
    role.permissions = explicit_permissions(role)
    role.perms_explicit = True
    return True


def new_role_permissions(template: str | None = None, overrides: dict | None = None) -> dict:
    """Permissions for a role created now. With a template: every current code on (except the
    opt-in ones), then the template's denies. Without one: everything off. Then what the editor
    set. (Starting a blank role from all-on let a role sent with a few codes get ~110 of them,
    settings and roles included — QA 31 Oct 2026.)"""
    if template:
        perms = {code: code not in OPT_IN for code in ALL_CODES}
        perms.update(TEMPLATES.get(template, {}))
    else:
        perms = {code: False for code in ALL_CODES}
    perms.update({k: bool(v) for k, v in (overrides or {}).items()})
    # PR C1: a right the editor (or an API client) didn't send, and the template doesn't set, follows
    # what it follows (FOLLOWS): a role given "Create returns" can refund in cash, one given "Give
    # discounts" gives them without a PIN, as before these rights were split out.
    fixed = set(overrides or {}) | set(TEMPLATES.get(template, {}) if template else {})
    for code, like in (FOLLOWS | LATER_FOLLOWS).items():
        if code in ALL_CODES and code not in fixed:
            perms[code] = bool(like) and all(perms.get(c) is True for c in like)
    # Like FOLLOWS: "Edit work orders" (24 Dec 2026), when not sent, follows the job rights, so an
    # API client making a desk or bench role from a few codes still gets one that can work jobs.
    for code, any_of in EDIT_FOLLOWS.items():
        if code not in fixed and not template:
            perms[code] = any(perms.get(c) is True for c in any_of)
    return perms


def in_location_scope(role, location_id) -> bool:
    """True if a role may act at a location. 'all' scope or no location => allowed."""
    if not role or getattr(role, "location_scope", "all") != "selected":
        return True
    if not location_id:
        return False
    from backend.services.scoping import _ids    # one parser for the legacy JSON-in-Text column
    return location_id in _ids(role.location_ids)


def grant_go_codes(perms: dict, explicit: bool) -> tuple[dict, bool]:
    """Migration gc144g1: closing and payments became permissions, and estimate / pay-link codes
    started being enforced. Returns (new permissions, changed?) so nobody's access changes:
    - explicit roles: can_close_tickets on (closing needed nothing before); can_take_payments and
      can_create_payment_links copy can_view_finance (both were gated by it); can_create_estimates,
      if missing, copies can_create_tickets.
    - legacy (deny-wins) roles: the two money codes are written as False when the role already
      denies can_view_finance, so they don't suddenly default to allowed.
    The shop creator's admin role ({"all": "write"}) is left alone: it has everything."""
    perms = dict(perms or {})
    if perms.get("all") == "write":
        return perms, False
    before = dict(perms)
    if explicit:
        finance = perms.get("can_view_finance") is True
        perms.setdefault("can_close_tickets", True)
        perms.setdefault("can_create_estimates", perms.get("can_create_tickets") is True)
        perms["can_take_payments"] = finance
        perms["can_create_payment_links"] = finance
    elif perms.get("can_view_finance") is False:
        perms["can_take_payments"] = False
        perms["can_create_payment_links"] = False
    return perms, perms != before


def grant_membership_codes(perms: dict, explicit: bool) -> tuple[dict, bool]:
    """Migration mb145a1: the four membership codes, without anyone gaining or losing access
    they'd expect. Selling and applying benefits follow "create work orders"; setting up and
    changing memberships follow "manage settings".
    - explicit (default-deny) roles: each code copies the code it follows.
    - legacy (deny-wins) roles: a code is written False when the role already denies the code it
      follows, so a restricted role doesn't suddenly get plan management by default.
    The shop creator's admin role ({"all": "write"}) is left alone: it has everything."""
    perms = dict(perms or {})
    if perms.get("all") == "write":
        return perms, False
    changed = False
    follow = {
        "can_sell_memberships": "can_create_tickets",
        "can_apply_membership_benefits": "can_create_tickets",
        "can_change_memberships": "can_manage_settings",
        "can_manage_membership_plans": "can_manage_settings",
    }
    for code, like in follow.items():
        if code in perms:
            continue
        if explicit:
            perms[code] = perms.get(like) is True
            changed = True
        elif perms.get(like) is False:
            perms[code] = False
            changed = True
    return perms, changed


def grant_al1_codes(perms: dict, explicit: bool) -> tuple[dict, bool]:
    """Migration al1a1: the new rights, so every role keeps exactly what it uses today except the
    exploits (listing gift-card codes, any FX rate, pay in the log without payroll rights).
    Returns (new permissions, changed?).

    - explicit (default-deny) roles: each code is written from the codes it follows (FOLLOWS).
    - legacy (deny-wins) roles: a code is written False when what it follows is off, so it doesn't
      default to allowed (gift-card export follows nothing and is OPT_IN: off unless granted).
    The discount cap (roles.max_discount_pct) starts empty, which means "the shop's discount
    approval limit applies", exactly today's rule. The shop creator's admin role
    ({"all": "write"}) is left alone: it has everything but what is the owner's alone."""
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)

    def allows(code: str) -> bool:
        if explicit or code in OPT_IN:
            return perms.get(code) is True
        return perms.get(code) is not False

    for code, value in _follow(perms, allows).items():
        if code in perms:
            continue
        if explicit or not value:
            perms[code] = value
    return perms, perms != before


def grant_view_codes(perms: dict, explicit: bool) -> tuple[dict, bool]:
    """Migration e1a1 (PR E): "See customer chats" and "See inquiries", copied from today's access
    (VIEW_FOLLOWS: any of the codes that let the role read them before). Returns (perms, changed?).
    - explicit (default-deny) roles: each code is written from what it follows.
    - legacy (deny-wins) roles: written False only when everything it follows is off.
    The shop creator's admin role ({"all": "write"}) is left alone: it has everything."""
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)

    def allows(code: str) -> bool:
        if explicit or code in OPT_IN:
            return perms.get(code) is True
        return perms.get(code) is not False

    for code, like in VIEW_FOLLOWS.items():
        if code in perms:
            continue
        value = any(allows(c) for c in like)
        if explicit or not value:
            perms[code] = value
    return perms, perms != before


def grant_later_codes(perms: dict, explicit: bool, codes=None) -> tuple[dict, bool]:
    """The migrations of LATER_FOLLOWS rights (p1d01: can_export_products): each right is written
    from what it follows, so nobody loses what they do today. Same rule as grant_al1_codes:
    explicit roles get the value, legacy (deny-wins) roles get False only when it is off; the shop
    creator's {"all": "write"} role is left alone."""
    perms = dict(perms or {})
    if not explicit and perms.get("all") == "write":
        return perms, False
    before = dict(perms)

    def allows(code: str) -> bool:
        if explicit or code in OPT_IN:
            return perms.get(code) is True
        return perms.get(code) is not False

    for code in (codes or LATER_FOLLOWS):
        like = LATER_FOLLOWS[code]
        if code in perms:
            continue
        value = bool(like) and all(allows(c) for c in like)
        if explicit or not value:
            perms[code] = value
    return perms, perms != before
