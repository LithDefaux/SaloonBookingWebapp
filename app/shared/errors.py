"""Shared errors."""


class FormError(Exception):
    """A problem with submitted data, worded for the person who submitted it."""


class NotFoundError(Exception):
    """Shown as 404."""
