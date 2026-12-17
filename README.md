# leafage-py
leafage python sdk

```python
from leafage import EVM, Call

evm = EVM(chain_id, block_id)

block = evm.get_block_by_id(block_id)
block = evm.get_block_by_height(block_height)
block = evm.get_latest_block()
exists = evm.block_exists()

balance = evm.get_balance(owner)  # int, wei
nonce = evm.get_nonce(owner)  # int, at the instance's block
code = evm.get_code(token)  # 0x-prefixed bytecode, or "0x"
raw = evm.get_storage(token)  # slot 0, 0x-prefixed 32-byte value
raw = evm.get_storage(token, 5)
raw = evm.get_storage(token, "0x5")  # equivalent to 5

balance = evm.call(token, 'balanceOf(address)(uint256)', [owner])
supply = evm.call(token, 'totalSupply()(uint256)')

calls = [
    Call(token_a, 'balanceOf(address)(uint256)', [owner], from_addr=sender),
    Call(token_b, 'totalSupply()(uint256)'),
]
results = evm.call_many(calls)  # Default: raise on failure
# Alternatively, tolerate individual failures:
results = evm.call_many(calls, raise_on_error=False)
```

`Call` validates and encodes its arguments locally without making a request.
Omitted arguments mean an empty argument list; the default sender is the zero
address. The description can be reused with different EVM instances. Each
`call_many` invocation executes again, subject to the existing server cache.

Results preserve input order. A single ABI output is unwrapped, multiple outputs
return a tuple, and no outputs return `()`. Every call is decoded independently;
the new API does not implicitly probe alternative output types. By default,
`call_many` raises `ContractExecutionError` / `ContractResultDecodeError` on
individual failures. These errors carry `call_index` and `call_payload`. With
`raise_on_error=False`, individual execution/decode failures return `None` at
their input positions; successful values are unchanged. Input errors, missing
blocks, transport errors and service errors always raise, even in
tolerant mode. `EVM.call()` always raises on failure. The SDK relies on the
server for response structure and result completeness.
In strict mode, the server may stop a chunk at the first execution failure.

An empty batch returns `[]` without a request. Batches use at most 20 calls per
RPC. With `block_id='latest'`, subsequent chunks use the block hash returned by
the first chunk. Querying another block does not change the instance's block.
`block_exists()` delegates to the server's `blockIsValid` endpoint.
Its result and errors are propagated unchanged.

`set_block_overrides`, `get_block_overrides`, `set_state_overrides`, and
`get_state_overrides` retain their existing behavior. Overrides affect only
contract calls, not block/account/storage queries. Each batch execution takes
a snapshot of the current overrides.

`ChainState` and its fluent contract builder have been removed. Use `EVM` for
queries and `Call` with `EVM.call_many()` for batches. `EVM.get_nonce()` queries
the instance's block; use `EVM(chain_id)` to query `latest`. Calls decode only
their declared output types; callers must handle alternative output types
explicitly.

### EVM network IDs

Notebook proxy calls resolve short chain names through `blockdb.list_chains(None)` on first use and refresh the snapshot after 60 seconds. Each positive `evm_chain_id` selects a node regardless of the table lifecycle state. A registered name without a positive ID cannot route. Registry transport failures propagate to the caller.

The original mapping remains available to standalone HTTP clients, explicit `LEAFAGE_ENDPOINT` overrides, older SDKs without the registry field and unregistered networks whose number is not claimed by another chain. Add new proxy routes in BlockDB. BlockX supplies its own provider through the host bridge.
