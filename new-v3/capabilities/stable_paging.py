"""Capability: collect every page of ONE answer, or fail -- never stitch two snapshots together.

Design problem:
    A paged read is several requests against a source that is still being written. Between page 2
    and page 3 the source can be replaced: a sync run finishes, a capture is rebuilt, a row is
    deleted. Concatenating the pages then produces a result that never existed at any instant --
    missing the rows that shifted earlier, or carrying rows twice -- and nothing about it looks
    wrong. It is a clean answer with a torn middle, and no downstream check can detect the tear,
    because every page was individually valid.

    Almost every paged source already offers a per-answer version token: an ETag, a snapshot id, a
    capture timestamp, a monotonic sequence number. This capability makes that token the thing that
    holds the pages together. Every page of one answer must carry the same token; a changed token
    abandons the partial read and starts again from the first page; and both the restarts and the
    page count are bounded, so a source that changes on every read fails loudly instead of looping.

    It also refuses a cursor that does not advance. A `next` that repeats or points backwards is the
    other way a paged read becomes an endless one, and it is indistinguishable from progress until
    the process is killed.

Shape:
    Page(items, version, next_page)
        -- what the caller's fetch returns for one page. next_page is None on the last page.
    collect_pages(fetch, *, first_page=1, max_pages=50, max_restarts=2) -> Collected | None
    Collected(items, version, pages_read, restarts)

    fetch(page_number) -> Page, or None to say the whole answer does not exist. None is only
    accepted for the first page; None for a later page is a tear, not an absence.

Deliberately not:
    - It performs no I/O, parses no body, and does not know what the version token is called. The
      caller's fetch owns the transport and the field names; this owns only the stitching rule.
    - It does not resume a torn read. The partial pages are discarded, not repaired: a mixture of
      two snapshots has no valid interpretation, so there is nothing to salvage.
    - It does not treat an absent answer as an empty one. fetch returning None gives None back, so
      "no such thing" stays distinguishable from "a thing with no rows" -- the caller tests `is None`.
    - It does not sort, de-duplicate or validate items. Page order is the source's and is preserved.
    - It does not accept a page without a version token. Refusing is the whole point: a read that
      cannot be pinned is a read with no guarantee, and silently degrading to concatenation is the
      failure this exists to prevent.

Evidence:
    Failure class 1 (a silent, clean-looking wrong result) and class 5 (asserting more than you
    know). Drawn from a read client for a background-synced identity cache, where group membership
    and asset-approver lists are paged and the sync can replace an answer between two page reads.
    That client pins every page to one ETag, restarts at page 1 when it changes, and gives up after
    a bounded number of restarts rather than returning a stitched list.
"""
from __future__ import annotations

from typing import Any, Callable, List, NamedTuple, Optional, Sequence

__all__ = ["Page", "Collected", "PagingError", "collect_pages"]


class Page(NamedTuple):
    """One page as the caller's fetch reports it.

    version is the source's per-answer token. It must be present and not None, and it must compare
    equal across the pages of one answer -- that comparison is the only thing holding the pages
    together.
    """

    items: Sequence[Any]
    version: Any
    next_page: Optional[int] = None


class Collected(NamedTuple):
    """Every item of one coherent answer, with the token that proves they belong together."""

    items: List[Any]
    version: Any
    pages_read: int
    restarts: int


class PagingError(ValueError):
    """The pages could not be collected into one coherent answer.

    A ValueError subclass so a caller that only handles ValueError still fails closed, and the
    caller -- not this capability -- decides that a bad answer means exit 2.
    """


def collect_pages(
    fetch: Callable[[int], Optional[Page]],
    *,
    first_page: int = 1,
    max_pages: int = 50,
    max_restarts: int = 2,
) -> Optional[Collected]:
    """Read pages through `fetch` until the answer ends, and return it only if it never changed.

    `max_restarts` is the number of times the read may start over after the version token changes,
    so the read makes at most `max_restarts + 1` attempts. Each attempt may read at most
    `max_pages` pages.

    Returns None when `fetch(first_page)` returns None -- the answer does not exist. Raises
    PagingError when the answer exists but cannot be collected coherently: a page without a version
    token, a later page reported absent, a cursor that does not advance, more than `max_pages`
    pages, or a version token that changed on every attempt.
    """
    if max_pages < 1:
        raise ValueError(f"max_pages must be at least 1, got {max_pages}")
    if max_restarts < 0:
        raise ValueError(f"max_restarts must not be negative, got {max_restarts}")

    for restarts in range(max_restarts + 1):
        items: List[Any] = []
        version: Any = None
        page = first_page
        pages_read = 0

        # The only way out of this loop other than a return or a raise is a version change, so
        # falling out of it means the read was torn and the next attempt starts over.
        while True:
            if pages_read >= max_pages:
                raise PagingError(
                    f"answer did not end within {max_pages} pages; refusing to keep reading"
                )
            fetched = fetch(page)
            pages_read += 1

            if fetched is None:
                if pages_read == 1:
                    # The answer itself does not exist. Not an error, and not an empty answer.
                    return None
                raise PagingError(
                    f"page {page} of {pages_read} reported absent mid-read; the answer was "
                    "removed while it was being read"
                )
            if fetched.version is None:
                raise PagingError(
                    f"page {page} carries no version token; the pages of this answer cannot be "
                    "pinned to one snapshot"
                )

            if pages_read == 1:
                version = fetched.version
            elif fetched.version != version:
                # The source replaced the answer underneath this read. Everything gathered so far
                # belongs to a snapshot that no longer exists, so it is dropped, not merged.
                break

            items.extend(fetched.items)

            following = fetched.next_page
            if following is None:
                return Collected(
                    items=items, version=version, pages_read=pages_read, restarts=restarts
                )
            # bool is an int subclass; True would otherwise pass as page 1 and read forever.
            if not isinstance(following, int) or isinstance(following, bool):
                raise PagingError(
                    f"next page after {page} is not an integer cursor: {following!r}"
                )
            if following <= page:
                raise PagingError(
                    f"next page after {page} does not move forward: {following}"
                )
            page = following

    raise PagingError(
        f"the answer changed during each of {max_restarts + 1} attempts; it is being rewritten "
        "faster than it can be read"
    )
