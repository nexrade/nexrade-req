# nexrade-req

[![PyPI](https://img.shields.io/pypi/v/nexrade-req.svg)](https://pypi.org/project/nexrade-req/)
[![Python 3.9+](https://img.shields.io/pypi/pyversions/nexrade-req.svg)](https://pypi.org/project/nexrade-req/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Fast Python HTTP client for trading bots — bypasses exchange rate limits by routing requests through **Nexrade relay nodes**.

Part of the [Nexrade](https://nexrade.com) ecosystem.

> 🎁 **Gift code: `NXR-NEXRADE-PRO-2027`**
> Redeem at [nexrade.com/dashboard/billing](https://nexrade.com/dashboard/billing) — see [how to redeem a gift code](https://nexrade.com/blog/how-to-redeem-a-gift-code)

---

## How it works

```
Your bot
   │
   ▼
nexrade-req  ──(no api_key)──▶  direct request to exchange
   │
   └──(with api_key)──▶  https://api.nexrade.com/market-data ──▶  exchange
                         (rotates IPs, bypasses rate limits)
```

- **Without `api_key`**: behaves like a normal fast HTTP client
- **With `api_key`**: routes through `api.nexrade.com/market-data` — each request gets a fresh IP, bypassing exchange rate limits

---

## Installation

```bash
pip install nexrade-req
```

---

## Quick start

```python
import nexrade_req as req

# Simple GET (no relay)
r = req.get("https://api.binance.com/api/v3/ticker/price", params={"symbol": "BTCUSDT"})
print(r.status_code, r.json())

# POST
r = req.post("https://httpbin.org/post", json={"key": "value"})
print(r.json())
```

---

## Using the relay network (bypass rate limits)

```python
from nexrade_req import Client

client = Client(api_key="your_nexrade_api_key")

# All requests are routed through Nexrade relay nodes
r = client.get("https://api.binance.com/api/v3/ticker/price", params={"symbol": "ETHUSDT"})
print(r.json())
```

Get your API key at **[nexrade.com](https://nexrade.com)** or self-host a relay proxy with [nexrade-node](https://github.com/nexrade/nexrade-node).

---

## Session (connection reuse)

```python
from nexrade_req import Client

with Client(api_key="your_key") as c:
    r1 = c.get("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT")
    r2 = c.get("https://api.binance.com/api/v3/ticker/price?symbol=ETHUSDT")
```

---

## Custom relay nodes

```python
from nexrade_req import Client

client = Client(
    api_key="your_key",
    base_urls=["https://your-own-relay.example.com"],
    endpoint="market-data",
    timeout=10,
    max_retries=3,
)
```

---

## Fallback client

`FallbackClient` retries through the relay, then falls back to a direct request if all relay attempts fail.

```python
from nexrade_req import FallbackClient

r = FallbackClient.get(
    "https://api.binance.com/api/v3/ticker/price",
    params={"symbol": "BTCUSDT"},
    max_retries=3,
)
print(r.json())
```

---

## API reference

### Top-level functions

```python
import nexrade_req as req

req.get(url, **kwargs)
req.post(url, data=None, json=None, **kwargs)
req.put(url, data=None, **kwargs)
req.patch(url, data=None, **kwargs)
req.delete(url, **kwargs)
req.head(url, **kwargs)
req.options(url, **kwargs)
req.request(method, url, **kwargs)
```

### `Client` constructor

| Parameter | Default | Description |
|---|---|---|
| `api_key` | `None` | Nexrade API key — enables relay routing |
| `base_urls` | `("https://api.nexrade.com",)` | List of relay base URLs |
| `endpoint` | `"market-data"` | Relay endpoint path |
| `max_retries` | `1` | Retry attempts on failure |
| `timeout` | `6` | Request timeout in seconds |
| `is_random_base_url` | `True` | Rotate relay nodes randomly |
| `auto_mode` | `False` | Smart failover — see below |

### Smart auto-mode (relay ⇄ direct failover)

When `auto_mode=True` the client watches every relay response. If the relay
signals a limit (HTTP `429` / `503`, or `X-RateLimit-Remaining: 0`), the
client immediately switches to direct-mode — subsequent requests skip the
relay and go straight to the upstream exchange — for the duration of the
relay's `Retry-After` header (default 60 s). Once the cooldown elapses,
the client flips back to relay automatically.

```python
client = Client(api_key="your_key", auto_mode=True)

r = client.get("https://api.binance.com/api/v3/ticker/price",
               params={"symbol": "BTCUSDT"})

print(client.mode)              # "relay" or "direct"
print(client.cooldown_remaining) # seconds left in the current cooldown
```

This protects you from paying a relay-attempt tax when nexrade is already
rate-limiting you, and it recovers without any caller intervention.

### Common request kwargs

| Argument | Description |
|---|---|
| `params` | Query string dict |
| `data` | Form body or raw bytes |
| `json` | JSON body |
| `headers` | Extra HTTP headers |
| `timeout` | Override timeout per request |
| `proxies` | Proxy dict `{"https": "http://..."}` |
| `verify` | TLS certificate verification |

### `Response`

| Attribute | Description |
|---|---|
| `.status_code` | HTTP status code |
| `.text` | Response body as string |
| `.content` | Response body as bytes |
| `.json()` | Parse body as JSON |
| `.headers` | Response headers |
| `.url` | Final URL |
| `.raise_for_status()` | Raise on 4xx/5xx |

---

## Exceptions

```python
from nexrade_req.exceptions import NexradeException

try:
    r = client.get("https://api.binance.com/...")
except NexradeException as e:
    print("All relay attempts failed:", e)
```

---

## License

MIT — see [LICENSE](LICENSE).

---

## Part of Nexrade

| Product | Description |
|---|---|
| [nexrade-node](https://github.com/nexrade/nexrade-node) | Multi-language relay node server |
| **nexrade-req** | Python HTTP client with relay routing |
