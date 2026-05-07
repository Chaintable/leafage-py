from web3 import HTTPProvider
from web3.types import (
    RPCEndpoint,
    RPCResponse,
)


class CustomWeb3HTTPProvider(HTTPProvider):
    def make_request(
            self,
            method: RPCEndpoint,
            params,
            headers: dict[str, str] | None = None,
    ) -> RPCResponse:
        self.logger.debug(
            f"Making request HTTP. URI: {self.endpoint_uri}, Method: {method}"
        )
        request_data = self.encode_rpc_request(method, params)

        request_kwargs = dict(self.get_request_kwargs())
        current_headers = request_kwargs.get("headers", {})
        if current_headers:
            current_headers.update(headers or {})
        request_kwargs["headers"] = current_headers
        raw_response = self._request_session_manager.make_post_request(
            self.endpoint_uri,
            request_data,
            **request_kwargs,
        )

        response = self.decode_rpc_response(raw_response)
        self.logger.debug(
            f"Getting response HTTP. URI: {self.endpoint_uri}, "
            f"Method: {method}, Response: {response}"
        )
        return response
