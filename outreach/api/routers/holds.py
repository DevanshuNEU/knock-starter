"""The hold zone (Dec 21): `GET /api/holds` splits the approved emails a reply holds into parked (nothing new from
that company since he handled the reply) and back (someone there wrote again). Reads only."""
from fastapi import APIRouter, Request

from outreach.api.db import read_conn
from outreach.api.models.holds import HeldCompanyWire, HoldGroup, HoldZoneView
from outreach.api.queries.holds import HeldCompany, hold_zone

router = APIRouter(prefix="/holds", tags=["holds"])


def _group(rows: list[HeldCompany]) -> HoldGroup:
    return HoldGroup(emails=sum(r.emails for r in rows),
                     companies=[HeldCompanyWire(company_id=r.company_id, name=r.name, emails=r.emails) for r in rows])


@router.get("", response_model=HoldZoneView)
def holds(request: Request) -> HoldZoneView:
    with read_conn(request) as conn:
        zone = hold_zone(conn)
    return HoldZoneView(parked=_group(zone.parked), back=_group(zone.back))
