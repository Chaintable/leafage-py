import os
import threading
import time

import grpc

from web3 import Web3

from ._http_provider import CustomWeb3HTTPProvider
from ._grpc_provider import LeafageGRPCProvider
from ._grpc_client import connection

_DEFAULT_ENDPOINT = 'http://internal-chaintable-internal-rpc-proxy-259053057.ap-northeast-1.elb.amazonaws.com'
_ENDPOINT_OVERRIDE = os.environ.get('LEAFAGE_ENDPOINT')
LEAFAGE_ENDPOINT = _ENDPOINT_OVERRIDE or _DEFAULT_ENDPOINT

# Frozen compatibility routes for standalone HTTP and chains outside BlockDB.
# Register new chains in BlockDB instead of extending this snapshot.
EVM_CHAIN_IDS: dict[str, int] = {
    'eth': 1,
    'bsc': 56,
    'xdai': 100,
    'heco': 128,
    'matic': 137,
    'ftm': 250,
    'okt': 66,
    'avax': 43114,
    'op': 10,
    'arb': 42161,
    'celo': 42220,
    'movr': 1285,
    'cro': 25,
    'boba': 288,
    'metis': 1088,
    'btt': 199,
    'aurora': 1313161554,
    'mobm': 1284,
    'sbch': 10000,
    'fuse': 122,
    'hmy': 1666600000,
    'klay': 8217,
    'astar': 592,
    'palm': 11297108109,
    'sdn': 336,
    'iotx': 4689,
    'rsk': 30,
    'wan': 888,
    'kcc': 321,
    'sgb': 19,
    'evmos': 9001,
    'dfk': 53935,
    'tlos': 40,
    'swm': 73772,
    'nova': 42170,
    'canto': 7700,
    'doge': 2000,
    'kava': 2222,
    'step': 1234,
    'cfx': 1030,
    'mada': 2001,
    'brise': 32520,
    'ckb': 71402,
    'tomb': 6969,
    'era': 324,
    'ron': 2020,
    'pze': 1101,
    'eos': 17777,
    'core': 1116,
    'wemix': 1111,
    'etc': 61,
    'pls': 369,
    'flr': 14,
    'fsn': 32659,
    'mtr': 82,
    'rose': 42262,
    'oas': 248,
    'zora': 7777777,
    'base': 8453,
    'linea': 59144,
    'mnt': 5000,
    'tenet': 1559,
    'lyx': 42,
    'manta': 169,
    'scrl': 534352,
    'opbnb': 204,
    'loot': 5151706,
    'shib': 109,
    'pgn': 424,
    'fx': 530,
    'mode': 34443,
    'beam': 4337,
    'pego': 20201022,
    'fon': 201022,
    'zkfair': 42766,
    'neon': 245022934,
    'alot': 432204,
    'bfc': 3068,
    'xai': 660279,
    'hubble': 1992,
    'zeta': 7000,
    'rari': 1380012617,
    'dym': 1100,
    'merlin': 4200,
    'blast': 81457,
    'smr': 148,
    'iota': 8822,
    'platon': 210425,
    'rollux': 570,
    'sx': 416,
    'eon': 7332,
    'ulx': 1231,
    'map': 22776,
    'karak': 2410,
    'aze': 3776,
    'frax': 252,
    'lumio': 8866,
    'apex': 70700,
    'savm': 3109,
    'kroma': 255,
    'ela': 20,
    'bevm': 11501,
    'degen': 666666666,
    'zklink': 810180,
    'xlayer': 196,
    'itze': 13371,
    'btr': 200901,
    'b2': 223,
    'bob': 60808,
    'reya': 1729,
    'bb': 6001,
    'ailayer': 2649,
    'sanko': 1996,
    'taiko': 167000,
    'cyber': 7560,
    'sei': 1329,
    'a8': 888888888,
    'strax': 105105,
    'mint': 185,
    'chiliz': 88888,
    'dbk': 20240603,
    'real': 111188,
    'alienx': 10241024,
    'aura': 6322,
    'lyra': 957,
    'croze': 388,
    'ace': 648,
    'combo': 9980,
    'gravity': 1625,
    'lisk': 1135,
    'orderly': 291,
    'botanix': 3637,
    'hyper': 999,
    'hood': 4663,
    'sonic': 146,
    'ink': 57073,
    'monad': 143,
    'soneium': 1868,
    'uni': 130,
    'morph': 2818,
    'swell': 1923,
    'sophon': 50104,
    'bera': 80094,
    'story': 1514,
    'hemi': 43111,
    'plume': 98866,
    'plasma': 9745,
    'katana': 747474,
    'xrpl': 1440000,
    'g0': 16661,
    'xdc': 50,
    'citrea': 4114,
    'lens': 232,
    'world': 480,
    'kite': 2366,
    'abs': 2741,
    'arc': 5042,
    'rise': 4153,
    'ape': 33139,
    'elysium': 99901,
    'tempo': 4217,
    'stable': 988,
}

def _make_provider(num: int):
    if _ENDPOINT_OVERRIDE:
        return CustomWeb3HTTPProvider(endpoint_uri=f'{_ENDPOINT_OVERRIDE}/{num}')
    if connection.proxy_enabled():
        return LeafageGRPCProvider(chain_id=num)
    return CustomWeb3HTTPProvider(endpoint_uri=f'{_DEFAULT_ENDPOINT}/{num}')


def _list_chains():
    # Optional on standalone installations. Notebook already installs blockdb-py.
    try:
        import blockdb
    except ModuleNotFoundError as exc:
        if exc.name != 'blockdb':
            raise
        return []
    if not hasattr(blockdb, 'list_chains'):
        return []
    try:
        return blockdb.list_chains(None)
    except grpc.RpcError as exc:
        if exc.code() == grpc.StatusCode.UNIMPLEMENTED:
            return []
        raise


class _RegistryEndpoints:
    """Resolve names lazily, sharing one bounded snapshot across all proxy calls."""

    def __init__(self):
        self._lock = threading.Lock()
        self._expires = 0.0
        self._routes = {}
        self._providers = {}

    def _refresh(self):
        now = time.monotonic()
        if now < self._expires:
            return
        rows = _list_chains()
        registered = {row['id']: row['evm_chain_id'] for row in rows if 'evm_chain_id' in row}
        numbers = set(registered.values())
        routes = {name: num for name, num in EVM_CHAIN_IDS.items()
                  if name not in registered and num not in numbers}
        routes.update((name, num) for name, num in registered.items() if num > 0)
        self._providers = {name: w3 for name, w3 in self._providers.items()
                           if self._routes[name] == routes.get(name)}
        self._routes = routes
        self._expires = now + 60

    def __getitem__(self, chain_id: str) -> Web3:
        with self._lock:
            self._refresh()
            if chain_id not in self._providers:
                self._providers[chain_id] = Web3(provider=_make_provider(self._routes[chain_id]))
            return self._providers[chain_id]

    def __contains__(self, chain_id: str) -> bool:
        with self._lock:
            self._refresh()
            return chain_id in self._routes


# Keep the mutable dictionary expected by existing embedded runtimes.
if connection.proxy_enabled() and not _ENDPOINT_OVERRIDE:
    W3_DICT = _RegistryEndpoints()
else:
    W3_DICT = {name: Web3(provider=_make_provider(num)) for name, num in EVM_CHAIN_IDS.items()}
