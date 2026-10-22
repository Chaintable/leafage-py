"""The memoised call-building steps answer exactly what the libraries do."""

import eth_abi
import eth_utils
import pytest
from web3 import Web3

from leafage import _abi_cache
from leafage._call import Call
from leafage._call import _MethodSignature, is_hexstr, parse_method_signature
from leafage import _client
from leafage._errors import ContractCallInvalidInputError, ContractResultDecodeError
from leafage._evm import EVM

ADDR = '0x1f98431c8ad98523631ae4a59f267346ea31f984'
CHECKSUMMED = '0x1F98431c8aD98523631AE4a59f267346ea31F984'


def test_signature_is_parsed_once_and_shared():
    a = parse_method_signature('balanceOf(address)(uint256)')
    b = parse_method_signature('balanceOf(address)(uint256)')
    assert a is b
    assert a.input_abi == ('address',) and a.output_abi == ('uint256',)
    assert a.selector_hex == eth_utils.keccak(text='balanceOf(address)')[:4].hex() == '70a08231'
    assert a.valid_func_name


def test_malformed_signature_raises_every_time():
    for _ in range(2):
        with pytest.raises(ValueError):
            parse_method_signature('no_parens')
    with pytest.raises(AttributeError):
        parse_method_signature(123)


@pytest.mark.parametrize('method,args', [
    ('balanceOf(address)(uint256)', [ADDR]),
    ('balanceOf(address)(uint256)', [CHECKSUMMED]),
    ('allowance(address,address)(uint256)', [ADDR, ADDR]),
    ('positions(uint256)(uint96)', [12345]),
    ('getReserves()(uint112,uint112,uint32)', []),
    ('f(bool,bytes32,string)()', [True, b'\x01' * 32, 'hello']),
    ('g(uint256[])()', [[1, 2, 3]]),                      # array: uncached path
    ('h((address,uint256))()', [(ADDR, 7)]),               # struct: uncached path
])
def test_encode_matches_eth_abi(method, args):
    sig = parse_method_signature(method)
    for _ in range(2):  # miss, then hit
        assert _abi_cache.encode(sig, args) == eth_abi.encode(sig.input_abi, args)


def test_encode_keys_values_by_exact_type():
    sig = parse_method_signature('f(uint256)()')
    assert _abi_cache.encode(sig, [1]) == eth_abi.encode(['uint256'], [1])
    # True == 1 and hashes alike, but eth_abi refuses a bool for a uint: the
    # cached encoding of 1 must not answer for it.
    with pytest.raises(Exception):
        eth_abi.encode(['uint256'], [True])
    with pytest.raises(Exception):
        _abi_cache.encode(sig, [True])


def test_encode_errors_are_not_cached():
    sig = parse_method_signature('f(uint8)()')
    for _ in range(2):
        with pytest.raises(Exception):
            _abi_cache.encode(sig, [256])


def test_decode_matches_eth_abi_and_bypasses_long_results():
    sig = parse_method_signature('slot0()(uint160,int24,uint16,uint16,uint16,uint8,bool)')
    raw = eth_abi.encode(sig.output_abi, [2 ** 96, -887272, 1, 2, 3, 4, True])
    for _ in range(2):
        assert _abi_cache.decode(sig, raw) == eth_abi.decode(sig.output_abi, raw)
    many = parse_method_signature('f()(uint256[])')
    raw = eth_abi.encode(['uint256[]'], [list(range(100))])
    assert len(raw) > _abi_cache._MAX_CACHED_RESULT_BYTES
    assert _abi_cache.decode(many, raw) == eth_abi.decode(['uint256[]'], raw)


def test_checksum_matches_web3():
    for value in (ADDR, CHECKSUMMED, ADDR.upper().replace('0X', '0x')):
        for _ in range(2):
            assert _abi_cache.checksum_address(value) == Web3.to_checksum_address(value) == CHECKSUMMED
    raw = bytes.fromhex(ADDR[2:])
    assert _abi_cache.checksum_address(raw) == CHECKSUMMED
    for _ in range(2):
        with pytest.raises(ValueError):
            _abi_cache.checksum_address('0x1234')


def test_call_payload_unchanged():
    def reference(contract, method, args):
        sig = _MethodSignature(method)
        selector = eth_utils.keccak(text=sig.func_name + sig.input)[:4]
        return f'0x{selector.hex()}{eth_abi.encode(sig.input_abi, args).hex()}'

    for method, args in (
        ('balanceOf(address)(uint256)', [ADDR]),
        ('getReserves()(uint112,uint112,uint32)', []),
        ('g(uint256[])()', [[1, 2, 3]]),
    ):
        for _ in range(2):
            call = Call(ADDR, method, args)
            assert call._call_payload == {
                'from': '0x0000000000000000000000000000000000000000',
                'to': ADDR,
                'input': reference(ADDR, method, args),
            }


def test_call_rejects_bad_method_and_args():
    with pytest.raises(ContractCallInvalidInputError):
        Call(ADDR, '1bad(address)(uint256)', [ADDR])
    for _ in range(2):
        with pytest.raises(ContractCallInvalidInputError):
            Call(ADDR, 'balanceOf(address)(uint256)', ['not an address'])


def test_call_args_mutation_after_construction_does_not_change_call():
    args = [ADDR]
    call = Call(ADDR, 'balanceOf(address)(uint256)', args)
    before = dict(call._call_payload)
    args[0] = CHECKSUMMED.replace('1F9', '2F9')
    assert call._call_payload == before


@pytest.mark.parametrize('value,bytes_len,expected', [
    (ADDR, 20, True),
    (CHECKSUMMED, 20, True),
    (ADDR[:-1], 20, False),
    (ADDR + '0', 20, False),
    ('0x', None, True),
    ('0xzz', None, False),
    (b'0x00', None, False),
    ('0x0a', True, True),       # bytes_len=True is an int 1, as before
    ('0x' + '١' * 40, 20, True),  # \d matches any Unicode digit, as before
])
def test_is_hexstr_semantics(value, bytes_len, expected):
    assert is_hexstr(value, bytes_len=bytes_len) is expected


def test_long_signature_is_not_kept():
    long_name = 'f' + 'a' * 1000 + '()()'
    a = parse_method_signature(long_name)
    b = parse_method_signature(long_name)
    assert a is not b and a.func_name == b.func_name


def test_is_hexstr_rejects_non_str_before_compiling():
    assert is_hexstr(None, bytes_len=2 ** 32) is False
    assert is_hexstr(123, bytes_len=20) is False


def test_tuple_args_reach_the_encoder_as_a_tuple():
    sig = parse_method_signature('f(uint256,uint256)()')
    for args in ((1,), [1]):
        with pytest.raises(Exception) as cached:
            _abi_cache.encode(sig, args)
        with pytest.raises(Exception) as direct:
            eth_abi.encode(list(sig.input_abi), args)
        assert type(cached.value) is type(direct.value)
        assert str(cached.value) == str(direct.value)


def test_decode_error_output_abi_cannot_change_later_calls(monkeypatch):
    """A caller editing an exception's output_abi must not reach the shared signature."""
    method = 'name()(string)'
    long_text = 'x' * 1024
    answers = iter([
        '0x',                                              # undecodable: raises
        '0x' + eth_abi.encode(['string'], [long_text]).hex(),  # > 1024 bytes: uncached decode
    ])

    def fake_request(chain_id, method, params):
        return {'stats': {'block_hash': '0x' + 'ab' * 32},
                'results': [{'code': 0, 'err': '', 'result': next(answers)}]}

    monkeypatch.setattr(_client, '_request', fake_request)
    evm = EVM('eth')
    with pytest.raises(ContractResultDecodeError) as exc_info:
        evm.call(ADDR, method, [])
    assert exc_info.value.output_abi == ['string']
    exc_info.value.output_abi[:] = ['uint256']
    assert evm.call(ADDR, method, []) == long_text


def test_shared_signature_refuses_writes():
    call = Call(ADDR, 'f()(uint256)')
    sig = call._method_signature
    for name in ('output_abi', 'input_abi', 'selector_hex', 'new_attr'):
        with pytest.raises(AttributeError):
            setattr(sig, name, ('int256',))
    with pytest.raises(AttributeError):
        del sig.output_abi
    assert Call(ADDR, 'f()(uint256)')._method_signature.output_abi == ('uint256',)


def test_dynamic_outputs_are_decoded_without_the_cache():
    w = lambda n: n.to_bytes(32, 'big')
    sig = parse_method_signature('f()(' + 'uint256' + '[]' * 8 + ')')
    assert not sig.decode_cacheable
    raw = w(32) + (w(3) + w(96) * 3) * 7 + w(1) + w(2 ** 255)
    before = _abi_cache._decode_cached.cache_info().currsize
    assert _abi_cache.decode(sig, raw) == eth_abi.decode(list(sig.output_abi), raw)
    assert _abi_cache._decode_cached.cache_info().currsize == before
    static = parse_method_signature('g()(uint256,(address,bool),bytes32[2])')
    assert static.decode_cacheable


def test_is_hexstr_unhashable_int_subclass():
    class Length(int):
        __hash__ = None

    assert is_hexstr('0x00', Length(1)) is True


def test_shared_signature_has_no_instance_dict_or_parser_nodes():
    sig = parse_method_signature('first(uint256)()')
    assert not hasattr(sig, '__dict__')
    assert not hasattr(sig, 'input_components')


def test_repeated_evm_calls_use_abi_caches_and_still_request_each_time(monkeypatch):
    requests = []
    raw = '0x' + eth_abi.encode(['uint256'], [123]).hex()

    def fake_request(chain_id, method, params):
        requests.append((chain_id, method, params))
        return {'stats': {'block_hash': '0x' + 'ab' * 32},
                'results': [{'code': 0, 'err': '', 'result': raw}]}

    monkeypatch.setattr(_client, '_request', fake_request)
    evm = EVM('eth')
    assert evm.call(ADDR, 'balanceOf(address)(uint256)', [ADDR]) == 123
    encode_hits = _abi_cache._encode_cached.cache_info().hits
    decode_hits = _abi_cache._decode_cached.cache_info().hits
    assert evm.call(ADDR, 'balanceOf(address)(uint256)', [ADDR]) == 123
    assert _abi_cache._encode_cached.cache_info().hits == encode_hits + 1
    assert _abi_cache._decode_cached.cache_info().hits == decode_hits + 1
    assert len(requests) == 2
    assert requests[0][1] == requests[1][1] == 'contractMultiCall'
    assert requests[0][2][0] == requests[1][2][0]
