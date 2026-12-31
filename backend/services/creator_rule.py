"""Who a new work order lands on when the person creating it may see only their own work orders.

Owner 24 Dec 2026: a role limited to "Only work orders assigned to them" sees a work order when they
are its technician (assignee) or its manager (scoping.own_order_cond). Like Orderry, whoever
creates a work order is then put on it, so they don't lose it the moment they save it. Every path
where an employee creates a work order uses this one rule: the New work order form, Duplicate,
an appointment turned into a work order and an inquiry converted by an employee. (A customer's
own self check-in has no employee creator, so nothing changes there.)

The rule, only for a creator whose role is limited to their own work orders and who would not
otherwise be on the work order:

1. A manager the user picked stays. The creator is not put in their place.
2. Otherwise (no manager, or one filled in by a default such as the customer's account manager)
   the creator becomes the manager, if their role shows them in the Managers list ("Display in
   the Managers list"). A manager that came from the default moves to the assignee when nobody
   is assigned, so the customer's account manager keeps the work order.
3. If the creator isn't in the Managers list, they become the assignee when nobody is assigned
   and they are in the Assignee list.
4. Otherwise nothing changes: the role is set up so it can't be put on work orders, and the work
   order is visible to the people it is on (the creator then loses sight of it, as their role says).
"""
from typing import Optional

from backend.models import Employee


async def _listed(db, emp: Employee, code: str) -> bool:
    """orders._assert_listed's rule, without raising: someone with no role is listed."""
    if not getattr(emp, "role_id", None):
        return True
    from backend.services.auth import has_perm
    return await has_perm(db, emp, code)


async def creator_on_new_order(db, current: Optional[Employee], assigned_to_id: Optional[str],
                               manager_id: Optional[str], *, manager_is_default: bool = False
                               ) -> tuple[Optional[str], Optional[str]]:
    """(assigned_to_id, manager_id) for a work order `current` is creating.

    `manager_is_default`: the manager wasn't picked by the user (it came from the customer's account
    manager), so the creator may take it over (rule 2)."""
    if current is None or not getattr(current, "id", None):
        return assigned_to_id, manager_id
    if current.id in (assigned_to_id, manager_id):
        return assigned_to_id, manager_id
    from backend.services.scoping import scope_for
    if not (await scope_for(db, current)).own_orders:
        return assigned_to_id, manager_id
    if manager_id and not manager_is_default:
        return assigned_to_id, manager_id                       # rule 1
    if await _listed(db, current, "display_in_managers"):       # rule 2
        return (assigned_to_id or manager_id), current.id
    if not assigned_to_id and await _listed(db, current, "display_in_assignees"):
        return current.id, manager_id                           # rule 3
    return assigned_to_id, manager_id                           # rule 4
