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
"""

import itertools
import re

import eth_utils
import eth_abi
import eth_abi.grammar

from .client import leafage_client
from .error import (
    ContractCallInvalidInputError,
    ContractExecutionError,
    ContractCallServiceError,
)


__all__ = ['ContractCallBuilder']


ADDR_ZERO = '0x0000000000000000000000000000000000000000'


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


class ContractCallBuilder:
    def __init__(self, chain_state):
        self._chain_state = chain_state

        self._contracts: list[str] = []
        self._methods: list[_MethodSignature] = []
        self._payloads: list[list] = []

        from eth_abi.grammar import BasicType, TupleType
        self._methods_params: list[tuple[BasicType | TupleType]] = []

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
                method_signature = _MethodSignature(method)
                method_params = eth_abi.grammar.parse(method_signature.input).components if method_signature.input != '()' else tuple()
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
                selector_4bytes = eth_utils.keccak(text=_method.func_name + _method.input)[:4]
                payload_bytes = eth_abi.encode(_method.input_abi, _payload) if _method.input != '()' else b''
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

        all_return_values = []
        all_call_errors = []
        for flat_contract_method_payload in chunked(iter_flat, 20):
            _values, _errors = self._rpc_multicall(flat_contract_method_payload)
            all_return_values.extend(_values)
            all_call_errors.extend(_errors)
            # In strict mode, early_fail=True already short-circuits within the
            # batch on the node; break here so we also skip subsequent batches.
            if self._raise_on_error and any(e is not None for e in _errors):
                break

        if self._raise_on_error and any(e is not None for e in all_call_errors):
            fail_count = sum(1 for e in all_call_errors if e is not None)
            first_err_idx = next(i for i, e in enumerate(all_call_errors) if e is not None)
            first_code, first_msg = all_call_errors[first_err_idx]
            total = len(all_call_errors)
            msg = (f"Contract call failed at index {first_err_idx}: "
                   f"[{first_code}] {first_msg}"
                   f" ({fail_count} of {total} calls failed)")
            raise ContractExecutionError(msg, results=all_return_values, errors=all_call_errors)

        return all_return_values

    def _rpc_multicall(self, flat_contract_method_payload):
        call_list = []  # {from, to, input}
        method_signature_list = []
        for contract, method_signature, payload in flat_contract_method_payload:
            selector_4bytes = eth_utils.keccak(text=method_signature.func_name + method_signature.input)[:4]
            payload_bytes = eth_abi.encode(method_signature.input_abi, payload) if method_signature.input != '()' else b''

            call_list.append({
                'from': self._from_addr,
                'to': contract,
                'input': f'0x{selector_4bytes.hex()}{payload_bytes.hex()}'
            })
            method_signature_list.append(
                method_signature
            )

        try:
            result = leafage_client.contract_multicall(
                chain_id=self._chain_state._chain_id,
                block_context=self._chain_state._get_block_context(),
                block_overrides=self._chain_state.get_block_overrides(),
                state_overrides=self._chain_state.get_state_overrides(),
                early_fail=self._raise_on_error,
                use_parallel=True,
                disable_cache=False,
                call_list=call_list,
            )
        except Exception as exc:
            raise ContractCallServiceError() from exc

        _ = result['stats']
        result_list = result['results']

        return_values = []
        call_errors = []

        for _, result, method_signature in zip(call_list, result_list, method_signature_list):
            err_code = result['code']
            err_msg = result['err']
            if err_code != 0:  # err_code might be a negative number if error occurred. eg: -39004 EVM failed
                return_values.append(None)
                call_errors.append((err_code, err_msg))
                continue
            call_errors.append(None)
            res: str = result['result']
            res_bytes = bytes.fromhex(res.removeprefix('0x'))
            raw_values = eth_abi.decode(method_signature.output_abi, res_bytes)
            # auto unpack single value
            if isinstance(raw_values, tuple) and len(raw_values) == 1:
                return_values.append(raw_values[0])
            else:
                return_values.append(raw_values)

        return return_values, call_errors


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


class _MethodSignature:
    def __init__(self, signature: str):
        input_start = signature.index('(')
        input_end = self.index_end_paren(signature, input_start) + 1

        self.func_name = signature[:input_start]
        self.input = signature[input_start:input_end]
        self.output = signature[input_end:]

        # input/output here is always a tuple form like "(uint256)" or "(uint256,address[])",
        # but eth_abi.decode/encode wants the components list ["uint256", ...] — strip the outer layer.
        self.input_abi = [comp.to_type_str() for comp in eth_abi.grammar.parse(self.input).components] if self.input != '()' else []
        self.output_abi = [comp.to_type_str() for comp in eth_abi.grammar.parse(self.output).components] if self.output != '()' else []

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
