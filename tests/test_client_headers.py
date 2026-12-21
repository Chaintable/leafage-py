"""Unit tests for Leafage HTTP load-shedding headers."""
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from leafage import _client


def test_headers_defaults_to_medium_priority_and_zero_retries():
    before = int(datetime.now(UTC).timestamp())
    headers = _client._headers()
    after = int(datetime.now(UTC).timestamp())

    assert headers['x-load-priority'] == 'medium'
    assert headers['x-load-retries'] == '0'
    deadline = int(headers['x-load-deadline'])
    assert before + 10 <= deadline <= after + 10


def test_headers_accepts_explicit_retry_count_and_clamps_negative():
    assert _client._headers(retries=2)['x-load-retries'] == '2'
    assert _client._headers(retries=-1)['x-load-retries'] == '0'


def test_request_sends_valid_load_headers():
    provider = MagicMock()
    provider.make_request.return_value = {'result': {'number': 1}}
    w3 = MagicMock(provider=provider)

    with patch.dict(_client.W3_DICT, {'eth': w3}):
        result = _client._request('eth', 'getLatestBlock', [])

    assert result == {'number': 1}
    provider.make_request.assert_called_once()
    headers = provider.make_request.call_args.kwargs['headers']
    assert headers['x-load-priority'] == 'medium'
    assert headers['x-load-retries'] == '0'
    assert headers['x-load-deadline'].isdigit()
