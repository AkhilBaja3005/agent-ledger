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
