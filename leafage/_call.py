import itertools
import re
from copy import deepcopy

import eth_abi
import eth_abi.grammar
import eth_utils

from . import _client
from ._errors import (
    ContractCallInvalidInputError,
    ContractExecutionError,
    ContractResultDecodeError,
)


__all__ = ['Call', 'MultiCall']


ADDR_ZERO = '0x0000000000000000000000000000000000000000'
MULTICALL_CHUNCK_SIZE = 20


class Call:
    """Validated call description. Construction never makes an RPC request."""

    def __init__(self, contract: str, method: str, args: list = None, *, from_addr=None):
        if not is_hexstr(contract, bytes_len=20):
            raise ContractCallInvalidInputError(f'Invalid contract {contract!r}')
        from_addr = ADDR_ZERO if from_addr is None else from_addr
        if not is_hexstr(from_addr, bytes_len=20):
            raise ContractCallInvalidInputError(f'Invalid from_addr {from_addr!r}')

        try:
            method_signature = _MethodSignature(method)
            if not re.fullmatch(r'[a-zA-Z_$][a-zA-Z0-9_$]*', method_signature.func_name):
                raise ValueError('invalid function name')
            selector_4bytes = eth_utils.keccak(text=method_signature.func_name + method_signature.input)[:4]
        except Exception as exc:
            raise ContractCallInvalidInputError(f'Invalid method {method!r}') from exc

        args = [] if args is None else args
        try:
            payload_bytes = eth_abi.encode(method_signature.input_abi, args)
        except Exception as exc:
            raise ContractCallInvalidInputError(f'Invalid args {args!r} for {method}') from exc

        self._method_signature = method_signature
        # Store encoded arguments so later mutations of args cannot change this call.
        self._call_payload = {
            'from': from_addr,
            'to': contract,
            'input': f'0x{selector_4bytes.hex()}{payload_bytes.hex()}',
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
            values = eth_abi.decode(method_signature.output_abi, raw_bytes)
        except Exception as exc:
            raise ContractResultDecodeError(
                method=str(method_signature), output_abi=method_signature.output_abi, raw_hex=raw_bytes.hex(),
                chain_id=self._evm._chain_id, block_id=block_id,
            ) from exc
        return values[0] if len(values) == 1 else values


class _MethodSignature:
    def __init__(self, signature: str):
        input_start = signature.index('(')
        input_end = self.index_end_paren(signature, input_start) + 1

        self._signature = signature
        self.func_name = signature[:input_start]
        self.input = signature[input_start:input_end]
        self.output = signature[input_end:]

        # input/output here is always a tuple form like "(uint256)" or "(uint256,address[])",
        # but eth_abi.decode/encode wants the components list ["uint256", ...] — strip the outer layer.
        self.input_abi = [comp.to_type_str() for comp in eth_abi.grammar.parse(self.input).components] if self.input != '()' else []
        self.output_abi = [comp.to_type_str() for comp in eth_abi.grammar.parse(self.output).components] if self.output != '()' else []

    def __str__(self):
        return self._signature

    @staticmethod
    def index_end_paren(string: str, start: int) -> int:
        depth = 0
        for idx in range(start, len(string)):
            char = string[idx]
            if char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
                if depth == 0:
                    return idx
        return -1


def chunked(iterable, size):
    if size < 1:
        raise ValueError(f'size should be >= 1, got {size}')
    it = iter(iterable)
    while True:
        chunk = tuple(itertools.islice(it, size))
        if not chunk:
            break
        yield chunk


def is_hexstr(s: str, bytes_len=None):
    if isinstance(bytes_len, int) and bytes_len > 0:
        hex_len = bytes_len * 2
        return isinstance(s, str) and bool(re.compile(rf'0x[\da-fA-F]{{{hex_len}}}').fullmatch(s))
    else:
        return isinstance(s, str) and bool(re.compile(r'0x[\da-fA-F]*').fullmatch(s))
