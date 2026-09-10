from . import _client
from ._call import Call, MultiCall
from ._call_builder import is_hexstr


__all__ = ['EVM']


class EVM:
    def __init__(self, chain_id, block_id='latest'):
        self._chain_id = chain_id
        self._block_id = block_id

        self._block_overrides: dict | None = None
        self._state_overrides: dict | None = None

    def _get_block_context(self):
        return {'type': 'Equals', 'block_id': self._block_id}

    def get_block_by_id(self, block_id):
        block = _client.get_block_by_id(self._chain_id, block_id)
        return block

    def get_block_by_height(self, block_height):
        block = _client.get_block_by_height(self._chain_id, block_height)
        return block

    def get_latest_block(self):
        block = _client.get_block_latest(self._chain_id)
        return block

    def block_exists(self) -> bool:
        return _client.check_block_is_valid(self._chain_id, self._block_id)

    def get_balance(self, addr):
        hex_string = _client.get_address_balance(self._chain_id, self._get_block_context(), addr)
        return int(hex_string, 16)

    def get_nonce(self, addr):
        hex_string = _client.get_address_nonce(self._chain_id, self._get_block_context(), addr)
        return int(hex_string, 16)

    def get_code(self, addr):
        value = _client.get_address_code(self._chain_id, self._get_block_context(), addr)
        return value.lower() if is_hexstr(value) else value

    def get_storage(self, addr, slot=0):
        if isinstance(slot, str) and is_hexstr(slot) and len(slot) > 2:
            slot = int(slot, 16)
        if type(slot) is not int or not 0 <= slot < 2 ** 256:
            raise ValueError('slot must be an integer or 0x-prefixed hex string in [0, 2**256)')
        value = _client.get_storage_at(self._chain_id, self._get_block_context(), addr, slot)
        return value.lower() if is_hexstr(value) else value

    def call(self, contract: str, method: str, payload: list = None, *, from_addr=None):
        call = Call(contract, method, payload, from_addr=from_addr)
        return_value, = self.call_many([call], raise_on_error=True)
        return return_value

    def call_many(self, calls, *, raise_on_error=True):
        return MultiCall(self, calls)(raise_on_error=raise_on_error)

    def get_block_overrides(self):
        return self._block_overrides

    def set_block_overrides(self, value: dict):
        # https://geth.ethereum.org/docs/interacting-with-geth/rpc/objects#block-overrides
        self._block_overrides = value

    def get_state_overrides(self):
        return self._state_overrides

    def set_state_overrides(self, value: dict):
        # https://geth.ethereum.org/docs/interacting-with-geth/rpc/objects#state-override-set
        self._state_overrides = value
