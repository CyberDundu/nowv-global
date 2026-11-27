"""Safe domain-neutral errors surfaced by messaging repository operations."""


class RepositoryRecordNotFoundError(RuntimeError):
    """The requested record is missing or the caller cannot act on it."""


class RepositoryInvalidInputError(RuntimeError):
    """The database rejected an action because its input was invalid."""
