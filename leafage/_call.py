from copy import deepcopy

from . import _abi_cache, _client
from ._call_builder import ADDR_ZERO, MULTICALL_CHUNCK_SIZE, chunked, is_hexstr, parse_method_signature
from ._errors import (
    ContractCallInvalidInputError,
    ContractExecutionError,
    ContractResultDecodeError,
)


__all__ = ['Call', 'MultiCall']


class Call:
    """Validated call description. Construction never makes an RPC request."""

    def __init__(self, contract: str, method: str, args: list = None, *, from_addr=None):
        if not is_hexstr(contract, bytes_len=20):
            raise ContractCallInvalidInputError(f'Invalid contract {contract!r}')
        from_addr = ADDR_ZERO if from_addr is None else from_addr
        if not is_hexstr(from_addr, bytes_len=20):
            raise ContractCallInvalidInputError(f'Invalid from_addr {from_addr!r}')

        try:
            method_signature = parse_method_signature(method)
            if not method_signature.valid_func_name:
                raise ValueError('invalid function name')
        except Exception as exc:
            raise ContractCallInvalidInputError(f'Invalid method {method!r}') from exc

        args = [] if args is None else args
        try:
            payload_bytes = _abi_cache.encode(method_signature, args)
        except Exception as exc:
            raise ContractCallInvalidInputError(f'Invalid args {args!r} for {method}') from exc

        self._method_signature = method_signature
        # Store encoded arguments so later mutations of args cannot change this call.
        self._call_payload = {
            'from': from_addr,
            'to': contract,
            'input': f'0x{method_signature.selector_hex}{payload_bytes.hex()}',
        }


class MultiCall:
    def __init__(self, evm, calls):
        self._evm = evm
        self._calls = list(calls)

    def __call__(self, *, raise_on_error=True):
        """Execute independent calls in order, in batches of at most 20.

        With raise_on_error=False, per-call execution and decoding errors return None.
        Input, transport and service errors always raise.
        """
        calls = self._calls
        for index, call in enumerate(calls):
            if not isinstance(call, Call):
                raise ContractCallInvalidInputError(f'calls[{index}] must be a Call')

        block_context = self._evm._get_block_context()
        block_overrides = deepcopy(self._evm.get_block_overrides())
        state_overrides = deepcopy(self._evm.get_state_overrides())
        values = []
        for batch in chunked(calls, MULTICALL_CHUNCK_SIZE):
            response = _client.contract_multicall(
                chain_id=self._evm._chain_id,
                block_context=dict(block_context),
                block_overrides=block_overrides,
                state_overrides=state_overrides,
                early_fail=raise_on_error,
                use_parallel=True,
                disable_cache=False,
                call_list=[dict(call._call_payload) for call in batch],
            )
            result_stats = response['stats']
            results = response['results']
            block_id = result_stats['block_hash']

            # Resolve latest using the first response, then pin all remaining chunks.
            if block_context['block_id'] == 'latest':
                block_context = {'type': 'Equals', 'block_id': block_id}

            for call, result in zip(batch, results):
                try:
                    value = self._decode_result(call, result, block_id)
                except (ContractExecutionError, ContractResultDecodeError) as exc:
                    exc.call_index = len(values)
                    exc.call_payload = dict(call._call_payload)
                    if raise_on_error:
                        raise
                    value = None
                values.append(value)
        return values

    def _decode_result(self, call, result, block_id):
        method_signature = call._method_signature
        if result['code'] != 0:
            raise ContractExecutionError(
                code=result['code'], msg=result['err'], chain_id=self._evm._chain_id,
                block_id=block_id, method=str(method_signature), call_payload=dict(call._call_payload),
            )
        raw_bytes = bytes.fromhex(result['result'].removeprefix('0x'))
        try:
            values = _abi_cache.decode(method_signature, raw_bytes)
        except Exception as exc:
            raise ContractResultDecodeError(
                method=str(method_signature), output_abi=list(method_signature.output_abi), raw_hex=raw_bytes.hex(),
                chain_id=self._evm._chain_id, block_id=block_id,
            ) from exc
        return values[0] if len(values) == 1 else values
