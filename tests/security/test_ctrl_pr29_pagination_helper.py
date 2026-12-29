"""Regression test for PR #29: Page pagination metadata helpers preserve JSON shape."""

import pytest
from app.schemas.common import Page, build_page_meta


def test_page_helpers_and_serialization_backwards_compatibility() -> None:
    empty = Page[int](items=[], total=0, limit=10, offset=0)
    assert set(empty.model_dump().keys()) == {"items", "total", "limit", "offset"}
    assert empty.has_more is False
    assert empty.next_offset is None

    first = Page[int](items=[1, 2, 3], total=10, limit=3, offset=0)
    assert first.has_more is True
    assert first.next_offset == 3
    assert set(first.model_dump().keys()) == {"items", "total", "limit", "offset"}

    exact_end = Page[int](items=[4, 5, 6], total=6, limit=3, offset=3)
    assert exact_end.has_more is False
    assert exact_end.next_offset is None

    partial_end = Page[int](items=[4, 5], total=5, limit=3, offset=3)
    assert partial_end.has_more is False
    assert partial_end.next_offset is None

    zero_items_nonzero_total = Page[int](items=[], total=5, limit=0, offset=0)
    assert zero_items_nonzero_total.has_more is True
    assert zero_items_nonzero_total.next_offset is None

    meta = build_page_meta(total=10, limit=4, offset=4, item_count=4)
    assert meta == {
        "total": 10,
        "limit": 4,
        "offset": 4,
        "has_more": True,
        "next_offset": 8,
    }

    with pytest.raises(ValueError):
        build_page_meta(total=-1, limit=10, offset=0, item_count=0)
