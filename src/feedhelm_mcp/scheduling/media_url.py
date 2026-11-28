"""Pure check: does a media link look like a signed link that stops working after a while?

Scheduled posts go out later, so a link with an expiry may be dead by then. The tools only warn; the
link is still accepted, and Meta's answer at publish time decides.
"""

from typing import Final
from urllib.parse import parse_qsl, urlsplit

_EXPIRING_PARAMS: Final = frozenset(
    {"x-amz-expires", "expires", "se", "sig", "signature", "x-amz-signature", "x-goog-expires"}
)


def link_may_expire(url: str) -> bool:
    try:
        query = urlsplit(url).query
    except ValueError:
        return False
    return any(name.lower() in _EXPIRING_PARAMS for name, _ in parse_qsl(query, keep_blank_values=True))
