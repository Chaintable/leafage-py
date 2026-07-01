"""web3 provider，将 JSON-RPC 经 UDS gRPC proxy 送出（notebook 沙箱内使用）.

与 CustomWeb3HTTPProvider 的 make_request 签名保持一致，是 W3_DICT 里的 drop-in
替代：不同点仅在于不发 HTTP POST，而是把编码后的 JSON-RPC body 包进
leafage.Call(chain_id, json)，经 PROXY_SOCKET_PATH 指向的 UDS 打到引擎 proxy，
由 proxy 转发到对应链的 web3 节点。

沙箱外（未设 PROXY_SOCKET_PATH）不会用到本 provider —— 由 _endpoints.py 决定
用 HTTP 还是本 gRPC provider。
"""

from web3.providers import JSONBaseProvider
from web3.types import (
    RPCEndpoint,
    RPCResponse,
)

# 先 import _grpc_client 触发 sys.path 注入，再裸名 import 生成的 pb2（protoc 默认风格）。
from ._grpc_client import connection  # noqa: E402

import leafage_pb2  # noqa: E402
import leafage_pb2_grpc  # noqa: E402


def _to_metadata(headers: dict[str, str] | None):
    """把 HTTP 风格 headers 转成 gRPC metadata。

    proxy 服务端从 gRPC metadata 读取 x-load-deadline 并透传给上游 web3 节点
    （见 emulator/proxy/ingress/internal/leafage/server.go）。gRPC metadata key
    必须为小写 ASCII，这里统一 lower()；全部透传，保持与 HTTP 头一致的语义。
    """
    if not headers:
        return ()
    return tuple((k.lower(), str(v)) for k, v in headers.items())


class LeafageGRPCProvider(JSONBaseProvider):
    """经 UDS gRPC proxy 收发 JSON-RPC 的 web3 provider。"""

    def __init__(self, chain_id: int, **kwargs):
        super().__init__(**kwargs)
        self._chain_id = int(chain_id)
        self._stub = None

    def _get_stub(self):
        if self._stub is None:
            self._stub = leafage_pb2_grpc.LeafageStub(connection.leafage_channel())
        return self._stub

    def make_request(
            self,
            method: RPCEndpoint,
            params,
            headers: dict[str, str] | None = None,
    ) -> RPCResponse:
        self.logger.debug(
            f"Making request gRPC(UDS). chain_id: {self._chain_id}, Method: {method}"
        )
        request_data = self.encode_rpc_request(method, params)  # bytes: JSON-RPC body

        grpc_response = self._get_stub().Call(
            leafage_pb2.CallRequest(chain_id=self._chain_id, json=request_data),
            metadata=_to_metadata(headers),
        )

        response = self.decode_rpc_response(grpc_response.json)
        self.logger.debug(
            f"Getting response gRPC(UDS). chain_id: {self._chain_id}, "
            f"Method: {method}, Response: {response}"
        )
        return response
