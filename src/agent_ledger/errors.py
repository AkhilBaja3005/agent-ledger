"""Error types shared by core, CLI and MCP. Each carries a stable `code`."""


class LedgerError(Exception):
    code = "error"

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        if code:
            self.code = code


class NotInitialized(LedgerError):
    code = "not_initialized"


class AlreadyInitialized(LedgerError):
    code = "already_initialized"


class NotMember(LedgerError):
    code = "not_member"


class PermissionDenied(LedgerError):
    code = "permission_denied"


class NotFound(LedgerError):
    code = "not_found"


class InvalidInvite(LedgerError):
    """Generic on purpose: forged and unknown codes are indistinguishable."""
    code = "invalid_invite"
    GENERIC = "Invalid or expired invite."

    def __init__(self, message: str | None = None):
        super().__init__(message or self.GENERIC)


class HandleTaken(LedgerError):
    code = "handle_taken"


# ---- core errors (lead) ----
class Abort(LedgerError):
    """Raised inside a transaction to stop without writing."""
    code = "abort"

    def __init__(self, reason: str = ""):
        super().__init__(reason)
        self.reason = reason


class LedgerBusyError(LedgerError):
    """Push kept being rejected after max retries."""
    code = "busy"


class BackendError(LedgerError):
    code = "backend_error"


NotFoundError = NotFound


class ClaimLost(LedgerError):
    code = "claim_lost"

    def __init__(self, task: str, owner: str):
        super().__init__(f"claim lost: {task} is held by {owner}; pick another task")
        self.task, self.owner = task, owner


class AuthorityError(LedgerError):
    """Actor tried to act for someone else or outside its scope."""
    code = "authority"


class StaleStateError(LedgerError):
    """Caller acted on state that changed; re-read and decide again."""
    code = "stale"


class InvalidStateError(LedgerError):
    code = "invalid_state"


class CorruptRecordError(LedgerError):
    """A ledger file is not valid JSON. Single reads fail loudly; list reads skip it with a warning."""
    code = "corrupt_record"


class LedgerTooNew(LedgerError):
    """The ledger was written by a newer agent-ledger than this one. Never guess: refuse."""
    code = "ledger_too_new"


class LedgerOutdated(LedgerError):
    """The ledger format is older than this agent-ledger expects; the lead must run `migrate`."""
    code = "ledger_outdated"
