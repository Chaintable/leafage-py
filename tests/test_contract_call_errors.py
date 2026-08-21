"""
ContractCallBuilder 异常分类的单元测试 —— mock RPC，不命中网络。

覆盖：
- 全部成功 → 正常返回
- 节点报告 EVM 错误 → ContractExecutionError，并携带结构化字段
- raise_on_error=False → 失败位置返回 None，调用继续
- 网络/传输错误 → ContractCallServiceError
- 异常继承关系（catch 父类、互不包含）

"""
import eth_abi
import eth_abi.exceptions
import pytest
from unittest.mock import patch

from leafage import (
    ChainState,
    BlockNotFoundError,
    ContractCallError,
    ContractCallInvalidInputError,
    ContractCallServiceError,
    ContractExecutionError,
    ContractResultDecodeError,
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


def _encode_bytes32(value: bytes):
    return '0x' + eth_abi.encode(['bytes32'], [value.ljust(32, b'\x00')]).hex()


def _encode_string(value: str):
    return '0x' + eth_abi.encode(['string'], [value]).hex()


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


# ==================== 解码 & 重复 selector 探测 ====================

class TestContractResultDecode:
    """
    同一 selector 的多候选（输出类型探测）解码分组：
    - 组内候选「有效」= 解码成功 且（probe 组内还需）规范往返：re-encode 回原 raw
    - 组内有一个有效 → 无效兄弟静默 None（不抛，无视 raise_on_error）
    - 整组全无效 → raise_on_error=True 抛 ContractResultDecodeError；False → None
    - 落单调用不做往返校验：解码成功即返回；解码抛错才走无 winner 规则
    """

    def test_probe_one_candidate_wins_sibling_is_none(self):
        """合约返回 bytes32：probe string 抛错 → None；bytes32 命中"""
        cs = _make_chain_state_mock()
        raw = _encode_bytes32(b'PEPE')
        # 两个候选发的是同一 call，节点回同一份 raw（这里显式给两份相同结果）
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            name_str, name_b32 = (cs
                                  .contract(ADDR_A)
                                  .method('name()(string)', 'name()(bytes32)')
                                  .payload([], [])
                                  .values())

        assert name_str is None
        assert name_b32 == b'PEPE'.ljust(32, b'\x00')

    def test_probe_bytes32_accepts_extra_zero_tail(self):
        """合约返回 bytes32 后带额外 0：probe string 失败，bytes32 仍命中"""
        cs = _make_chain_state_mock()
        canonical_raw = eth_abi.encode(['bytes32'], [b'UNI-V1'.ljust(32, b'\x00')])
        raw = '0x' + (canonical_raw + b'\x00' * 64).hex()
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
            {'code': -39004, 'err': 'execution reverted', 'result': ''},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            name_str, name_b32, upper = (cs
                                         .contract(ADDR_A)
                                         .method('symbol()(string)', 'symbol()(bytes32)', 'SYMBOL()(string)')
                                         .payload([], [], [])
                                         .options(raise_on_error=False)
                                         .values())

        assert name_str is None
        assert name_b32 == b'UNI-V1'.ljust(32, b'\x00')
        assert upper is None

    def test_probe_rejects_extra_nonzero_tail(self):
        """额外尾巴有非 0 数据时仍拒绝，避免把动态类型误判成 bytes32"""
        cs = _make_chain_state_mock()
        canonical_raw = eth_abi.encode(['bytes32'], [b'UNI-V1'.ljust(32, b'\x00')])
        raw = '0x' + (canonical_raw + b'\x00' * 31 + b'\x01').hex()
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            name_str, name_b32 = (cs
                                  .contract(ADDR_A)
                                  .method('symbol()(string)', 'symbol()(bytes32)')
                                  .payload([], [])
                                  .options(raise_on_error=False)
                                  .values())

        assert name_str is None
        assert name_b32 is None

    def test_probe_bytes32_on_string_return_is_rejected_by_round_trip(self):
        """真实 USDC bug：合约返回 string，probe [bytes32, string] → bytes32 解出垃圾但往返失败 → None"""
        cs = _make_chain_state_mock()
        raw = _encode_string('USD Coin')  # 96 字节：offset + len + data
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            name_b32, name_str = (cs
                                  .contract(ADDR_A)
                                  .method('name()(bytes32)', 'name()(string)')
                                  .payload([], [])
                                  .values())

        # bytes32 解码不抛错（读了 offset 字），但 re-encode ≠ 96 字节 → 判无效 → None
        assert name_b32 is None
        assert name_str == 'USD Coin'

    def test_probe_same_width_types_all_return_values(self):
        """同宽度值类型不可约歧义：32 字节 word probe [uint256, bytes32, int256] → 全部有效返回"""
        cs = _make_chain_state_mock()
        raw = _encode_uint256(12345)
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            as_uint, as_b32, as_int = (cs
                                       .contract(ADDR_A)
                                       .method('v()(uint256)', 'v()(bytes32)', 'v()(int256)')
                                       .payload([], [], [])
                                       .values())

        assert as_uint == 12345
        assert as_int == 12345
        assert as_b32 == (12345).to_bytes(32, 'big')  # 全部返回，无 None

    def test_lone_call_skips_round_trip_returns_decoded_value(self):
        """落单调用不做往返校验：单独 probe bytes32 打到 string 返回 → 仍返回（垃圾）值，不判 None"""
        cs = _make_chain_state_mock()
        raw = _encode_string('USD Coin')
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            value, = (cs
                      .contract(ADDR_A)
                      .method('name()(bytes32)')
                      .payload([])
                      .values())

        # 单候选组不触发往返校验，解码成功（offset 字）即返回，非 None
        assert value == (32).to_bytes(32, 'big')

    def test_probe_winner_suppresses_sibling_even_when_raise_on_error_true(self):
        """默认 raise_on_error=True 下，组内有 winner 仍不为失败兄弟抛错"""
        cs = _make_chain_state_mock()
        raw = _encode_bytes32(b'X')
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            results = (cs
                       .contract(ADDR_A)
                       .method('name()(string)', 'name()(bytes32)')
                       .payload([], [])
                       .values())  # 不设 options，默认 raise_on_error=True

        assert results == [None, b'X'.ljust(32, b'\x00')]

    def test_probe_all_candidates_fail_raises_wrapped(self):
        """整组全败（raw 两种都解不了）→ 默认抛 ContractResultDecodeError，cause 为 eth_abi 异常"""
        cs = _make_chain_state_mock()
        raw = '0x00000004'  # 4 字节，string 和 bytes32 都解不了
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            with pytest.raises(ContractResultDecodeError) as exc_info:
                (cs
                 .contract(ADDR_A)
                 .method('name()(string)', 'name()(bytes32)')
                 .payload([], [])
                 .values())

        exc = exc_info.value
        assert isinstance(exc.__cause__, eth_abi.exceptions.DecodingError)
        assert exc.chain_id == 'eth'
        assert exc.raw_hex == '00000004'
        assert 'name()' in exc.method

    def test_probe_all_candidates_fail_returns_none_when_raise_false(self):
        """整组全败 + raise_on_error=False → 全 None"""
        cs = _make_chain_state_mock()
        raw = '0x00000004'
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': raw},
            {'code': 0, 'err': '', 'result': raw},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            results = (cs
                       .contract(ADDR_A)
                       .method('name()(string)', 'name()(bytes32)')
                       .payload([], [])
                       .options(raise_on_error=False)
                       .values())

        assert results == [None, None]

    def test_lone_decode_failure_raises_wrapped_by_default(self):
        """落单调用（无重复 selector）解码失败 → 默认抛包装错误，不再泄漏 eth_abi 异常"""
        cs = _make_chain_state_mock()
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': '0x00000004'},  # uint256 需要 32 字节
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            with pytest.raises(ContractResultDecodeError):
                (cs
                 .contract(ADDR_A)
                 .method('totalSupply()(uint256)')
                 .payload([])
                 .values())

    def test_lone_decode_failure_returns_none_when_raise_false(self):
        """落单解码失败 + raise_on_error=False → None（该 flag 现在覆盖本地解码）"""
        cs = _make_chain_state_mock()
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': '0x00000004'},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            result, = (cs
                       .contract(ADDR_A)
                       .method('totalSupply()(uint256)')
                       .payload([])
                       .options(raise_on_error=False)
                       .values())

        assert result is None

    def test_no_raw_eth_abi_exception_leaks(self):
        """解码异常绝不以 eth_abi 原类型冒给用户"""
        cs = _make_chain_state_mock()
        mock_result = _make_multicall_result([
            {'code': 0, 'err': '', 'result': '0x00000004'},
        ])

        with patch(PATCH_TARGET, return_value=mock_result):
            with pytest.raises(LeafageError):  # 是 SDK 错误，不是 eth_abi.exceptions.DecodingError
                (cs
                 .contract(ADDR_A)
                 .method('totalSupply()(uint256)')
                 .payload([])
                 .values())

    def test_duplicate_selector_grouping_across_chunk_boundary(self):
        """跨 20 分块边界的重复 selector 仍正确归组：把一对 name() 探测放在第 20/21 位"""
        cs = _make_chain_state_mock()

        # 前 20 个 totalSupply()（各自独立 call，uint256 正常），第 21、22 个是 name() 的 string/bytes32 探测。
        # 分块大小 20 → 第 21/22 落在第二块，验证归组不受分块影响。
        methods = ['totalSupply()(uint256)'] * 20 + ['name()(string)', 'name()(bytes32)']
        payloads = [[]] * 22
        name_raw = _encode_bytes32(b'TKN')
        results_list = (
            [{'code': 0, 'err': '', 'result': _encode_uint256(i)} for i in range(20)]
            + [{'code': 0, 'err': '', 'result': name_raw},
               {'code': 0, 'err': '', 'result': name_raw}]
        )

        # 真实后端每 20 个 call 一块、分次请求，故按 call_list 长度依序切片下发。
        state = {'offset': 0}

        def _chunked(*args, **kwargs):
            n = len(kwargs['call_list'])
            chunk = results_list[state['offset']:state['offset'] + n]
            state['offset'] += n
            return _make_multicall_result(chunk)

        with patch(PATCH_TARGET, side_effect=_chunked):
            values = (cs
                      .contract(ADDR_A)
                      .method(*methods)
                      .payload(*payloads)
                      .values())

        assert values[:20] == list(range(20))
        assert values[20] is None                              # string 探测未命中 → None（未抛）
        assert values[21] == b'TKN'.ljust(32, b'\x00')         # bytes32 命中


class TestContractResultDecodeErrorHierarchy:

    def test_decode_error_is_contract_call_error(self):
        assert issubclass(ContractResultDecodeError, ContractCallError)
        assert issubclass(ContractResultDecodeError, LeafageError)

    def test_decode_error_is_sibling_of_execution_and_service(self):
        assert not issubclass(ContractResultDecodeError, ContractExecutionError)
        assert not issubclass(ContractResultDecodeError, ContractCallServiceError)
        assert not issubclass(ContractExecutionError, ContractResultDecodeError)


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
