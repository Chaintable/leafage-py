"""gRPC channel 工厂（leafage → notebook 执行引擎 proxy）.

链路：sdk --UDS--> proxy --HTTP--> web3 JSON-RPC 节点。

leafage 只有一个 gRPC service（leafage.Leafage/Call），所有链共用同一个 UDS
socket 打到 proxy，proxy 再按 CallRequest.chain_id 转发到对应链的 JSON-RPC
节点。这点比 blockdb（多 service 多 ELB）简单：这里只需拨一个 target。

是否走 proxy 由 PROXY_SOCKET_PATH 决定（notebook 沙箱内由引擎注入）：设置了就走
UDS proxy，没设置就直连 web3 节点（见 leafage/_endpoints.py 的 provider 选择）。
"""

import os
from functools import lru_cache

import grpc

# 与 blockdb-py / blockx-py 一致：设了 PROXY_SOCKET_PATH（例如 /var/task/proxy.sock）
# 即经该 UDS 走引擎 proxy。所有 emulator proxy 服务（blockdb / blockx / leafage …）
# 共用同一个 socket，按 gRPC 方法路径区分。
_PROXY_ENV = "PROXY_SOCKET_PATH"

# gRPC 默认 max_receive_message_length = 4MB。contractMultiCall 这类批量调用的
# 请求/响应可能较大，统一抬到 64MB（与 blockdb-py / blockx-py 对齐）。
_MAX_MSG_BYTES = 64 * 1024 * 1024
_CHANNEL_OPTIONS = [
    ("grpc.max_receive_message_length", _MAX_MSG_BYTES),
    ("grpc.max_send_message_length", _MAX_MSG_BYTES),
]

_logged = False


def proxy_socket_path() -> str | None:
    """返回 PROXY_SOCKET_PATH（未设置则 None）。"""
    return os.environ.get(_PROXY_ENV)


def proxy_enabled() -> bool:
    """沙箱内 proxy 是否可用（即是否设置了 PROXY_SOCKET_PATH）。"""
    return bool(proxy_socket_path())


def _log_route(target: str) -> None:
    global _logged
    if _logged:
        return
    _logged = True
    print(f"[leafage] channel via=proxy(UDS) target={target}", flush=True)


@lru_cache(maxsize=None)
def _channel(target: str) -> "grpc.Channel":
    """按 target 缓存并复用 gRPC channel。

    channel 线程安全、设计为长期共享；不缓存会导致每次 RPC 反复建/弃 channel，
    拉起销毁 C-core 后台 polling 线程、CPU 飙高（与 blockx-py 同理）。
    """
    return grpc.insecure_channel(target, options=_CHANNEL_OPTIONS)


def leafage_channel() -> "grpc.Channel":
    """连引擎 proxy 的 leafage service（经 UDS）。

    仅在 proxy_enabled() 为真时调用（provider 选择已保证这一点）。
    """
    sock = proxy_socket_path()
    if not sock:
        raise RuntimeError(
            "PROXY_SOCKET_PATH 未设置，无法经 UDS 连接 leafage proxy"
        )
    target = f"unix:{sock}"
    _log_route(target)
    return _channel(target)
