"""
ContractCallBuilder 异常分类的单元测试 —— mock RPC，不命中网络。

覆盖：
- 全部成功 → 正常返回
- 节点报告 EVM 错误 → ContractExecutionError，并携带结构化字段
- raise_on_error=False → 失败位置返回 None，调用继续
- 网络/传输错误 → ContractCallServiceError
- 异常继承关系（catch 父类、互不包含）

"""
import pytest
from unittest.mock import patch

from leafage import (
    ChainState,
    BlockNotFoundError,
    ContractCallError,
    ContractCallInvalidInputError,
    ContractCallServiceError,
    ContractExecutionError,
    LeafageError,
)

# ==================== 测试辅助 ====================

PATCH_TARGET = 'leafage._client.contract_multicall'


def _make_chain_state_mock(chain_id='eth', block_id=None):
    """绕过 __init__，构造 ChainState mock 实例。"""
    cs = object.__new__(ChainState)
    cs._chain_id = chain_id
    cs._block_id = block_id or '0x' + '00' * 32
    cs._block_overrides = None
    cs._state_overrides = None
    return cs


def _make_multicall_result(results_list, *, block_hash=None):
    """构造 _client.contract_multicall 的返回结构。"""
    return {
        'stats': {'block_hash': block_hash or '0x' + 'cc' * 32},
        'results': results_list,
    }


def _encode_uint256(value):
    return '0x' + value.to_bytes(32, 'big').hex()


ADDR_A = '0x' + 'aa' * 20
ADDR_B = '0x' + 'bb' * 20
ADDR_USER = '0x' + '00' * 20


# ==================== 成功路径 ====================

class TestContractCallSuccess:

    def test_all_success_returns_values(self):
        """所有调用成功时，正常返回值列表"""
        cs = _make_chain_state_mock()
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': _encode_uint256(100)},
            {'code': 0, 'err': '', 'result': _encode_uint256(200)},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            val1, val2 = (cs
                          .contract(ADDR_A, ADDR_B)
                          .method('balanceOf(address)(uint256)')
                          .payload([ADDR_USER], [ADDR_USER])
                          .values())

        assert val1 == 100
        assert val2 == 200


# ==================== 异常分类 ====================

class TestContractCallErrorClassification:

    def test_execution_error_raised_on_failure(self):
        """合约执行失败时抛出 ContractExecutionError"""
        cs = _make_chain_state_mock()
        mock_result = _make_multicall_result([
            {'code': -39004, 'err': 'EVM execution reverted', 'result': ''},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            with pytest.raises(ContractExecutionError):
                (cs
                 .contract(ADDR_A)
                 .method('balanceOf(address)(uint256)')
                 .payload([ADDR_USER])
                 .values())

    def test_execution_error_carries_structured_fields(self):
        """ContractExecutionError 携带 code/msg/chain_id/block_id/method/call_payload"""
        cs = _make_chain_state_mock(chain_id='eth')
        block_hash = '0x' + 'cc' * 32
        mock_result = _make_multicall_result(
            [{'code': -39004, 'err': 'EVM reverted', 'result': ''}],
            block_hash=block_hash,
        )

        with patch(PATCH_TARGET, return_value=mock_result):
            with pytest.raises(ContractExecutionError) as exc_info:
                (cs
                 .contract(ADDR_A)
                 .method('balanceOf(address)(uint256)')
                 .payload([ADDR_USER])
                 .values())

        exc = exc_info.value
        assert exc.code == -39004
        assert exc.msg == 'EVM reverted'
        assert exc.chain_id == 'eth'
        assert exc.block_id == block_hash
        assert exc.method == 'balanceOf(address)(uint256)'
        assert exc.call_payload['to'].lower() == ADDR_A.lower()
        assert exc.call_payload['input'].startswith('0x')

    def test_execution_error_short_circuits_on_first_failure(self):
        """early_fail=True：节点首个失败即短路，异常对应首个失败"""
        cs = _make_chain_state_mock()
        # 模拟节点 early_fail 行为：success, fail（截断到第一个 fail）
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': _encode_uint256(1)},
            {'code': -39004, 'err': 'reverted at #2', 'result': ''},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            with pytest.raises(ContractExecutionError) as exc_info:
                (cs
                 .contract(ADDR_A)
                 .method(
                    'totalSupply()(uint256)',
                    'balanceOf(address)(uint256)',
                )
                 .payload([], [ADDR_USER])
                 .values())

        exc = exc_info.value
        assert exc.code == -39004
        assert exc.msg == 'reverted at #2'
        assert exc.method == 'balanceOf(address)(uint256)'

    def test_options_raise_on_error_false_collects_none_on_failure(self):
        """raise_on_error=False：失败位置返回 None，调用继续"""
        cs = _make_chain_state_mock()
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': _encode_uint256(100)},
            {'code': -39004, 'err': 'reverted', 'result': ''},
            {'code': 0, 'err': '', 'result': _encode_uint256(300)},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            results = (cs
                       .contract(ADDR_A)
                       .method(
                'totalSupply()(uint256)',
                'fail()(uint256)',
                'totalSupply()(uint256)',
            )
                       .payload([], [], [])
                       .options(raise_on_error=False)
                       .values())

        assert results == [100, None, 300]

    def test_transport_failure_raises_service_error(self):
        """节点/网络错误时抛出 ContractCallServiceError"""
        cs = _make_chain_state_mock()

        with patch(PATCH_TARGET, side_effect=ConnectionError('node unreachable')):
            with pytest.raises(ContractCallServiceError):
                (cs
                 .contract(ADDR_A)
                 .method('balanceOf(address)(uint256)')
                 .payload([ADDR_USER])
                 .values())

    def test_service_error_chains_original_exception(self):
        """ContractCallServiceError 通过 raise...from 保留原异常"""
        cs = _make_chain_state_mock()
        original = ConnectionError('node unreachable')

        with patch(PATCH_TARGET, side_effect=original):
            with pytest.raises(ContractCallServiceError) as exc_info:
                (cs
                 .contract(ADDR_A)
                 .method('balanceOf(address)(uint256)')
                 .payload([ADDR_USER])
                 .values())

        assert exc_info.value.__cause__ is original

    def test_service_error_not_caught_by_execution_except(self):
        """except ContractExecutionError 不会捕获 ContractCallServiceError"""
        cs = _make_chain_state_mock()

        with patch(PATCH_TARGET, side_effect=ConnectionError('node unreachable')):
            caught_execution = False
            caught_service = False
            try:
                (cs
                 .contract(ADDR_A)
                 .method('balanceOf(address)(uint256)')
                 .payload([ADDR_USER])
                 .values())
            except ContractExecutionError:
                caught_execution = True
            except ContractCallServiceError:
                caught_service = True

            assert not caught_execution
            assert caught_service

    def test_catch_all_with_contract_call_error(self):
        """except ContractCallError 能捕获两种子类（execution & service）"""
        cs = _make_chain_state_mock()

        # ContractExecutionError 走父类
        mock_result = _make_multicall_result([
            {'code': -1, 'err': 'failed', 'result': ''},
        ])
        with patch(PATCH_TARGET, return_value=mock_result):
            with pytest.raises(ContractCallError):
                (cs
                 .contract(ADDR_A)
                 .method('balanceOf(address)(uint256)')
                 .payload([ADDR_USER])
                 .values())

        # ContractCallServiceError 走父类
        with patch(PATCH_TARGET, side_effect=ConnectionError('down')):
            with pytest.raises(ContractCallError):
                (cs
                 .contract(ADDR_A)
                 .method('balanceOf(address)(uint256)')
                 .payload([ADDR_USER])
                 .values())


# ==================== 输入校验 ====================

class TestContractCallInvalidInput:

    def test_empty_contracts_raises(self):
        cs = _make_chain_state_mock()
        with pytest.raises(ContractCallInvalidInputError):
            cs.contract()

    def test_invalid_contract_address_raises(self):
        cs = _make_chain_state_mock()
        with pytest.raises(ContractCallInvalidInputError):
            cs.contract('0xnotahex')

    def test_empty_methods_raises(self):
        cs = _make_chain_state_mock()
        with pytest.raises(ContractCallInvalidInputError):
            cs.contract(ADDR_A).method()

    def test_invalid_method_signature_raises(self):
        cs = _make_chain_state_mock()
        with pytest.raises(ContractCallInvalidInputError):
            cs.contract(ADDR_A).method('garbage signature')

    def test_multi_contracts_with_multi_methods_raises(self):
        """多合约 × 多方法不被允许"""
        cs = _make_chain_state_mock()
        with pytest.raises(ContractCallInvalidInputError):
            (cs
            .contract(ADDR_A, ADDR_B)
            .method(
                'totalSupply()(uint256)',
                'name()(string)',
            ))


# ==================== 异常继承关系 ====================

class TestErrorHierarchy:

    def test_execution_is_contract_call_error(self):
        assert issubclass(ContractExecutionError, ContractCallError)

    def test_service_is_contract_call_error(self):
        assert issubclass(ContractCallServiceError, ContractCallError)

    def test_invalid_input_is_contract_call_error(self):
        assert issubclass(ContractCallInvalidInputError, ContractCallError)

    def test_execution_and_service_are_siblings(self):
        """ContractExecutionError 和 ContractCallServiceError 互不包含"""
        assert not issubclass(ContractExecutionError, ContractCallServiceError)
        assert not issubclass(ContractCallServiceError, ContractExecutionError)

    def test_contract_errors_inherit_from_leafage_error(self):
        assert issubclass(ContractCallError, LeafageError)
        assert issubclass(ContractExecutionError, LeafageError)
        assert issubclass(ContractCallServiceError, LeafageError)
        assert issubclass(ContractCallInvalidInputError, LeafageError)

    def test_block_not_found_inherits_from_leafage_error(self):
        assert issubclass(BlockNotFoundError, LeafageError)

    def test_block_not_found_is_not_contract_call_error(self):
        """BlockNotFoundError 是独立分支，不属于 ContractCallError"""
        assert not issubclass(BlockNotFoundError, ContractCallError)
