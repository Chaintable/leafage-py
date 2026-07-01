import os
from functools import lru_cache

import grpc

# 与 blockdb-py / blockx-py 一致：
# 设了 PROXY_SOCKET_PATH（例如 /var/task/proxy.sock）即经该 UDS 走引擎 proxy
_PROXY_ENV = "PROXY_SOCKET_PATH"

# 与 blockdb-py / blockx-py 对齐
_MAX_MSG_BYTES = 64 * 1024 * 1024
_CHANNEL_OPTIONS = [
    ("grpc.max_receive_message_length", _MAX_MSG_BYTES),
    ("grpc.max_send_message_length", _MAX_MSG_BYTES),
]

_logged = False


def proxy_socket_path() -> str | None:
    return os.environ.get(_PROXY_ENV)


def proxy_enabled() -> bool:
    return bool(proxy_socket_path())


def _log_route(target: str) -> None:
    global _logged
    if _logged:
        return
    _logged = True
    print(f"[leafage] channel via=proxy(UDS) target={target}", flush=True)


@lru_cache(maxsize=None)
def _channel(target: str) -> "grpc.Channel":
    return grpc.insecure_channel(target, options=_CHANNEL_OPTIONS)


def leafage_channel() -> "grpc.Channel":
    sock = proxy_socket_path()
    if not sock:
        raise RuntimeError(
            "PROXY_SOCKET_PATH 未设置，无法经 UDS 连接 leafage proxy"
        )
    target = f"unix:{sock}"
    _log_route(target)
    return _channel(target)
