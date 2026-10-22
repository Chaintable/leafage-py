import functools
import itertools
import re
from copy import deepcopy

import eth_abi.grammar
import eth_utils

from . import _abi_cache, _client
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


_FUNC_NAME = re.compile(r'[a-zA-Z_$][a-zA-Z0-9_$]*')

# Signatures longer than this are parsed every time rather than kept, and
# their calls skip the encode/decode caches: the caches bound their entry
# counts, and this bounds the type strings each entry holds.
_MAX_CACHED_SIGNATURE_LEN = 512


class _MethodSignature:
    """A parsed ``funcName(inputTypes)(outputTypes)`` method signature.

    Shared between calls (see parse_method_signature), so everything derivable
    from the string alone is computed here once: the ABI type tuples (also the
    keys of the encode/decode caches) and the 4-byte selector. The type tuples
    are tuples of strings, the object keeps no parser nodes and no instance
    dict, and it refuses attribute writes once built, so that no caller can
    change what the next call sees; hand out a list copy where a list is part
    of an existing interface.
    """

    __slots__ = (
        '_signature', 'func_name', 'input', 'output', 'input_abi', 'output_abi',
        'valid_func_name', 'selector', 'selector_hex', 'cacheable', 'decode_cacheable', '_frozen',
    )

    def __init__(self, signature: str):
        input_start = signature.index('(')
        input_end = self.index_end_paren(signature, input_start) + 1

        self._signature = signature
        self.func_name = signature[:input_start]
        self.input = signature[input_start:input_end]
        self.output = signature[input_end:]

        # input/output here is always a tuple form like "(uint256)" or "(uint256,address[])",
        # but eth_abi.decode/encode wants the components list ["uint256", ...] — strip the outer layer.
        input_components = eth_abi.grammar.parse(self.input).components if self.input != '()' else ()
        self.input_abi = tuple(comp.to_type_str() for comp in input_components)
        output_components = eth_abi.grammar.parse(self.output).components if self.output != '()' else ()
        self.output_abi = tuple(comp.to_type_str() for comp in output_components)

        self.valid_func_name = _FUNC_NAME.fullmatch(self.func_name) is not None
        # The selector depends on funcName(inputTypes) only; output types do not change the call.
        self.selector = eth_utils.keccak(text=self.func_name + self.input)[:4]
        self.selector_hex = self.selector.hex()

        # Whether the encode/decode caches may hold this signature's calls.
        # Results are cached only for all-static output types: their decoded
        # size is bounded by the raw bytes, which a dynamic type's is not
        # (several offsets may point at the same tail).
        self.cacheable = len(signature) <= _MAX_CACHED_SIGNATURE_LEN
        self.decode_cacheable = self.cacheable and not any(comp.is_dynamic for comp in output_components)
        self._frozen = True

    def __setattr__(self, name, value):
        if getattr(self, '_frozen', False):
            raise AttributeError(f'{type(self).__name__} is shared between calls and cannot be changed')
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        raise AttributeError(f'{type(self).__name__} is shared between calls and cannot be changed')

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


@functools.lru_cache(maxsize=2048)
def _method_signature_cached(signature: str) -> _MethodSignature:
    return _MethodSignature(signature)


def parse_method_signature(signature) -> _MethodSignature:
    """The parsed signature, shared between every call that uses the same string.

    Raises whatever _MethodSignature raises for a malformed one (never cached).
    """
    if type(signature) is str and len(signature) <= _MAX_CACHED_SIGNATURE_LEN:
        return _method_signature_cached(signature)
    return _MethodSignature(signature)


def chunked(iterable, size):
    if size < 1:
        raise ValueError(f'size should be >= 1, got {size}')
    it = iter(iterable)
    while True:
        chunk = tuple(itertools.islice(it, size))
        if not chunk:
            break
        yield chunk


_HEXSTR = re.compile(r'0x[\da-fA-F]*')
_HEXSTR_BY_LEN = {}


def is_hexstr(s: str, bytes_len=None):
    if not isinstance(s, str):
        return False
    if isinstance(bytes_len, int) and bytes_len > 0:
        # Only plain ints key the pattern cache: an int subclass need not hash.
        plain = type(bytes_len) is int
        pattern = _HEXSTR_BY_LEN.get(bytes_len) if plain else None
        if pattern is None:
            pattern = re.compile(rf'0x[\da-fA-F]{{{bytes_len * 2}}}')
            if plain and len(_HEXSTR_BY_LEN) < 64:
                _HEXSTR_BY_LEN[bytes_len] = pattern
        return bool(pattern.fullmatch(s))
    else:
        return bool(_HEXSTR.fullmatch(s))
