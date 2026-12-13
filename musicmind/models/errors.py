"""Errors that entry points can present to callers."""


class InvalidInput(ValueError):
    """The operation received invalid input."""


class NotFound(LookupError):
    """A requested item was unavailable."""


class IntegrationUnavailable(RuntimeError):
    """The application could not use an external dependency."""


class PlaylistScanFailed(IntegrationUnavailable):
    """Plex did not accept the scan request."""
