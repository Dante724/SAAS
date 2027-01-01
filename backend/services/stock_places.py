"""The locations one person works with in stock: orders, counts, documents, movements, layers and bins.

A role can be limited twice: to some locations (`location_scope`) and to some warehouses
(`warehouse_scope`). Stock figures already apply both (services/home.low_stock_for); a purchase order
or a count belongs to a place the same way, so its lists, its single record and every change to it
ask here. Lists filter; one record outside the person's places answers 403 in the words the rest of
the app uses."""
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import or_

from backend.services import scoping, warehouses


@dataclass(frozen=True)
class Places:
    locations: Optional[frozenset]                 # the role's locations; None = all
    reach: Optional[warehouses.Reach]              # the warehouses reached; None = all

    @property
    def all(self) -> bool:
        return self.locations is None and self.reach is None

    def sees(self, location_id: Optional[str], warehouse_id: Optional[str] = None) -> bool:
        if location_id is None:
            return not warehouse_id or warehouses.reachable(self.reach, None, warehouse_id)
        if self.locations is not None and location_id not in self.locations:
            return False
        if self.reach is None:
            return True
        return warehouses.reachable(self.reach, location_id, warehouse_id) if warehouse_id \
            else self.reach.touches(location_id)

    def holds(self, location_id: Optional[str], warehouse_id: Optional[str] = None) -> bool:
        """`sees` for stock itself: what names no warehouse is in the location's default one."""
        if self.locations is not None and location_id is not None and location_id not in self.locations:
            return False
        return warehouses.reachable(self.reach, location_id, warehouse_id)

    def stock(self, location, warehouse) -> list:
        """`holds` as SQL conditions on a table's location and warehouse columns."""
        out = [] if self.locations is None else \
            [or_(location.is_(None), location.in_(sorted(self.locations) or [""]))]
        r = self.reach
        if r is None:
            return out
        loose, denied = warehouse.is_(None), sorted(r.denied) or [""]
        if r.all_access:
            return [*out, or_(warehouse.notin_(denied),
                              loose & or_(location.is_(None), location.notin_(sorted(r.denied_default_locs) or [""])))]
        mine = sorted((r.locations | r.default_locs) - r.denied_default_locs) or [""]
        return [*out, or_(warehouse.in_(sorted(r.warehouses - r.denied) or [""]),
                          location.in_(sorted(r.locations) or [""]) & warehouse.notin_(denied),
                          loose & or_(location.is_(None), location.in_(mine)))]

    def conds(self, location, warehouse=None) -> list:
        """The same rule as SQL conditions on a table's location (and warehouse) columns."""
        out = []
        if self.locations is not None:
            out.append(location.in_(sorted(self.locations) or [""]))
        r = self.reach
        if r is None:
            return out
        here = location.in_(sorted(r.locations | r.wh_locs) or [""])
        if warehouse is None:
            return out if r.all_access else [*out, here]
        if r.all_access:
            return [*out, or_(warehouse.is_(None), warehouse.notin_(sorted(r.denied) or [""]))]
        return [*out, or_(location.in_(sorted(r.locations) or [""]),
                          warehouse.in_(sorted(r.warehouses) or [""]),
                          warehouse.is_(None) & here)]


async def places_for(db, current) -> Places:
    return Places((await scoping.scope_for(db, current)).locations, await warehouses.reach(db, current))


async def require(db, current, location_id: Optional[str], warehouse_id: Optional[str] = None) -> None:
    """403 unless this person works with the place."""
    if not (await places_for(db, current)).sees(location_id, warehouse_id):
        raise scoping.forbid(scoping.OUT_OF_SCOPE_LOCATION)
