def pytest_configure(config):
    config.addinivalue_line(
        'markers',
        'integration: tests hitting real RPC (network-dependent, requires LEAFAGE_ENDPOINT reachability)',
    )
