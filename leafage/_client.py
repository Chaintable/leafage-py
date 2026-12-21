import functools
import time
from datetime import datetime, UTC

from hexbytes import HexBytes

from ._abi_cache import checksum_address
from ._endpoints import W3_DICT
from ._errors import BlockNotFoundError, ContractCallServiceError


def _retry_on_service_error(attempts=3, base_delay=0.5, backoff=2.0, max_delay=8.0):
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(1, attempts + 1):
                try:
                    return func(*args, **kwargs)
                except ContractCallServiceError:
                    if attempt >= attempts:
                        raise
                    delay = min(base_delay * (backoff ** (attempt - 1)), max_delay)
                    time.sleep(delay)

        return wrapper

    return decorator


def _headers(retries: int = 0) -> dict:
    return {
        'x-load-deadline': str(int(datetime.now(UTC).timestamp()) + 10),  # timeout 10s
        'x-load-priority': 'medium',  # high, medium, low
        'x-load-retries': str(max(0, retries)),
    }


# @_retry_on_service_error()  # safe sleep not ready
def _request(chain_id: str, method: str, params: list):
    _make_request = W3_DICT[chain_id].provider.make_request
    try:
        rpc_response = _make_request(
            method=method,
            params=params,
            headers=_headers(),  # noqa
        )
    except Exception as exc:
        raise ContractCallServiceError() from exc

    if 'error' in rpc_response:
        if rpc_response['error'].get('code') in (-39006, -39007):
            block_id_msg = rpc_response['error']['message']
            if isinstance(block_id_msg, str):
                block_id_msg = (block_id_msg
                                .removesuffix('is invalid')
                                .removeprefix('block id')  # block id 0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee is invalid
                                .removeprefix('block height')  # block height 9999999 is invalid
                                .strip())
            raise BlockNotFoundError(chain_id=chain_id, block_id=block_id_msg)
        else:
            raise ContractCallServiceError(rpc_response['error'])

    return rpc_response['result']


def contract_multicall(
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
    for call in call_list:
        if 'from' in call.keys():
            call['from'] = checksum_address(call['from'])
        if 'to' in call.keys():
            call['to'] = checksum_address(call['to'])
        assert {'to', 'input'}.issubset(call.keys())

    if state_overrides:
        for address, override in state_overrides.items():
            assert override and isinstance(override, dict)
            assert ({'balance', 'nonce', 'code', 'state', 'stateDiff', 'movePrecompileToAddress'}
                    .issuperset(override.keys()))
    if block_overrides:
        assert isinstance(block_overrides, dict)
        assert ({'number', 'prevRandao', 'time', 'gasLimit', 'feeRecipient', 'withdrawals', 'baseFeePerGas', 'blobBaseFee'}
                .issuperset(block_overrides.keys()))

    return _request(
        chain_id,
        method='contractMultiCall',  # noqa
        params=[
            call_list,  # []TransactionArgs
            block_context,
            block_overrides,  # BlockOverrides
            state_overrides,  # StateOverrides
            early_fail,  # early return `fail` on any error
            use_parallel,  # use_parallel
            disable_cache,  # disable_cache
        ],
    )


def check_block_is_valid(chain_id, block_id) -> bool:
    return _request(chain_id, method='blockIsValid', params=[block_id])  # noqa


def get_block_latest(chain_id) -> dict:
    return _request(chain_id, method='getLatestBlock', params=[])  # noqa


def get_block_by_id(chain_id, block_id) -> dict:
    return _request(chain_id, method='getBlockById', params=[block_id])  # noqa


def get_block_by_height(chain_id, block_height) -> dict:
    return _request(chain_id, method='getBlockByHeight', params=[block_height])  # noqa


def get_address_balance(chain_id, block_context, addr) -> str:
    return _request(
        chain_id,
        method='getAddressBalance',  # noqa
        params=[checksum_address(addr), block_context],
    )


def get_address_nonce(chain_id, block_context, addr) -> str:
    return _request(
        chain_id,
        method='getAddressNonce',  # noqa
        params=[checksum_address(addr), block_context],
    )


def get_address_code(chain_id, block_context, addr) -> str:
    return _request(
        chain_id,
        method='getAddressCode',  # noqa
        params=[checksum_address(addr), block_context],
    )


def get_storage_at(chain_id, block_context, addr, slot) -> str:
    return _request(
        chain_id,
        method='getStorageAt',  # noqa
        params=[checksum_address(addr), HexBytes(slot).to_0x_hex(), block_context],
    )
