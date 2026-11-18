"""Turn a DB-API row into a plain dict, safely on both engines.

``open_connection`` hands out a ``RealDictCursor``, so a PostgreSQL row already
is a mapping and ``row["col"]`` is how it is read. The older twins built their
dicts with ``dict(zip(description, row))``, which is correct for SQLite's tuple
rows and *silently wrong* for a mapping: iterating a mapping yields its keys, so
the zip pairs each column name with the name of the column in that position -
``{"id": "id", "phone": "phone", ...}``. The result is a row-shaped object full
of strings nobody meant, which then fails far from its cause (``int("id")``) or,
worse, is served as data.

Hence one door. A caller hands in the cursor's description and the row and gets
a plain dict either way.

The description argument is unused when the row is already a mapping, but it is
required rather than optional so a future tuple-row caller cannot forget it and
silently get ``{}``.
"""

from __future__ import annotations

from typing import Any, Mapping


def row_to_dict(description: Any, row: Any) -> dict[str, Any]:
    """The row as a plain ``dict``, named by the cursor's columns.

    A mapping row is copied as-is - it is already what the caller wants, and
    copying keeps the caller free to mutate the result (the twins do: they
    convert timestamps to ISO strings in place).
    """
    if isinstance(row, Mapping):
        return dict(row)
    return dict(zip((col[0] for col in description), row, strict=True))
