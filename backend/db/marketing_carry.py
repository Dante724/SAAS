"""Marketing source, copied onto every new job and sale from its client (P3-06, D21).

Jobs are made in many places (counter, inquiry, self check-in, appointment, duplicate, API, Teckli Go)
and sales at the till and through the API. Rather than edit each one, a before-flush hook gives a NEW
order or sale its client's source, campaign and medium when it has none of its own yet. It never
overwrites: a route that already set a source (an inquiry's, a tracked link's) wins.
"""
from sqlalchemy import event, select
from sqlalchemy.orm import Session


def _loaded_client(o):
    """The Client set on o.client before the flush (not lazy-loaded: no SQL inside a flush)."""
    return o.__dict__.get("client")


@event.listens_for(Session, "before_flush")
def _carry_client_source(session: Session, flush_context, instances) -> None:
    from backend.models import Client, Order, Sale
    from backend.services.marketing_source import carry

    todo = [o for o in session.new if isinstance(o, (Order, Sale)) and not o.source
            and (o.client_id or _loaded_client(o) is not None)]
    if not todo:
        return
    # clients added in this same flush have no row yet: read them from the session
    new_clients = {c.id: c for c in session.new if isinstance(c, Client) and c.id}
    found: dict = {}
    missing = set()
    for o in todo:
        c = _loaded_client(o)
        if c is None:
            c = new_clients.get(o.client_id) or session.identity_map.get(session.identity_key(Client, o.client_id))
        if c is not None:
            found[id(o)] = {"source": c.source, "campaign": c.campaign, "medium": c.medium}
        else:
            missing.add(o.client_id)
    if missing:
        with session.no_autoflush:
            rows = {cid: {"source": src, "campaign": camp, "medium": med}
                    for cid, src, camp, med in session.execute(
                        select(Client.id, Client.source, Client.campaign, Client.medium)
                        .where(Client.id.in_(missing))).all()}
        for o in todo:
            if id(o) not in found and o.client_id in rows:
                found[id(o)] = rows[o.client_id]
    for o in todo:
        vals = found.get(id(o))
        if vals:
            carry(vals, o)
