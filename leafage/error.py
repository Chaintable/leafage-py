__all__ = [
    'BlockNotFoundError',
    'ContractCallError',
    'ContractCallInvalidInputError',
    'ContractExecutionError',
    'ContractCallServiceError',
]


class BlockNotFoundError(Exception):
    pass


class ContractCallError(Exception):
    pass


class ContractCallInvalidInputError(ContractCallError):
    pass


class ContractExecutionError(ContractCallError):
    """Sub-call EVM execution failed (revert, err_code != 0). Not retryable."""

    def __init__(self, message, *, results=None, errors=None):
        super().__init__(message)
        self.results = results
        self.errors = errors


class ContractCallServiceError(ContractCallError):
    """Node / network error (RPC unavailable, transport failure). Retryable."""
    pass
