from outreach.api.models.base import Wire


class SourceLink(Wire):
    label: str
    url: str
