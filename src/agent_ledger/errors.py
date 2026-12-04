"""Error types. Messages must never leak secrets."""


class LedgerError(Exception):
    """Base class."""


class Abort(LedgerError):
    """Raised inside a transaction to stop without writing."""


class LedgerBusyError(LedgerError):
    """Push kept being rejected after max retries."""


class NotFoundError(LedgerError):
    pass


class ClaimLost(LedgerError):
    def __init__(self, task: str, owner: str):
        super().__init__(f"claim lost: {task} is held by {owner}; pick another task")
        self.task, self.owner = task, owner


class AuthorityError(LedgerError):
    """Actor tried to act for someone else or outside its scope."""


class StaleStateError(LedgerError):
    """Caller acted on state that changed; re-read and decide again."""


class InvalidStateError(LedgerError):
    pass
