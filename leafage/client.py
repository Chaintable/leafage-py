from datetime import datetime, UTC

from web3 import Web3
from hexbytes import HexBytes

from .endpoints import W3_DICT


__all__ = ['LeafageClient', 'leafage_client']


def _headers() -> dict:
    return {
        'x-load-deadline': str(int(datetime.now(UTC).timestamp()) + 10),
        'x-load-priority': 'low',
        'x-load-retries': '0',
    }


class LeafageClient:
    def _request(self, chain_id: str, method: str, params: list):
        rpc_response = W3_DICT[chain_id].provider.make_request(
            method=method,
            params=params,
            headers=_headers(),
        )
        if 'error' in rpc_response:
            raise Exception(rpc_response['error'])
        return rpc_response['result']

    def contract_multicall(
            self,
            chain_id,
            block_context: dict,
            call_list: list,
            block_overrides: dict = None,
            state_overrides: dict = None,
            early_fail=False,
            use_parallel=True,
            disable_cache=False,
    ):
        """
        block_context: {"type": "Contains" | "Equals", "block_id": "..."}
            "Contains" requires block_id <= latest and non-fork; returns the latest matching, raises otherwise.
        call_list: list of {from, to, input}
        """
        # check call_list
        for call in call_list:
            if 'from' in call.keys():
                call['from'] = Web3.to_checksum_address(call['from'])
            if 'to' in call.keys():
                call['to'] = Web3.to_checksum_address(call['to'])
            assert {'to', 'input'}.issubset(call.keys())

        # check state_overrides: address => override
        if state_overrides:
            for address, override in state_overrides.items():
                assert override and isinstance(override, dict)
                assert ({'balance', 'nonce', 'code', 'state', 'stateDiff', 'movePrecompileToAddress'}
                        .issuperset(override.keys()))
        # check block_overrides
        if block_overrides:
            assert isinstance(block_overrides, dict)
            assert ({'number', 'prevRandao', 'time', 'gasLimit', 'feeRecipient', 'withdrawals', 'baseFeePerGas', 'blobBaseFee'}
                    .issuperset(block_overrides.keys()))

        return self._request(
            chain_id,
            method='contractMultiCall',  # noqa
            params=[
                call_list,        # []TransactionArgs
                block_context,
                block_overrides,  # BlockOverrides
                state_overrides,  # StateOverrides
                early_fail,       # early return `fail` on any error
                use_parallel,     # use_parallel
                disable_cache,    # disable_cache
            ],
        )

    def check_block_is_valid(self, chain_id, block_id) -> bool:
        return self._request(chain_id, method='blockIsValid', params=[block_id])  # noqa

    def get_block_latest(self, chain_id) -> dict:
        return self._request(chain_id, method='getLatestBlock', params=[])  # noqa

    def get_block_by_id(self, chain_id, block_id) -> dict:
        return self._request(chain_id, method='getBlockById', params=[block_id])  # noqa

    def get_block_by_height(self, chain_id, block_height) -> dict:
        return self._request(chain_id, method='getBlockByHeight', params=[block_height])  # noqa

    def get_address_balance(self, chain_id, block_context, addr) -> str:
        return self._request(
            chain_id,
            method='getAddressBalance',  # noqa
            params=[Web3.to_checksum_address(addr), block_context],
        )

    def get_address_nonce(self, chain_id, block_context, addr) -> str:
        return self._request(
            chain_id,
            method='getAddressNonce',  # noqa
            params=[Web3.to_checksum_address(addr), block_context],
        )

    def get_address_code(self, chain_id, block_context, addr) -> str:
        return self._request(
            chain_id,
            method='getAddressCode',  # noqa
            params=[Web3.to_checksum_address(addr), block_context],
        )

    def get_storage_at(self, chain_id, block_context, addr, slot) -> str:
        return self._request(
            chain_id,
            method='getStorageAt',  # noqa
            params=[Web3.to_checksum_address(addr), HexBytes(slot).to_0x_hex(), block_context],
        )


leafage_client = LeafageClient()
