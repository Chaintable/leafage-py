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
    if not headers:
        return ()
    return tuple((k.lower(), str(v)) for k, v in headers.items())


class LeafageGRPCProvider(JSONBaseProvider):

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
