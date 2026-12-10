"""Typed service errors shared by the UI and REST layers."""
from __future__ import annotations


class ServiceError(RuntimeError):
    """Base class for an expected, user-facing failure."""

    status_code = 400


class ValidationError(ServiceError):
    status_code = 400


class NotFoundError(ServiceError):
    status_code = 404


class ConflictError(ServiceError):
    status_code = 409
