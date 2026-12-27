"""Repair databases that `alembic upgrade head` skipped revisions on, used by backend/migrations/env.py.

d1a1 (staff time requests) was written on a branch where it came straight after al1a1, later e1a1.
When that branch was merged, d1a1 was moved after c1a3, so e1a1, sb01a, sf01a, c1a1, c1a2 and c1a3
now come before it. A database migrated on the old branch records d1a1 (or a later revision) as
applied, so alembic treats everything before it as done and never runs those revisions: the app
then fails on missing columns and tables (employees.mfa_fail_count, manager_approvals,
gift_cards.code_hash ...).

`repair_skipped_revisions` runs before the normal upgrade. It does nothing unless the recorded
revision is d1a1 or after it AND the schema of one of those revisions is missing. Then it runs the
missing revisions' own upgrade steps, in chain order, one transaction each (as the normal run does),
without moving alembic_version: the chain is unchanged and has one head, and a repair cut short is
picked up again by the next run. Every step only adds what the code of d1a1 onwards already expects
(expand only), so an image still running keeps working.
"""
import logging

import sqlalchemy as sa
from alembic.operations import Operations

# alembic.ini's fileConfig() disables loggers created before it (this module is imported first),
# so log on alembic's own logger, as the revisions do.
log = logging.getLogger("alembic.runtime.migration")

MOVED_AFTER = "d1a1"
# The revisions d1a1 was moved after, in chain order, with what each one leaves in the schema.
# c1a1 only rewrites role rights and skips roles it already did, so it has no marker: it runs again
# whenever a later one is repaired.
SKIPPED = (
    ("e1a1", ("index", "media_blobs", "ix_media_blobs_order_id")),
    ("sb01a", ("column", "api_keys", "rotated_by_id")),
    ("sf01a", ("table", "oauth_states", None)),
    ("c1a1", None),
    ("c1a2", ("table", "manager_approvals", None)),
    ("c1a3", ("index", "gift_cards", "uq_gift_cards_org_code_hash")),
)


def _present(insp, marker) -> bool:
    kind, table, name = marker
    if not insp.has_table(table):
        return False
    if kind == "table":
        return True
    if kind == "column":
        return name in {c["name"] for c in insp.get_columns(table)}
    return name in {i["name"] for i in insp.get_indexes(table)}


def _after_moved(script, heads) -> bool:
    for head in heads:
        if any(r.revision == MOVED_AFTER for r in script.iterate_revisions(head, "base")):
            return True
    return False


def skipped_revisions(migration_context, script) -> list[str]:
    """The revisions to run again, in order; empty for every database alembic migrated in order."""
    heads = migration_context.get_current_heads()
    if not heads or not _after_moved(script, heads):
        return []
    insp = sa.inspect(migration_context.connection)
    missing = [rev for rev, marker in SKIPPED if marker is not None and not _present(insp, marker)]
    if not missing:
        return []
    order = [rev for rev, _ in SKIPPED]
    first = order.index(missing[0])
    return [rev for rev, marker in SKIPPED[first:] if marker is None or rev in missing]


def repair_skipped_revisions(migration_context, script) -> list[str]:
    """Run the upgrade of each skipped revision; returns the ones run."""
    todo = skipped_revisions(migration_context, script)
    if not todo:
        return []
    log.warning("alembic_version says %s, but revisions %s were never applied (the chain was reordered "
                "after this database was migrated). Applying them now; alembic_version is left as it is.",
                ", ".join(migration_context.get_current_heads()), ", ".join(todo))
    with Operations.context(migration_context):
        for rev in todo:
            log.info("Repairing skipped revision %s", rev)
            with migration_context.begin_transaction(_per_migration=True):
                script.get_revision(rev).module.upgrade()
    return todo
