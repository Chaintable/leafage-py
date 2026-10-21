from unittest.mock import patch

import eth_abi
import pytest

from leafage import (
    EVM, Call, BlockNotFoundError, ContractCallInvalidInputError,
    ContractCallServiceError, ContractExecutionError, ContractResultDecodeError,
)

ADDR_A = '0x' + 'aa' * 20
ADDR_B = '0x' + 'bb' * 20
BLOCK_ID = '0x' + 'cc' * 32
PATCH_TARGET = 'leafage._client.contract_multicall'


def success(types, values):
    return {'code': 0, 'err': '', 'result': '0x' + eth_abi.encode(types, values).hex()}


def response(*results):
    return {'stats': {'block_hash': BLOCK_ID}, 'results': list(results)}


def test_call_construction_and_repeat_execution():
    args = [ADDR_A]
    with patch(PATCH_TARGET, return_value=response(success(['uint256'], [7]))) as rpc:
        call = Call(ADDR_B, 'balanceOf(address)(uint256)', args=args, from_addr=ADDR_A)
        rpc.assert_not_called()
        args[0] = ADDR_B
        evm = EVM('eth', BLOCK_ID)
        assert evm.call_many([call]) == [7]
        assert evm.call_many([call]) == [7]
        assert rpc.call_count == 2
        sent = rpc.call_args.kwargs['call_list'][0]
        assert sent['from'] == ADDR_A
        assert sent['input'].endswith(ADDR_A[2:])


def test_mixed_calls_and_outputs():
    calls = [
        Call(ADDR_A, 'totalSupply()(uint256)'),
        Call(ADDR_B, 'pair()(uint256,address)', from_addr=ADDR_B),
        Call(ADDR_A, 'empty()()'),
        Call(ADDR_A, 'array()(uint256[])'),
    ]
    with patch(PATCH_TARGET, return_value=response(
        success(['uint256'], [9]), success(['uint256', 'address'], [1, ADDR_A]),
        success([], []), success(['uint256[]'], [[2, 3]]),
    )) as rpc:
        assert EVM('eth', BLOCK_ID).call_many(calls) == [9, (1, ADDR_A), (), (2, 3)]
        assert rpc.call_args.kwargs['call_list'][1]['from'] == ADDR_B


def test_nested_abi_inputs_and_outputs():
    # Exercise the shared signature parser with nested dynamic types in both directions.
    method = 'inspect((address,uint256[])[])(((string,address),uint256)[],uint256[])'
    args = [[(ADDR_A, [1, 2]), (ADDR_B, [3])]]
    rewards = ((('Token A', ADDR_A), 7), (('Token B', ADDR_B), 8))
    with patch(PATCH_TARGET, return_value=response(
        success(['((string,address),uint256)[]', 'uint256[]'], [rewards, [4, 5]]),
    )) as rpc:
        assert EVM('eth', BLOCK_ID).call(ADDR_A, method, args) == (rewards, (4, 5))
        payload = rpc.call_args.kwargs['call_list'][0]['input']
        assert eth_abi.decode(['(address,uint256[])[]'], bytes.fromhex(payload[10:])) == (
            ((ADDR_A, (1, 2)), (ADDR_B, (3,))),
        )


def test_errors_are_independent_and_locatable():
    calls = [Call(ADDR_A, 'name()(string)'), Call(ADDR_A, 'name()(bytes32)'),
             Call(ADDR_B, 'fail()(uint256)')]
    raw = success(['bytes32'], [b'x' * 32])
    failure = {'code': -39004, 'err': 'revert', 'result': ''}
    with patch(PATCH_TARGET, return_value=response(raw, raw, failure)) as rpc:
        evm = EVM('eth', BLOCK_ID)
        with pytest.raises(ContractResultDecodeError) as exc_info:
            evm.call_many(calls)
        assert exc_info.value.call_index == 0
        assert exc_info.value.call_payload['to'] == ADDR_A
        values = evm.call_many(calls, raise_on_error=False)
        assert values[0] is None
        assert values[1] == b'x' * 32
        assert values[2] is None
        assert rpc.call_args.kwargs['early_fail'] is False


def test_chunks_pin_latest_and_keep_result_order():
    calls = [Call(ADDR_A, 'totalSupply()(uint256)') for _ in range(21)]
    failure = {'code': -39004, 'err': 'revert', 'result': ''}
    with patch(PATCH_TARGET, side_effect=[
        response(*(success(['uint256'], [i]) for i in range(20))), response(failure),
    ]) as rpc:
        evm = EVM('eth', 'latest')
        values = evm.call_many(calls, raise_on_error=False)
        assert values[:20] == list(range(20))
        assert values[20] is None
        assert rpc.call_args_list[0].kwargs['block_context']['block_id'] == 'latest'
        assert rpc.call_args_list[1].kwargs['block_context']['block_id'] == BLOCK_ID
        assert evm._block_id == 'latest'


def test_service_failure_always_raises():
    with patch(PATCH_TARGET, side_effect=ContractCallServiceError('offline')):
        with pytest.raises(ContractCallServiceError):
            EVM('eth', BLOCK_ID).call_many([Call(ADDR_A, 'f()()')], raise_on_error=False)


def test_empty_and_invalid_calls_do_not_request():
    with patch(PATCH_TARGET) as rpc:
        evm = EVM('eth', BLOCK_ID)
        assert evm.call_many([]) == []
        with pytest.raises(ContractCallInvalidInputError):
            evm.call_many([Call(ADDR_A, 'f()()'), object()])
        rpc.assert_not_called()


@pytest.mark.parametrize('contract,method,payload,sender', [
    ('bad', 'f()()', [], None), (ADDR_A, 'broken', [], None),
    (ADDR_A, 'f(address)()', [], None), (ADDR_A, 'f()()', [1], None),
    (ADDR_A, 'f()()', [], 'bad'), (ADDR_A, '()(uint256)', [], None),
])
def test_invalid_call(contract, method, payload, sender):
    with pytest.raises(ContractCallInvalidInputError):
        Call(contract, method, payload, from_addr=sender)


def test_queries():
    evm = EVM('eth', BLOCK_ID)
    with patch('leafage._client.get_address_nonce', return_value='0x7') as rpc:
        assert evm.get_nonce(ADDR_A) == 7
        assert rpc.call_args.args[1]['block_id'] == BLOCK_ID
    with patch('leafage._client.get_address_balance', return_value='0xa'):
        assert evm.get_balance(ADDR_A) == 10
    with patch('leafage._client.get_address_code', return_value='0xAB'):
        assert evm.get_code(ADDR_A) == '0xab'
    with patch('leafage._client.check_block_is_valid', return_value=True) as rpc:
        assert evm.block_exists() is True
        rpc.assert_called_with('eth', BLOCK_ID)
    with patch('leafage._client.check_block_is_valid', return_value=False):
        assert evm.block_exists() is False
    with patch('leafage._client.check_block_is_valid', side_effect=ContractCallServiceError()):
        with pytest.raises(ContractCallServiceError):
            evm.block_exists()
    with patch('leafage._client.get_block_by_height', return_value={'number': 5}) as rpc:
        assert evm.get_block_by_height(5) == {'number': 5}
        rpc.assert_called_once_with('eth', 5)
    with patch('leafage._client.get_block_latest', side_effect=BlockNotFoundError('eth', 'latest')):
        with pytest.raises(BlockNotFoundError):
            evm.get_latest_block()


@pytest.mark.parametrize('slot,expected', [(0, 0), (5, 5), ('0x5', 5)])
def test_storage(slot, expected):
    with patch('leafage._client.get_storage_at', return_value='0x' + '0' * 63 + 'A') as rpc:
        assert EVM('eth', BLOCK_ID).get_storage(ADDR_A, slot) == '0x' + '0' * 63 + 'a'
        assert rpc.call_args.args[-1] == expected


@pytest.mark.parametrize('slot', [-1, 2 ** 256, True, '5', '0x', '0xz', 1.5])
def test_invalid_storage_slot(slot):
    with pytest.raises(ValueError):
        EVM('eth', BLOCK_ID).get_storage(ADDR_A, slot)


def test_overrides_only_apply_to_calls():
    evm = EVM('eth', BLOCK_ID)
    evm.set_block_overrides({'time': '0x1'})
    evm.set_state_overrides({ADDR_A: {'balance': '0x2'}})
    with patch(PATCH_TARGET, return_value=response(success(['uint256'], [2]))) as rpc:
        assert evm.call(ADDR_A, 'totalSupply()(uint256)') == 2
        assert rpc.call_args.kwargs['block_overrides'] == {'time': '0x1'}
        assert rpc.call_args.kwargs['state_overrides'] == {ADDR_A: {'balance': '0x2'}}
    with patch('leafage._client.get_address_balance', return_value='0x1') as rpc:
        assert evm.get_balance(ADDR_A) == 1
        rpc.assert_called_once_with('eth', {'type': 'Equals', 'block_id': BLOCK_ID}, ADDR_A)


def test_storage_default_and_rpc_slot_encoding():
    with patch('leafage._client._request', return_value='0x' + '0' * 64) as rpc:
        evm = EVM('eth', BLOCK_ID)
        assert evm.get_storage(ADDR_A) == '0x' + '0' * 64
        assert rpc.call_args.kwargs['params'][1] == '0x00'
        evm.get_storage(ADDR_A, '0x5')
        assert rpc.call_args.kwargs['params'][1] == '0x05'
        assert rpc.call_args.kwargs['params'][2]['block_id'] == BLOCK_ID


def test_transport_error_wrapping_through_client():
    from leafage import _client

    original = ConnectionError('offline')
    with patch.object(_client.W3_DICT['eth'].provider, 'make_request', side_effect=original):
        with pytest.raises(ContractCallServiceError) as exc_info:
            EVM('eth', BLOCK_ID).call_many([Call(ADDR_A, 'f()()')], raise_on_error=False)
        assert exc_info.value.__cause__ is original


@pytest.mark.parametrize('result,error', [
    ({'code': -39004, 'err': 'revert', 'result': ''}, ContractExecutionError),
    ({'code': 0, 'err': '', 'result': '0x'}, ContractResultDecodeError),
])
def test_single_call_and_batch_raise_by_default(result, error):
    from leafage._call import MultiCall

    evm = EVM('eth', BLOCK_ID)
    calls = [Call(ADDR_A, 'f()(uint256)')]
    with patch(PATCH_TARGET, return_value=response(result)):
        for execute in [
            lambda: evm.call(ADDR_A, 'f()(uint256)'),
            lambda: evm.call_many(calls),
            lambda: MultiCall(evm, calls)(),
        ]:
            with pytest.raises(error) as exc_info:
                execute()
            assert exc_info.value.call_index == 0
        assert evm.call_many(calls, raise_on_error=False) == [None]


def test_tolerant_mode_does_not_short_circuit_node_results():
    calls = [Call(ADDR_A, 'f()(uint256)') for _ in range(3)]
    results = [success(['uint256'], [1]),
               {'code': -39004, 'err': 'revert', 'result': ''},
               success(['uint256'], [3])]

    def rpc(**kwargs):
        # Model the node's early-fail truncation to catch incorrect flag mapping.
        return response(*(results[:2] if kwargs['early_fail'] else results))

    with patch(PATCH_TARGET, side_effect=rpc):
        assert EVM('eth', BLOCK_ID).call_many(calls, raise_on_error=False) == [1, None, 3]


def test_strict_mode_keeps_global_error_index():
    calls = [Call(ADDR_A, 'f()(uint256)') for _ in range(21)]
    with patch(PATCH_TARGET, side_effect=[
        response(*(success(['uint256'], [i]) for i in range(20))),
        response({'code': -39004, 'err': 'revert', 'result': ''}),
    ]):
        with pytest.raises(ContractExecutionError) as exc_info:
            EVM('eth', BLOCK_ID).call_many(calls)
        assert exc_info.value.call_index == 20


def test_tolerant_mode_propagates_missing_block():
    with patch(PATCH_TARGET, side_effect=BlockNotFoundError('eth', BLOCK_ID)):
        with pytest.raises(BlockNotFoundError):
            EVM('eth', BLOCK_ID).call_many([Call(ADDR_A, 'f()()')], raise_on_error=False)



def test_strict_mode_raises_execution_error_from_truncated_response():
    calls = [Call(ADDR_A, 'f()(uint256)') for _ in range(21)]
    failure = {'code': -39004, 'err': 'revert', 'result': ''}
    with patch(PATCH_TARGET, return_value=response(success(['uint256'], [1]), failure)) as rpc:
        with pytest.raises(ContractExecutionError) as exc_info:
            EVM('eth', BLOCK_ID).call_many(calls)
        assert exc_info.value.call_index == 1
        assert exc_info.value.code == -39004
        assert rpc.call_args.kwargs['early_fail'] is True
        assert rpc.call_count == 1
