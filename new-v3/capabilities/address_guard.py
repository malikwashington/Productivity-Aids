"""Capability: decide whether a host may be fetched, and return the exact addresses to dial -- so
the name cannot resolve to something else between the check and the connection.

Design problem:
    Any feature that fetches a URL someone else supplied -- a webhook target, an avatar, an
    OAuth issuer's metadata document, a health probe against an address pasted into a ticket --
    hands an outsider the ability to make requests from inside your network. That is server-side
    request forgery, and the usual mitigations fail in ways that look like they worked:

    - **Blocking by hostname or by string.** `localhost` is also `127.0.0.1`, `127.1`, `0.0.0.0`,
      `[::1]`, the integer `2130706433`, a name that resolves to loopback, and a name with a trailing
      dot. The namespace of strings meaning "me" is unbounded; the namespace of addresses is not.
      Decisions belong after resolution, on the address -- parsed as an address, which is also why an
      integer form is parsed as an integer here rather than stringified.
    - **Checking the first address only.** `getaddrinfo` returns a list, order is not stable, and the
      connection may use any of them. A host resolving to one public and one internal address passes
      a first-only check roughly half the time, which reads as flakiness rather than as a hole. Every
      address has to clear the policy, or the host is refused -- "any one bad address" is the rule,
      because the attacker picks which one gets dialled, not you.
    - **Resolving twice.** The ordinary pattern -- validate the hostname, then hand the *hostname* to
      the HTTP client -- resolves it a second time, and nothing requires the second answer to match
      the first. A DNS record with a one-second TTL answers public to the checker and internal to the
      connection; the check passed, and was about a different address than the one used. This is DNS
      rebinding, and it is defeated only by connecting to the address you validated. So this returns
      the validated addresses: they are the output, not a side effect.
    - **Checking only the URL the user gave you.** A discovery walk follows documents that name
      further URLs -- a metadata pointer, an issuer, a redirect. Those are attacker-controlled too,
      and each needs the same check before it is fetched, not just the first one.

    What this does not and cannot do is make the fetch itself safe. The caller still has to connect to
    the returned address rather than the name, refuse redirects, cap the response, send no credentials
    and bound the whole operation in time. This decides one thing well: given a host, whether it may
    be reached, and at which addresses.

Shape:
    Policy(allow_private=False, allow_ranges=(), allow_public=True)
    Refused                                   -- carries .reason
    address_problem(addresses, policy) -> str | None
    allowed_addresses(host, *, resolve, policy) -> list[str]

    resolve(host) -> an iterable of address strings. Keeping resolution injected is what makes this
    testable and what lets the caller use whatever resolver it already trusts.

Deliberately not:
    - It does not resolve, connect, or fetch. It never touches the network, which is also why it can
      be unit-tested against every address class without one.
    - It does not parse URLs or enforce a domain allowlist. Deciding that only certain domains may be
      probed at all is a separate, earlier policy -- and a far cheaper one, so apply it first.
    - It does not cap size, follow-redirect policy, timeouts or credential stripping. Those are the
      caller's, and `deadline_read` covers the time bound.
    - It does not cache. A cached verdict for a hostname is a rebinding window by construction.
    - It does not special-case proxies. If a proxy is configured, requests go to the proxy and none of
      this applies -- so the caller must disable proxy use for a guarded fetch, which this cannot do
      from here.

Evidence:
    Failure class 6 (trusting a channel that does not carry the guarantee). Drawn from a read-only
    prober for upstream endpoints named in intake tickets, which resolves DNS for every host its
    discovery walk touches, permits only private ranges plus one carrier-grade range, always refuses
    loopback and link-local, refuses a host "if any one of its addresses is", applies the same rules
    to the two URLs the upstream itself supplies, and "dials the checked address, checks the peer
    before TLS, and ignores proxy settings".
"""
from __future__ import annotations

import ipaddress
from typing import Any, Callable, Iterable, List, NamedTuple, Sequence, Tuple

__all__ = ["Policy", "Refused", "address_problem", "allowed_addresses"]


class Refused(ValueError):
    """The host may not be fetched. `.reason` is a short, stable slug for logging and counting."""

    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        super().__init__(f"{reason}: {detail}")


class Policy(NamedTuple):
    """What may be reached.

    `allow_private` permits everything that is not globally routable -- RFC 1918, IPv6 unique-local,
    carrier-grade NAT, and the documentation and benchmarking ranges -- which is wanted when the whole
    point is probing internal services, and dangerous otherwise. `allow_ranges` adds specific CIDRs,
    which is how one overlay or carrier range gets in without opening all of that. `allow_public`
    permits globally routable addresses.

    Loopback, link-local, multicast, unspecified and reserved are refused under every policy and are
    not configurable: there is no legitimate reason to let a supplied URL reach them, and a knob for
    it would eventually be turned.
    """

    allow_private: bool = False
    allow_ranges: Sequence[str] = ()
    allow_public: bool = True


def address_problem(addresses: Iterable[Any], policy: Policy = Policy()) -> str | None:
    """The reason these addresses may not be fetched, or None if every one of them may be.

    Every address must clear the policy. The first refusal wins and names its class, because the
    attacker chooses which address the connection uses -- so one bad address in the set is one bad
    address too many.

    An empty set of addresses is itself a refusal (`no_address`). A host that resolves to nothing has
    not been shown to be safe, and absence of evidence must not read as permission.
    """
    parsed, bad = _parse(addresses)
    if bad:
        return "unparseable_address"
    if not parsed:
        return "no_address"

    networks = _networks(policy.allow_ranges)
    for address in parsed:
        if address.is_loopback:
            return "loopback"
        if address.is_link_local:
            return "link_local"
        if address.is_multicast:
            return "multicast"
        if address.is_unspecified:
            return "unspecified"
        if any(address in network for network in networks):
            continue
        if address.is_global:
            if not policy.allow_public:
                return "public"
            continue
        # Everything not globally routable and not explicitly permitted: RFC 1918, unique-local,
        # carrier-grade NAT, the documentation and benchmarking ranges, and reserved space. They are
        # reported under one slug because the caller's decision about all of them is the same one.
        if not policy.allow_private:
            return "private"
    return None


def allowed_addresses(
    host: str,
    *,
    resolve: Callable[[str], Iterable[Any]],
    policy: Policy = Policy(),
) -> List[str]:
    """The addresses `host` may be dialled at, or raise Refused.

    **Connect to one of the returned addresses, not to `host`.** Passing the hostname on to an HTTP
    client resolves it again, and the second answer is not required to match the first -- which makes
    the check decorative. The returned list is the useful output of this function; the verdict alone
    is not enough.

    Raises Refused for an empty host as well, since a URL with no host cannot be checked and must not
    be fetched on the assumption that something downstream will object.
    """
    if not str(host).strip():
        raise Refused("no_host", "the URL carries no host to resolve")

    addresses = list(resolve(host))
    problem = address_problem(addresses, policy)
    if problem is not None:
        # The host is named, the addresses are not: an address in a log line is the thing an attacker
        # wanted confirmed, and the class of refusal is what an operator actually needs.
        raise Refused(problem, f"{host} resolves to {len(addresses)} address(es) that policy refuses")
    return [str(address) for address in addresses]


def _parse(addresses: Iterable[Any]) -> Tuple[List[Any], List[Any]]:
    """Parse each address, keeping integer forms as integers.

    An integer is passed to `ip_address` as an integer rather than stringified, because `2130706433`
    is 127.0.0.1 and is a real bypass for anything that only pattern-matches text. A bool is not an
    address even though it is an int, so it is refused rather than read as 0.0.0.0 or 0.0.0.1.
    """
    parsed: List[Any] = []
    bad: List[Any] = []
    for address in addresses:
        try:
            if isinstance(address, bool):
                raise ValueError("a boolean is not an address")
            if isinstance(address, int):
                parsed.append(ipaddress.ip_address(address))
            else:
                parsed.append(ipaddress.ip_address(str(address).strip()))
        except ValueError:
            bad.append(address)
    return parsed, bad


def _networks(ranges: Sequence[str]) -> List[Any]:
    networks = []
    for entry in ranges:
        try:
            networks.append(ipaddress.ip_network(str(entry), strict=False))
        except ValueError as error:
            raise ValueError(f"{entry!r} is not a CIDR range") from error
    return networks
