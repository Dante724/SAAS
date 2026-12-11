"""Marketing source, copied onto every new job and sale from its client (P3-06, D21).

Jobs are made in many places (counter, inquiry, self check-in, appointment, duplicate, API, Tekly Go)
and sales at the till and through the API. Rather than edit each one, a before-flush hook gives a NEW
order or sale its client's source, campaign and medium when it has none of its own yet. It never
overwrites: a route that already set a source (an inquiry's, a tracked link's) wins.
"""
from sqlalchemy import event, select
from sqlalchemy.orm import Session


@event.listens_for(Session, "before_flush")
def _carry_client_source(session: Session, flush_context, instances) -> None:
    from backend.models import Client, Order, Sale
    from backend.services.marketing_source import carry

    todo = [o for o in session.new if isinstance(o, (Order, Sale)) and o.client_id and not o.source]
    if not todo:
        return
    found: dict = {}
    missing = set()
    for o in todo:
        c = session.identity_map.get(session.identity_key(Client, o.client_id)) if o.client_id else None
        if c is not None:
            found[o.client_id] = {"source": c.source, "campaign": c.campaign, "medium": c.medium}
        else:
            missing.add(o.client_id)
    if missing:
        with session.no_autoflush:
            for cid, src, camp, med in session.execute(
                    select(Client.id, Client.source, Client.campaign, Client.medium)
                    .where(Client.id.in_(missing))).all():
                found[cid] = {"source": src, "campaign": camp, "medium": med}
    for o in todo:
        vals = found.get(o.client_id)
        if vals:
            carry(vals, o)
