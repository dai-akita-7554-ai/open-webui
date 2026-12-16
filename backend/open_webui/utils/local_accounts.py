"""Local login names are independent of the optional social profile handle."""

from typing import Annotated

from pydantic import AfterValidator, StringConstraints

LoginName = Annotated[
    str,
    StringConstraints(pattern=r'^[a-zA-Z0-9._-]{3,32}$'),
    AfterValidator(str.lower),
]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def local_address(username: str) -> str:
    """Keep existing user IDs, uniqueness constraints and credential lookups."""
    return f'{username.lower()}@chat.lan'
