"""Data access. The only place business operations build database queries.

Repositories take an open session (the caller owns the transaction) and never commit.
``customer_id`` arguments restrict a query to one owner; ``None`` means unrestricted and
must only come from ``app.core.authorization.customer_scope``.
"""
