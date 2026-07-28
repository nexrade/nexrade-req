"""Tests for the auto_mode failover feature.

The client inspects every relay response for rate-limit signals and
transparently flips into "direct mode" (skipping the relay) until a
cooldown indicated by ``Retry-After`` elapses.
"""
import time
import unittest.mock as m

import nexrade_req as req
from nexrade_req import core as core_mod


class _FakeResp:
    """Mimics enough of pyureq's Response for the routing-decision path."""

    def __init__(self, status=200, content=b'{}', headers=None):
        self.status_code = status
        self.content = content
        self.headers = headers if headers is not None else {}


def _patch_session(client, resp):
    """Wire ``client`` to return ``resp`` from any underlying request."""
    fake_session = m.MagicMock()
    fake_session.request = m.MagicMock(return_value=resp)
    # Per-instance session in the new design — patch the client's own
    # session attribute, not a global one.
    client._session = fake_session
    return fake_session


def test_auto_mode_defaults_off():
    """auto_mode=False is the documented default; no per-call learning."""
    c = req.Client(api_key="k", auto_mode=False)
    assert c.auto_mode is False
    assert c.mode == "relay"
    assert c.cooldown_remaining == 0.0


def test_auto_mode_initial_state_is_relay():
    """auto_mode=True starts in relay with no active cooldown."""
    c = req.Client(api_key="k", auto_mode=True)
    assert c.auto_mode is True
    assert c.mode == "relay"
    assert c.cooldown_remaining == 0.0


def test_429_response_flips_to_direct_with_retry_after():
    """HTTP 429 + Retry-After: 30 → direct mode for ~30s."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    _patch_session(c, _FakeResp(status=429, headers={"Retry-After": "30"}))
    c.get("https://api.binance.com/api/v3/ticker/price", params={"symbol": "BTCUSDT"})
    assert c.mode == "direct"
    assert 25 <= c.cooldown_remaining <= 30


def test_503_response_flips_to_direct():
    """HTTP 503 (Service Unavailable) is treated as a relay-side limit."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    _patch_session(c, _FakeResp(status=503))
    c.get("https://example.test/x")
    assert c.mode == "direct"


def test_xratelimit_remaining_zero_flips_to_direct():
    """Soft signal: 200 with X-RateLimit-Remaining=0 still flips."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    _patch_session(c, _FakeResp(status=200, headers={"X-RateLimit-Remaining": "0"}))
    c.get("https://example.test/x")
    assert c.mode == "direct"


def test_2xx_without_limit_headers_stays_relay():
    """A normal 200 with no rate-limit headers leaves mode = relay."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    _patch_session(c, _FakeResp(status=200, headers={"X-Powered-By": "nexrade"}))
    c.get("https://example.test/x")
    assert c.mode == "relay"


def test_subsequent_request_routed_direct_after_flip():
    """After a 429, the next call hits the original URL directly (not the relay)."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    session = _patch_session(c, _FakeResp(status=429))
    c.get("https://api.binance.com/foo")
    assert c.mode == "direct"

    session.request = m.MagicMock(return_value=_FakeResp(status=200))
    c.get("https://api.binance.com/bar")
    last_url = session.request.call_args[0][1]
    assert last_url == "https://api.binance.com/bar", (
        f"expected direct URL after flip, got {last_url}"
    )


def test_cooldown_expiry_returns_to_relay():
    """Once the cooldown window elapses, mode flips back to relay."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    _patch_session(c, _FakeResp(status=429, headers={"Retry-After": "0.2"}))
    c.get("https://example.test/x")
    assert c.mode == "direct"
    time.sleep(0.3)
    assert c.mode == "relay"
    assert c.cooldown_remaining == 0.0


def test_default_cooldown_when_retry_after_missing():
    """No Retry-After header → 60s default cooldown."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    _patch_session(c, _FakeResp(status=429))  # no Retry-After
    c.get("https://example.test/x")
    assert c.mode == "direct"
    assert 55 <= c.cooldown_remaining <= 60


def test_longer_cooldown_extends_shorter_one():
    """A new, longer cooldown wins over a still-running shorter one."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    # First 429 with 30s Retry-After
    _patch_session(c, _FakeResp(status=429, headers={"Retry-After": "30"}))
    c.get("https://example.test/x")
    assert 25 <= c.cooldown_remaining <= 30

    # Second 429 with 5s Retry-After (shorter) — should NOT shorten
    _patch_session(c, _FakeResp(status=429, headers={"Retry-After": "5"}))
    c.get("https://example.test/x")
    # Cooldown is still ~30s (was not reduced)
    assert 24 <= c.cooldown_remaining <= 30


def test_auto_mode_no_op_without_api_key():
    """auto_mode=True with api_key=None is harmless — always direct (no relay)."""
    c = req.Client(api_key=None, auto_mode=True)
    assert c.auto_mode is True
    assert c.mode == "relay"  # property returns "relay" since no api_key → no relay path
    session = _patch_session(c, _FakeResp(status=200))
    c.get("https://api.binance.com/foo")
    # Direct URL since api_key is None
    assert session.request.call_args[0][1] == "https://api.binance.com/foo"


def test_retry_after_malformed_uses_default():
    """Retry-After with non-numeric junk → falls back to default cooldown."""
    c = req.Client(api_key="k", auto_mode=True, max_retries=0)
    _patch_session(c, _FakeResp(status=429, headers={"Retry-After": "not-a-number"}))
    c.get("https://example.test/x")
    assert c.mode == "direct"
    assert 55 <= c.cooldown_remaining <= 60
