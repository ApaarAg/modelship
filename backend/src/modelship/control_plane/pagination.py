"""Reusable pagination, sorting, and bounded list response contracts."""

from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SortOrder = Literal["asc", "desc"]


class PaginationMeta(BaseModel):
    """Consistent pagination envelope metadata across all list endpoints."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
    total: int = Field(ge=0)
    has_more: bool


class PaginatedResponse[T](BaseModel):
    """Generic paginated HTTP response wrapper."""

    model_config = ConfigDict(extra="forbid")

    items: list[T]
    pagination: PaginationMeta


class PaginationParams(BaseModel):
    """Bounded query pagination defaults enforcing non-negative bounds."""

    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=20, ge=1, le=200)
    offset: int = Field(default=0, ge=0)
    sort_by: str | None = None
    sort_order: SortOrder = "desc"


def build_paginated_response[T](
    items: Sequence[T],
    *,
    limit: int,
    offset: int,
    total: int,
) -> PaginatedResponse[T]:
    """Build a ``PaginatedResponse`` from already sliced items and exact total count."""
    safe_total = max(0, int(total))
    has_more = (offset + len(items)) < safe_total
    return PaginatedResponse[T](
        items=list(items),
        pagination=PaginationMeta(
            limit=limit,
            offset=offset,
            total=safe_total,
            has_more=has_more,
        ),
    )


def paginate_sequence[T](
    records: Sequence[T],
    *,
    limit: int = 20,
    offset: int = 0,
    key: Callable[[T], Any] | None = None,
    descending: bool = True,
) -> PaginatedResponse[T]:
    """Deterministically sort and slice an in-memory sequence with total count."""
    ordered = list(records)
    if key is not None:
        ordered.sort(key=key, reverse=descending)
    sliced = ordered[offset : offset + limit]
    return build_paginated_response(
        sliced,
        limit=limit,
        offset=offset,
        total=len(ordered),
    )
