"""
ContractCallBuilder — fluent batched contract-call builder.

Concepts:
    contracts: list of contract addresses
    methods:   list of method signatures, format 'funcName(inputTypes)(outputTypes)'
    payloads:  list of arg lists, one per call
    Constraint: at most one of (contracts, methods) may have length > 1.

Call chain:
    return_values = (chain_state
                     .contract(*contracts)
                     .method(*methods)
                     .payload(*payloads)
                     [.from_addr(addr)]                # optional
                     [.options(raise_on_error=False)]  # optional
                     .values())

--- Scenario A: multi-contract + single method ---

# payloads correspond to contracts
bal1, bal2 = (chain_state
              .contract(token1, token2)
              .method('balanceOf(address)(uint256)')
              .payload([user_addr], [user_addr])
              .values())

# no-arg methods may omit the empty payload lists
supply1, supply2 = (chain_state
                    .contract(token1, token2)
                    .method('totalSupply()(uint256)')
                    .payload([], [])  # or .payload()
                    .values())

--- Scenario B: single contract + multi-method ---

# payloads correspond to methods
token_info = (chain_state
              .contract(token)
              .method(
                  'name()(string)',
                  'symbol()(string)',
                  'decimals()(uint8)',
                  'balanceOf(address)(uint256)',
              )
              .payload([], [], [], [user_addr])
              .values())

# all-no-arg methods may omit empty payload lists
token_info = (chain_state
              .contract(token)
              .method(
                  'name()(string)',
                  'symbol()(string)',
                  'decimals()(uint8)',
              )
              .payload([], [], [])  # or .payload()
              .values())

--- Scenario C: single contract + single method + single call ---

# .values() always returns a list; unpack explicitly
supply, = chain_state.contract(token).method('totalSupply()(uint256)').payload([]).values()

# .call() shortcut for one-shot calls (no unpack needed)
balance = chain_state.call(nft_1155, 'balanceOf(address,uint256)(uint256)', [user_addr, nft_id])

--- Scenario D: single contract + single method + multi-call ---

# call count == number of payloads
calls_args = [[user_addr, nft_id] for nft_id in nft_ids]
nft_balances = (chain_state
                .contract(nft)
                .method('balanceOf(address,uint256)(uint256)')
                .payload(*calls_args)
                .dict(*nft_ids))

--- Result helpers ---

# .values()    list of results (also iterable via __iter__)
# .zip(*keys)  zip results with caller-supplied keys
# .dict(*keys) dict keyed by caller-supplied keys

for token, supply in (chain_state
                      .contract(token1, token2)
                      .method('totalSupply()(uint256)')
                      .payload()
                      .zip(token1, token2)):
    print(token, supply)

--- Probing multiple output types for the same call ---

The 4-byte selector is derived from funcName(inputTypes) ONLY — output types don't
change the on-chain call. So listing the same method with different output types sends
the SAME eth_call and just decodes the one raw result several ways. This lets you probe
which output type a contract actually uses:

name_str, name_b32 = (chain_state
                      .contract(token)
                      .method('name()(string)', 'name()(bytes32)')
                      .payload([], [])
                      .values())
# If the contract returns a string: name_str holds it, name_b32 is None (and vice-versa).

Within such a group (2+ candidates sharing the same contract + calldata) a candidate is
VALID only if it both decodes AND round-trips — i.e. re-encoding the decoded value
reproduces the raw return bytes exactly. Merely decoding without error is not enough:
the same 32-byte word decodes happily as bytes32 / uint256 / int256 / address, and a
dynamic string's return decodes as bytes32 too (you just get the offset word as garbage).
The round-trip check rejects those structural mismatches.

Rules for the group:
  - Valid candidates each return their value. Several can be valid at once: bytes32 vs
    uint256 vs int256 on a genuine 32-byte word are indistinguishable at the byte level,
    so the SDK honestly returns a value for each — you pick. Only structurally-impossible
    interpretations (wrong length / bad padding / non-round-tripping) become None.
  - A candidate that is invalid while a sibling is valid yields None, even under the
    default raise_on_error=True — the SDK groups purely by (contract, calldata) and treats
    a failed sibling next to a valid one as a probe miss, not an error.
  - Only if EVERY candidate is invalid does it count as an error: raise_on_error=True
    raises ContractResultDecodeError; False → None.

The round-trip check is scoped to probe groups only. A lone call (unique calldata) keeps
the plain behavior: a successful decode is returned as-is (no round-trip second-guessing);
a decode that raises is wrapped as ContractResultDecodeError under raise_on_error=True, or
yields None under False.
"""

import functools
import itertools
import re

import eth_utils
import eth_abi
import eth_abi.exceptions
import eth_abi.grammar

from . import _abi_cache, _client
from ._errors import (
    ContractCallInvalidInputError,
    ContractExecutionError,
    ContractResultDecodeError,
)

__all__ = ['ContractCallBuilder']

ADDR_ZERO = '0x0000000000000000000000000000000000000000'
MULTICALL_CHUNCK_SIZE = 20


class ContractCallBuilder:
    def __init__(self, chain_state):
        self._chain_state = chain_state

        self._contracts: list[str] = []
        self._methods: list[_MethodSignature] = []
        self._payloads: list[list] = []

        self._methods_params: list[tuple[str, ...]] = []

        self._from_addr = ADDR_ZERO

        self._raise_on_error: bool = True

    def contract(self, *contracts):
        if not contracts:
            raise ContractCallInvalidInputError(f'empty contracts')
        _invalid_contract = next(filter(lambda contract: not is_hexstr(contract, bytes_len=20), contracts), None)
        if _invalid_contract:
            raise ContractCallInvalidInputError(f'{_invalid_contract}')

        self._contracts = list(contracts)

        return _GettingMethods(self)

    def _prepare_methods(self, *methods):
        if not methods:
            raise ContractCallInvalidInputError(f'empty methods')

        method_signature_list = []
        method_params_list = []
        for method in methods:
            try:
                method_signature = parse_method_signature(method)
                method_params = method_signature.input_abi
            except Exception:
                raise ContractCallInvalidInputError(f'{method}')
            method_signature_list.append(method_signature)
            method_params_list.append(method_params)

        self._methods = method_signature_list
        self._methods_params = method_params_list

        if (len(self._contracts) > 1) and (len(self._methods) > 1):
            raise ContractCallInvalidInputError(f'multi contracts can only map to single method')

        return _GettingPayloads(self)

    def _prepare_payloads(self, *payloads):
        def check_payload(_method, _params, _payload):
            try:
                if _params == ():
                    assert _payload == []
                payload_bytes = _abi_cache.encode(_method, _payload) if _method.input != '()' else b''
            except Exception:
                raise ContractCallInvalidInputError(f'Invalid payload {_payload}')

        if not payloads:
            if all(params == () for params in self._methods_params):
                call_count = max(len(self._contracts), len(self._methods))
                payloads = tuple([] for _ in range(call_count))
            else:
                raise ContractCallInvalidInputError(f'empty payloads')

        C = len(self._contracts)
        M = len(self._methods)
        P = len(payloads)

        if C > 1 and M == 1 and P == C:  # noqa
            method = self._methods[0]
            params = self._methods_params[0]
            checked_payloads = []
            for _, payload in zip(self._contracts, payloads):
                check_payload(method, params, payload)
                checked_payloads.append(payload)

        elif C == 1 and M > 1 and P == M:  # noqa
            checked_payloads = []
            for method, params, payload in zip(self._methods, self._methods_params, payloads):
                check_payload(method, params, payload)
                checked_payloads.append(payload)

        elif C == 1 and M == 1 and P == 1:
            method = self._methods[0]
            params = self._methods_params[0]
            payload = payloads[0]

            check_payload(method, params, payload)
            checked_payloads = [payload]

        elif C == 1 and M == 1 and P > 1:
            method = self._methods[0]
            params = self._methods_params[0]

            checked_payloads = []
            for payload in payloads:
                check_payload(method, params, payload)
                checked_payloads.append(payload)
        else:
            raise ContractCallInvalidInputError(f'Invalid payloads number {P}')

        self._payloads = checked_payloads

        return _ReadyExecute(self)

    def _set_from_addr(self, from_addr: str):
        self._from_addr = from_addr

    def _execute(self):
        C = len(self._contracts)
        M = len(self._methods)
        P = len(self._payloads)

        if C > 1 and M == 1 and P == C:  # noqa
            iter_flat = (
                (contract, self._methods[0], payload)
                for contract, payload in zip(self._contracts, self._payloads)
            )
        elif C == 1 and M > 1 and P == M:  # noqa
            iter_flat = (
                (self._contracts[0], method, payload)
                for method, payload in zip(self._methods, self._payloads)
            )
        elif C == 1 and M == 1 and P == 1:
            iter_flat = [
                (self._contracts[0], self._methods[0], self._payloads[0])
            ]
        elif C == 1 and M == 1 and P > 1:
            iter_flat = (
                (self._contracts[0], self._methods[0], payload)
                for payload in self._payloads
            )
        else:
            raise ContractCallInvalidInputError('contracts x methods x payloads cant be flat correctly')

        outcomes = []
        for flat_contract_method_payload in chunked(iter_flat, MULTICALL_CHUNCK_SIZE):
            outcomes.extend(self._rpc_multicall(flat_contract_method_payload))

        return self._decode_outcomes(outcomes)

    def _rpc_multicall(self, flat_contract_method_payload):
        # Issue the RPC and classify each call as an exec-error or raw bytes. Decoding happens
        # later in _decode_outcomes, over the whole batch, so duplicate-selector groups that
        # straddle a chunk boundary are still grouped correctly.
        call_list = []  # {from, to, input}
        method_signature_list = []
        for contract, method_signature, payload in flat_contract_method_payload:
            payload_bytes = _abi_cache.encode(method_signature, payload) if method_signature.input != '()' else b''

            call_list.append({
                'from': self._from_addr,
                'to': contract,
                'input': f'0x{method_signature.selector_hex}{payload_bytes.hex()}'
            })
            method_signature_list.append(
                method_signature
            )

        response = _client.contract_multicall(
            chain_id=self._chain_state._chain_id,
            block_context=self._chain_state._get_block_context(),
            block_overrides=self._chain_state.get_block_overrides(),
            state_overrides=self._chain_state.get_state_overrides(),
            early_fail=self._raise_on_error,
            use_parallel=True,
            disable_cache=False,
            call_list=call_list,
        )

        result_stats = response['stats']
        result_list = response['results']
        block_id = result_stats['block_hash']

        outcomes = []
        for call, result, method_signature in zip(call_list, result_list, method_signature_list):
            err_code = result['code']
            err_msg = result['err']
            if err_code != 0:  # err_code might be a negative number if error occurred. eg: -39004 EVM failed
                exec_error = ContractExecutionError(
                    code=err_code,
                    msg=err_msg,
                    chain_id=self._chain_state._chain_id,
                    block_id=block_id,
                    method=str(method_signature),
                    call_payload=call,
                )
                outcomes.append({
                    'call': call, 'method': method_signature,
                    'exec_error': exec_error, 'raw_bytes': None, 'block_id': block_id,
                })
            else:
                res: str = result['result']
                res_bytes = bytes.fromhex(res.removeprefix('0x'))
                outcomes.append({
                    'call': call, 'method': method_signature,
                    'exec_error': None, 'raw_bytes': res_bytes, 'block_id': block_id,
                })

        return outcomes

    def _decode_outcomes(self, outcomes):
        # Group calls that hit the same contract with the same calldata — an identical on-chain
        # call, hence an identical raw result decoded several ways (the output-type probe). The
        # group succeeds if any candidate is valid; only an all-invalid group is a real error.
        #
        # Inside a probe group (2+ candidates) a candidate must not just decode but also
        # round-trip (re-encoding the decoded value reproduces the raw bytes). Plain decoding
        # is too permissive: a 32-byte word decodes as bytes32/uint256/int256/address alike,
        # and a dynamic string's return also decodes as bytes32 (offset word) — the round-trip
        # rejects those structural mismatches. Lone calls skip this and keep the raw decode.
        _UNSET = object()

        group_size = {}
        for outcome in outcomes:
            if outcome['exec_error'] is None:
                key = (outcome['call']['to'], outcome['call']['input'])
                group_size[key] = group_size.get(key, 0) + 1

        group_has_winner = {}
        for outcome in outcomes:
            outcome['value'] = _UNSET
            outcome['decode_error'] = None
            if outcome['exec_error'] is not None:
                continue

            key = (outcome['call']['to'], outcome['call']['input'])
            group_has_winner.setdefault(key, False)
            method_signature = outcome['method']
            raw_bytes = outcome['raw_bytes']
            try:
                raw_values = _abi_cache.decode(method_signature, raw_bytes)
            except Exception as exc:
                outcome['decode_error'] = exc
                continue

            # Probe group: a decode that doesn't canonically round-trip is only a coincidental
            # reinterpretation of another type's bytes — treat it as an invalid candidate.
            if group_size[key] > 1 and not _round_trips(method_signature.output_abi, raw_values, raw_bytes):
                continue

            # auto unpack single value
            outcome['value'] = raw_values[0] if isinstance(raw_values, tuple) and len(raw_values) == 1 else raw_values
            group_has_winner[key] = True

        return_values = []
        for outcome in outcomes:
            if outcome['exec_error'] is not None:
                if self._raise_on_error:
                    raise outcome['exec_error']
                return_values.append(None)
            elif outcome['value'] is not _UNSET:
                return_values.append(outcome['value'])
            else:  # decode failed
                key = (outcome['call']['to'], outcome['call']['input'])
                if group_has_winner[key]:
                    return_values.append(None)  # a sibling candidate decoded — probe miss, stay quiet
                elif self._raise_on_error:
                    method_signature = outcome['method']
                    raise ContractResultDecodeError(
                        method=str(method_signature),
                        output_abi=list(method_signature.output_abi),
                        raw_hex=outcome['raw_bytes'].hex(),
                        chain_id=self._chain_state._chain_id,
                        block_id=outcome['block_id'],
                    ) from outcome['decode_error']
                else:
                    return_values.append(None)

        return return_values


class _GettingMethods:
    def __init__(self, builder: ContractCallBuilder):
        self._builder = builder

    def method(self, *methods):
        return self._builder._prepare_methods(*methods)

    def total_supply(self):
        return self.method('totalSupply()(uint256)')

    def balance_of(self):
        return self.method('balanceOf(address)(uint256)')


class _GettingPayloads:
    def __init__(self, builder: ContractCallBuilder):
        self._builder = builder

    def payload(self, *payloads):
        return self._builder._prepare_payloads(*payloads)


class _ReadyExecute:
    def __init__(self, builder: ContractCallBuilder):
        self._builder = builder

    def from_addr(self, from_addr):
        self._builder._set_from_addr(from_addr)
        return self

    def options(self, *, raise_on_error=None):
        if raise_on_error is not None:
            self._builder._raise_on_error = raise_on_error
        return self

    def values(self):
        return self._builder._execute()

    def __iter__(self):
        return iter(self.values())

    def zip(self, *keys):
        assert keys
        return zip(keys, self.values())

    def dict(self, *keys):
        assert keys
        return dict(self.zip(*keys))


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


def _round_trips(output_abi, decoded_values, raw_bytes) -> bool:
    """True iff re-encoding the decoded values reproduces raw_bytes exactly.

    A correct decode of a complete ABI return buffer consumes every byte and canonically
    round-trips. A wrong-type decode that merely happened to succeed (e.g. reading a dynamic
    string's offset word as bytes32) leaves the buffer's structure unaccounted for and fails
    this check. Some contracts return ABI values with extra zero bytes appended; accept
    those because they don't change the decoded value.
    """
    try:
        encoded = eth_abi.encode(output_abi, list(decoded_values))
    except Exception:
        return False

    if encoded == raw_bytes:
        return True
    if len(raw_bytes) > len(encoded):
        extra = raw_bytes[len(encoded):]
        return raw_bytes.startswith(encoded) and all(byte == 0 for byte in extra)
    return False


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
