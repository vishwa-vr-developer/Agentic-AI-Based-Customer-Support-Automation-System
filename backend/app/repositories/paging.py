"""Offset pagination with a total count."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session


def ordering(newest_first: bool, *columns: Any) -> list[Any]:
    """The same direction for every column; the last one makes the order stable."""
    return [c.desc() if newest_first else c.asc() for c in columns]


def paginate(
    session: Session, query: Select, order_by: Sequence[Any], *, page: int, page_size: int
) -> tuple[list[Any], int]:
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(query.order_by(*order_by).offset((page - 1) * page_size).limit(page_size))
    return list(rows.unique()), total
