import os

from web3 import Web3

from ._http_provider import CustomWeb3HTTPProvider
from ._grpc_provider import LeafageGRPCProvider
from ._grpc_client import connection

# 直连 web3 节点的默认 endpoint（沙箱外、且用户未显式指定时使用）。
_DEFAULT_ENDPOINT = 'http://internal-chaintable-nodex-rpc-proxy-alb-604841886.ap-northeast-1.elb.amazonaws.com'

# 用户显式指定的 endpoint（例如第三方 w3 RPC）。设置了就优先直连它，
# 即使在沙箱内也不走 proxy —— 对应 "http 服务器既能用 uds 又能 tcp"。
_ENDPOINT_OVERRIDE = os.environ.get('LEAFAGE_ENDPOINT')

# 保留旧名，兼容其它模块 / 外部引用；等于实际生效的 HTTP base（override 优先）。
LEAFAGE_ENDPOINT = _ENDPOINT_OVERRIDE or _DEFAULT_ENDPOINT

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
}

def _make_provider(num: int):
    """按运行环境选 provider。优先级：

      用户显式 LEAFAGE_ENDPOINT（直连 HTTP，第三方 RPC 也走这）
      > PROXY_SOCKET_PATH 存在（沙箱内经 UDS gRPC proxy）
      > 默认 endpoint（直连 HTTP）

    与 blockdb-py / blockx-py 一致：只要 proxy 的 UDS 存在就默认走 proxy，
    用户无需任何额外设置（沙箱引擎已提前注入 PROXY_SOCKET_PATH）。
    """
    if _ENDPOINT_OVERRIDE:
        return CustomWeb3HTTPProvider(endpoint_uri=f'{_ENDPOINT_OVERRIDE}/{num}')
    if connection.proxy_enabled():
        return LeafageGRPCProvider(chain_id=num)
    return CustomWeb3HTTPProvider(endpoint_uri=f'{_DEFAULT_ENDPOINT}/{num}')


W3_DICT: dict[str, Web3] = {
    chain_id: Web3(provider=_make_provider(num))
    for chain_id, num in EVM_CHAIN_IDS.items()
}
