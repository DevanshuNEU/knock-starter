"""`GET /api/holds`: the hold zone, approved emails held by a reply, split into parked and back."""
from outreach.api.models.base import Wire


class HeldCompanyWire(Wire):
    company_id: int
    name: str
    emails: int


class HoldGroup(Wire):
    emails: int
    companies: list[HeldCompanyWire]


class HoldZoneView(Wire):
    parked: HoldGroup  # nothing new from these companies since he handled the reply: off his list
    back: HoldGroup  # someone at these companies wrote again: waiting on him
