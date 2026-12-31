"""Every new contact gets the shop's next number, whichever way it is added (form, import, inquiry,
call, API). Numbers come from a counter and are never given twice, so a deleted or merged contact
can come back with its own."""
from sqlalchemy import func, select, update


def number_contact(mapper, connection, c) -> None:
    from backend.models import Client, NumberSequence
    if c.client_number is not None or not c.org_id:
        return
    mine = (NumberSequence.org_id == c.org_id, NumberSequence.doc_type == "contact",
            NumberSequence.scope_key == "org")
    take = (update(NumberSequence).where(*mine).values(next_value=NumberSequence.next_value + 1)
            .returning(NumberSequence.next_value))
    n = connection.execute(take).scalar_one_or_none()
    if n is None:       # the shop's first: start after any number already out
        if connection.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        start = connection.execute(select(func.coalesce(func.max(Client.client_number), 0) + 1).where(
            Client.org_id == c.org_id)).scalar_one()
        connection.execute(insert(NumberSequence).values(
            org_id=c.org_id, doc_type="contact", scope_key="org", template="{C}",
            next_value=start).on_conflict_do_nothing())
        n = connection.execute(take).scalar_one()
    c.client_number = n - 1
