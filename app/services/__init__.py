"""Shared application services.

UI handlers and REST endpoints both call these functions, so a rule is implemented
once. Services take a SQLModel ``Session`` and do not commit it themselves; the
caller's ``get_session()`` context manager owns the transaction. Raising a
``ServiceError`` (mapped to a clear HTTP status / UI notification by the callers)
never leaves a half-finished write because the surrounding context rolls back.
"""
from .errors import ConflictError, NotFoundError, ServiceError, ValidationError

__all__ = ["ServiceError", "NotFoundError", "ConflictError", "ValidationError"]
