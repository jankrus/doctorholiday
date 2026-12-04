"""The client IP behind the ingress (#75): X-Forwarded-For counts only from a trusted proxy.

The right-most address that is not a trusted proxy wins; the left-most entries are whatever the
client claimed, so a forged one never decides. Without trusted proxies the header is ignored.
"""

from ipaddress import ip_address, ip_network
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from doctorholiday.api.common import client_ip

INGRESS = "192.168.1.7"  # a pod of the ingress controller
CLIENT = "203.0.113.50"
POD_NETWORK = [ip_network("192.168.0.0/16")]


def _request(
    peer: str | None,
    forwarded: list[str],
    trusted: list[object],
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    scope = {
        "type": "http",
        "headers": headers + (extra_headers or []),
        "client": (peer, 40000) if peer else None,
        "app": SimpleNamespace(
            state=SimpleNamespace(settings=SimpleNamespace(trusted_proxies=trusted))
        ),
    }
    return Request(scope)


def test_without_trusted_proxies_the_header_is_ignored() -> None:
    request = _request(CLIENT, ["198.51.100.1"], [])

    assert client_ip(request) == ip_address(CLIENT)


def test_a_trusted_peer_gives_the_address_it_saw() -> None:
    request = _request(INGRESS, [CLIENT], POD_NETWORK)

    assert client_ip(request) == ip_address(CLIENT)


def test_a_forged_left_most_entry_is_ignored() -> None:
    # The client sent `1.2.3.4`; the ingress appended the address it really saw.
    request = _request(INGRESS, [f"1.2.3.4, {CLIENT}"], POD_NETWORK)

    assert client_ip(request) == ip_address(CLIENT)


def test_an_untrusted_peer_cannot_set_the_address() -> None:
    request = _request("198.51.100.9", [f"1.2.3.4, {CLIENT}"], POD_NETWORK)

    assert client_ip(request) == ip_address("198.51.100.9")


def test_trusted_proxies_in_the_chain_are_skipped() -> None:
    # client -> a proxy of ours (192.168.5.5) -> the ingress -> the backend
    request = _request(INGRESS, [f"{CLIENT}, 192.168.5.5"], POD_NETWORK)

    assert client_ip(request) == ip_address(CLIENT)


def test_several_header_lines_are_read_as_one_chain() -> None:
    request = _request(INGRESS, ["1.2.3.4", CLIENT], POD_NETWORK)

    assert client_ip(request) == ip_address(CLIENT)


def test_a_malformed_entry_falls_back_to_the_peer() -> None:
    request = _request(INGRESS, [f"{CLIENT}, not-an-address"], POD_NETWORK)

    assert client_ip(request) == ip_address(INGRESS)


def test_only_trusted_entries_fall_back_to_the_peer() -> None:
    request = _request(INGRESS, ["192.168.5.5"], POD_NETWORK)

    assert client_ip(request) == ip_address(INGRESS)


def test_a_trusted_peer_without_the_header_is_the_peer() -> None:
    request = _request(INGRESS, [], POD_NETWORK)

    assert client_ip(request) == ip_address(INGRESS)


def test_an_ipv4_mapped_ipv6_address_is_the_ipv4_address() -> None:
    request = _request(INGRESS, [f"::ffff:{CLIENT}"], POD_NETWORK)

    assert client_ip(request) == ip_address(CLIENT)


def test_ipv6_clients_and_proxies() -> None:
    request = _request("fd00::7", ["2001:db8::1234"], [ip_network("fd00::/8")])

    assert client_ip(request) == ip_address("2001:db8::1234")


@pytest.mark.parametrize("trusted", [[], POD_NETWORK])
def test_no_peer_is_no_address(trusted: list[object]) -> None:
    assert client_ip(_request(None, [CLIENT], trusted)) is None
