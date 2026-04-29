__all__ = [
    'LeafageError',
    'BlockNotFoundError',
    'ContractCallError',
    'ContractCallInvalidInputError',
    'ContractExecutionError',
    'ContractCallServiceError',
]


class LeafageError(Exception):
    """Base class for all leafage SDK errors."""
    pass


class BlockNotFoundError(LeafageError):
    def __init__(self, chain_id, block_id):
        super().__init__(chain_id, block_id)
        self.chain_id = chain_id
        self.block_id = block_id

    def __str__(self):
        return f'block {self.block_id!r} not found on chain {self.chain_id!r}'


class ContractCallError(LeafageError):
    pass


class ContractCallInvalidInputError(ContractCallError):
    pass


class ContractExecutionError(ContractCallError):
    """Sub-call EVM execution failed (revert, err_code != 0). Not retryable."""

    def __init__(self, code, msg, chain_id, block_id, method, call_payload):
        super().__init__(code, msg, chain_id, block_id, method, call_payload)
        self.code = code
        self.msg = msg
        self.chain_id = chain_id
        self.block_id = block_id
        self.method = method
        self.call_payload = call_payload

    def __str__(self):
        return f'EVM call failed: [{self.code}] {self.msg!r} for {self.method} @ {self.chain_id} {self.block_id} {self.call_payload}'


class ContractCallServiceError(ContractCallError):
    """Node / network error (RPC unavailable, transport failure). Retryable."""
    pass
