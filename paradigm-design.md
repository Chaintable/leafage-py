## sdk 主流设计范式
1. 扁平，工具集型：requests 风格
import requests
requests.get(url)
requests.post(url)
requests.Session()
requests.exceptions.HTTPError  # 异常单独成一个模块

特点:
- 把所有公开API全部导出到顶层 __init__.py
- 函数为主 + 几个核心类
- 异常类放在固定子模块 requests.exceptions，不多的话也可以放在顶层
- 内部实现全用 _ 前缀私有化
2. 结构化，工具组型：numpy / pandas 风格
  是 requests 风格的扩展版
import numpy as np
np.array([1,2,3])         # 顶层放最常用的
np.linalg.inv(m)          # 子包需要显式 import
np.random.rand(10)

特点:
- 顶层 + 多个功能领域的子包
- 子包之间功能正交，包名本身就是 专有术语
3. Client-Class-First 型，一切都是client实例：boto3 / Anthropic 风格
from anthropic import Anthropic
client = Anthropic()
client.messages.create(...)
client.beta.messages.batches.create(...)

特点:
- 顶层只暴露1~2个 Client类 + 类相关异常
- 内部实现全用 _ 前缀私有化
- 命名空间靠 client 实例的属性树（client.messages, client.beta.tools）扩展，不靠Python包结构
- 天然支持多实例/多配置client
4. 资源-Action 模式（仿Rest式）：stripe 风格
  是Client-Class-First风格的简化版，相当于仅单例模式
import stripe
stripe.api_key = "..."
stripe.Customer.create(...)
stripe.PaymentIntent.retrieve(...)

特点:
- 命名空间和子包结构就代表资源关系，相当于把模块对象作为单例
- 每个资源类带CRUD方法（Action）

## leafage SDK 范式选择
**leafage SDK 应该采用范式1，requests风格**
- leafage 代表通用节点访问，在绝大部分场景，不需要 多租户 多配置 多状态
- API总数较少，不需要分成numpy一样的工具组
### 为什么不应该采用 Anthropic风格？
Anthropic有超多API。
Anthropic有多租户，多个 api_key、多个 base_url、多个 organization，所以 client 必须可多例。
Anthropic有同步/异步/流式 多套接口，多种重试策略，多种模型等，配置组合维度非常多。
和我们场景完全不一样。我们就1个配置 block id。
### Python 标准库，面对我们类似的场景怎么选择的？
- sqlite3：范式1
- http.client：范式1
- concurrent.futures：范式1
- logging：范式1

入口处：重要函数 + 类或工厂函数
命名空间深度：非常克制，几乎没有子包
异常：全部顶层平铺，很少有塞进 errors 子模块
方法树：实例方法直接挂在 client 上，不做 conn.executor.execute() 这种 namespacing

## leafage 布局
leafage
- __init__.py
```
from ._chain import ChainState
from ._errors import *
__all__ = [
    "ChainState",
    "LeafageError", "BlockNotFoundError",
    "ContractCallError", "ContractCallInvalidInputError",
    "ContractExecutionError", "ContractCallServiceError",
]
```
- _client.py -- 底层通用节点api，没必要弄成 LeafageClient Class，它没有任何状态和配置，没有对象化价值
  - def contract_multicall
  - def get_block_latest
  - .... 
- _errors.py -- 所有异常
- _chain.py -- ChainState实现
- _call_builder.py -- ContractCallBuilder实现
- _endpoints.py -- W3_DICT、EVM_CHAIN_IDS配置
- _http_provider.py -- W3CustomHTTPProvider实现

## 用户使用 

```
import logging
from leafage import ChainState, BlockNotFoundError
from chaintable.utils import hash_md5

logger = logging.getLogger('balance.parse.uniswap2.liquidity')

def _(chain_id, block_id, contract, user_addr):
    pool_id = contract['id']
    try:
        chain_state = ChainState(chain_id, block_id)
    except BlockNotFoundError as exc:
        logger.error(f'{exc} {chain_id} {block_id}')  # 仅演示 实际不会在解析函数中捕获
        raise exc

    token0_id, token1_id, reserves, total_supply, balance = (
        chain_state
        .contract(pool_id)
        .method(
            'token0()(address)',
            'token1()(address)',
            'getReserves()(uint112,uint112,uint32)',
            'totalSupply()(uint256)',
            'balanceOf(address)(uint256)',
        )
        .payload( [], [], [], [], [user_addr], )
        .values()
    )
    token0_raw_amount, token1_raw_amount, *_ = reserves
    supply_raw_amount0 = balance / total_supply * token0_raw_amount
    supply_raw_amount1 = balance / total_supply * token1_raw_amount

    raw_position = {
        'index': 'liquidity',
        'type': 'liquidity',
        'withdraw_actions': [],
        'supply_token_list': [
            {   'id': token0_id,
                'raw_amount': int(supply_raw_amount0),
                'withdraw_action': None, },
            {   'id': token1_id,
                'raw_amount': int(supply_raw_amount1),
                'withdraw_action': None, },
        ],
        'reward_token_list': [],
    }
    return {
        'id': hash_md5(pool_id, user_addr),
        'pool_id': pool_id,
        'owner': user_addr,
        'function_id': None,
        'raw_positions': [raw_position],
    }
```

对于高级用户，需要用到底层 contract_multicall 接口。直接让它 
from leafage import _client
这类人是非常非常少的。除了debug基本不会有人用。
