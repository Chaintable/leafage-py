from leafage._endpoints import EVM_CHAIN_IDS, W3_DICT


def test_hyper_endpoint_is_registered():
    assert EVM_CHAIN_IDS['hyper'] == 999
    assert 'hyper' in W3_DICT
