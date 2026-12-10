"""Helpers shared by the API routers: client IP, pagination and the response field types."""

from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Annotated

from fastapi import Query, Request
from pydantic import BaseModel, ConfigDict, PlainSerializer
from pydantic.alias_generators import to_camel

from doctorholiday.models import IPAddress
from doctorholiday.validation import RequestModel

NO_STORE = {"Cache-Control": "no-store"}


def _parse_ip(value: str) -> IPv4Address | IPv6Address | None:
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    # `::ffff:1.2.3.4` is the same client as `1.2.3.4`.
    return (
        address.ipv4_mapped if isinstance(address, IPv6Address) and address.ipv4_mapped else address
    )


def client_ip(request: Request) -> IPAddress | None:
    """The address of the client, for rate limits and the audit log (BR-03, BR-19; #75).

    Without trusted proxies (`TRUSTED_PROXIES`, the default) it is the direct peer. If the peer is
    a trusted proxy (the ingress), the client is the right-most address in `X-Forwarded-For` that
    is not itself a trusted proxy: every proxy appends the address it saw, so the entries on the
    left are whatever the client or an earlier hop claimed. A malformed entry means the header is
    not to be believed, and the peer is used. Anything the client sends is ignored unless the
    peer is trusted.
    """
    if request.client is None:
        return None
    peer = _parse_ip(request.client.host)
    if peer is None:
        return None
    trusted = request.app.state.settings.trusted_proxies
    if not trusted or not any(peer in network for network in trusted):
        return peer
    forwarded = [
        entry
        for header in request.headers.getlist("x-forwarded-for")
        for entry in header.split(",")
    ]
    for entry in reversed(forwarded):
        address = _parse_ip(entry)
        if address is None:
            return peer
        if not any(address in network for network in trusted):
            return address
    return peer


# Pagination of every list (BR-20, `Limit` and `Offset` in openapi.yaml).
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=10_000)]
DEFAULT_LIMIT = 20


def utc_iso(value: datetime) -> str:
    # The contract's Timestamp: the server returns UTC with `Z`, whatever the session time zone
    # of the database connection is.
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


UtcDatetime = Annotated[datetime, PlainSerializer(utc_iso, return_type=str)]


class CamelRequest(RequestModel):
    """Request body with the contract's camelCase field names (`doctorId`, `startsAt`, ...)."""

    model_config = ConfigDict(alias_generator=to_camel)


class ResponseModel(BaseModel):
    """Response body with camelCase field names; built by field name in the code."""

    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)


class Page[T](ResponseModel):
    """`PageMeta` plus `items` (BR-20)."""

    limit: int
    offset: int
    total: int
    items: list[T]
