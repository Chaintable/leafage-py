from ._call_builder import ContractCallBuilder
from .client import leafage_client
from .error import BlockNotFoundError


__all__ = ['ChainState']


class ChainState:
    def __init__(self, chain_id, block_id):
        self._chain_id = chain_id
        self._block_id = block_id

        self._block_overrides: dict | None = None
        self._state_overrides: dict | None = None

    def _get_block_context(self):
        return {'type': 'Equals', 'block_id': self._block_id}

    def get_address_balance(self, addr):
        block_context = self._get_block_context()
        hex_string = leafage_client.get_address_balance(self._chain_id, block_context, addr)
        return int(hex_string, 16)

    def get_address_code(self, addr):
        block_context = self._get_block_context()
        hex_string = leafage_client.get_address_code(self._chain_id, block_context, addr)
        return hex_string

    def get_storage_at(self, addr, slot):
        block_context = self._get_block_context()
        hex_string = leafage_client.get_storage_at(self._chain_id, block_context, addr, slot)
        return hex_string

    @classmethod
    def get_address_nonce(cls, chain_id, addr):
        block_context = {'type': 'Equals',
                         'block_id': 'latest'}
        nonce_hex = leafage_client.get_address_nonce(chain_id, block_context, addr)
        return int(nonce_hex, 16)

    @classmethod
    def get_block_by_id(cls, chain_id, block_id):
        block = leafage_client.get_block_by_id(chain_id, block_id)
        if not block:
            raise BlockNotFoundError(chain_id, block_id)
        return block

    @classmethod
    def get_block_by_height(cls, chain_id, block_height):
        block = leafage_client.get_block_by_height(chain_id, block_height)
        if not block:
            raise BlockNotFoundError(chain_id, block_height)
        return block

    @classmethod
    def get_latest_block(cls, chain_id):
        block = leafage_client.get_block_latest(chain_id)
        if not block:
            raise BlockNotFoundError(chain_id, 'latest')
        return block

    @classmethod
    def check_block_is_valid(cls, chain_id, block_id) -> bool:
        return leafage_client.check_block_is_valid(chain_id, block_id)

    def contract(self, *contracts: str):
        return ContractCallBuilder(self).contract(*contracts)

    def call(self, contract: str, method: str, payload: list, from_addr=None):
        builder = self.contract(contract).method(method).payload(payload)
        if from_addr is not None:
            builder = builder.from_addr(from_addr)
        return_value, = builder.values()
        return return_value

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