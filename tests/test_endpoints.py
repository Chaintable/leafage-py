from leafage._endpoints import EVM_CHAIN_IDS, W3_DICT


def test_hyper_endpoint_is_registered():
    assert EVM_CHAIN_IDS['hyper'] == 999
    assert 'hyper' in W3_DICT


def test_proxy_routes_refresh_without_recreating_unchanged_providers(monkeypatch):
    from leafage import _endpoints as endpoints

    monkeypatch.setattr(endpoints, '_ENDPOINT_OVERRIDE', None)
    monkeypatch.setattr(endpoints.connection, 'proxy_enabled', lambda: True)
    now = [1.0]
    monkeypatch.setattr(endpoints.time, 'monotonic', lambda: now[0])
    rows = [{'id': 'custom', 'evm_chain_id': 11297108109}, {'id': 'eth', 'evm_chain_id': 77}]
    calls = []
    monkeypatch.setattr(endpoints, '_list_chains', lambda: calls.append(1) or rows)
    routes = endpoints._RegistryEndpoints()
    assert not calls
    first = routes['custom']
    assert first.provider._chain_id == 11297108109
    assert routes['eth'].provider._chain_id == 77
    assert routes['rise'].provider._chain_id == 4153
    assert len(calls) == 1
    rows[1]['evm_chain_id'] = 78
    now[0] += 61
    assert routes['custom'] is first
    assert routes['eth'].provider._chain_id == 78
    assert len(calls) == 2


def test_no_route_for_zero_or_reassigned_network(monkeypatch):
    import pytest
    from leafage import _endpoints as endpoints

    monkeypatch.setattr(endpoints, '_list_chains', lambda: [
        {'id': 'new', 'evm_chain_id': 1}, {'id': 'stable', 'evm_chain_id': 0},
    ])
    routes = endpoints._RegistryEndpoints()
    for name in ('stable', 'eth', 'missing'):
        assert name not in routes
        with pytest.raises(KeyError):
            routes[name]


def test_old_sdk_and_metadata_error(monkeypatch):
    import sys
    from types import SimpleNamespace
    import grpc
    import pytest
    from leafage import _endpoints as endpoints

    calls = []
    monkeypatch.setitem(sys.modules, 'blockdb', SimpleNamespace(
        list_chains=lambda state: calls.append(state) or [{'id': 'eth'}]))
    assert 'eth' in endpoints._RegistryEndpoints()
    assert calls == [None]

    class Unavailable(grpc.RpcError):
        def code(self):
            return grpc.StatusCode.UNAVAILABLE

    def fail(state):
        raise Unavailable()

    monkeypatch.setitem(sys.modules, 'blockdb', SimpleNamespace(list_chains=fail))
    with pytest.raises(Unavailable):
        endpoints._RegistryEndpoints()['eth']
