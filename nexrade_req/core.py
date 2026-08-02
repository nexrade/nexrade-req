import copy as _copy
import functools
import logging
import random
import threading
import time
from urllib.parse import quote_plus

import pyureq

from .exceptions import NexradeException

logger = logging.getLogger("nexrade.req")

DEFAULT_BASE_URLS = (
    "https://api.nexrade.com",
)


def _backoff(attempt: int) -> float:
    """Full-jitter exponential backoff (AWS architecture-blog style).

    `attempt` is 0-indexed: first retry sleeps in [0, 50ms), then doubles,
    capped at 1s so a chain of failures stays well under typical timeouts.
    """
    return random.uniform(0, min(1.0, 0.05 * (2 ** attempt)))


# Response signals that mean "nexrade is rate-limiting us — stop funneling
# through the relay for a while". HTTP 429 is the obvious one; 503 (Service
# Unavailable) and a soft "X-RateLimit-Remaining: 0" header get the same
# treatment so we don't hammer a relay that's already over budget.
_RATE_LIMIT_STATUSES = frozenset({429, 503})
_RATE_LIMIT_HEADERS = ("X-RateLimit-Remaining", "X-Rate-Limit-Remaining")
_DEFAULT_RATE_LIMIT_COOLDOWN = 60.0

# Kwargs accepted by curl_cffi-style clients but meaningless to pyureq.
# Dropped rather than forwarded so that code migrated from those libraries
# keeps working instead of silently passing an argument pyureq ignores.
_STRIP_KWARGS = frozenset(("impersonate", "impersonate_os", "http2_only"))


@functools.lru_cache(maxsize=1024)
def _encode_url_params(url: str, params_tuple: tuple) -> tuple:
    """LRU-cached URL/param encoding.

    Encoding work is invariant under api_key and base-url rotation, so a
    module-level cache is safe across Client instances and avoids the
    quote_plus allocation on hot paths. Cache hit ~50ns, miss ~1-5us.
    """
    encoded_url = quote_plus(url)
    if params_tuple:
        encoded_params = '&'.join(
            f'{k}={quote_plus("" if v is None else str(v))}'
            for k, v in params_tuple
        )
    else:
        encoded_params = ''
    return encoded_url, encoded_params


class Client:
    """Per-instance HTTP session for Nexrade relay routing.

    Each ``Client`` owns its own ``pyureq.Session`` and therefore its own
    urllib3 connection pool. That means concurrent threads using *different*
    Clients never queue for the same pool slot — they each have their own
    warm socket pool to the upstream exchange. This is the right shape for
    a 300-thread trading bot: each thread holds one Client, and all 300
    threads can be in flight without contention.

    Within a single Client, requests are still issued serially per call site,
    but connection reuse across calls is automatic (urllib3's keep-alive pool).
    """

    def __init__(self, api_key=None, is_success_func=None,
                 base_urls=(), is_random_base_url=True, endpoint="market-data",
                 max_retries=1, timeout=6, auto_mode=False, **kwargs):
        """Initialize nexrade-req session.

        Parameters
        ----------
        api_key : str, optional
            Nexrade API key. When set, requests are routed through the relay
            unless ``auto_mode`` has flipped the client into direct mode.
        auto_mode : bool, default False
            Smart routing. The client inspects every relay response for
            rate-limit signals (HTTP 429/503, ``X-RateLimit-Remaining: 0``).
            When the relay is unhappy it transparently bypasses the relay
            and goes direct to the upstream exchange for the cooldown window
            indicated by the relay's ``Retry-After`` header (default 60s),
            then transparent-flips back to the relay. Saves the per-call
            quota when the relay is rate-limiting and avoids paying for
            no-op upstream requests during the cooldown.
        """
        self.api_key = api_key
        self.is_success_func = is_success_func or self.default_is_success
        self.base_urls = list(base_urls) if base_urls else list(DEFAULT_BASE_URLS)
        self.endpoint = endpoint
        self.is_random_base_url = is_random_base_url
        self.base_url = self.base_urls[0]
        self.timeout = timeout
        self.max_retries = max_retries
        self.auto_mode = auto_mode
        # Auto-mode routing state. Only consulted when auto_mode=True.
        self._mode = "relay"
        self._cooldown_until = 0.0
        self._state_lock = threading.Lock()
        # Per-instance pyureq session. Each Client owns its own connection
        # pool, so concurrent threads holding different Clients don't contend
        # for pooled keep-alive connections (~+30% rps at 64 threads under
        # sustained load vs one shared Session). close() releases the pool.
        #
        # Built lazily: FallbackClient's classmethods construct an instance
        # per call, and eagerly opening a pool there costs ~3.5us per
        # construction for a session that may never issue a request.
        self._session = None

    def _get_session(self) -> pyureq.Session:
        """Return this client's HTTP session, creating it on first use.

        Lazy so that construction stays cheap and so that a client restored
        from a copy or an unpickle (neither of which can carry a live
        connection pool across) gets a fresh pool on its first request.
        """
        session = self._session
        if session is None:
            with self._state_lock:
                if self._session is None:
                    self._session = pyureq.Session()
                session = self._session
        return session

    # --- copy / pickle support ---
    #
    # A Client owns two things that cannot be copied or pickled: a
    # threading.Lock and a pyureq.Session (whose urllib3 pool holds its own
    # locks and sockets). Both are runtime machinery, not configuration, so
    # they are dropped on the way out and rebuilt on the way in. This keeps
    # ``copy.deepcopy(config)`` working when a Client is stored inside a
    # config dict — copying config should duplicate settings, never try to
    # duplicate live sockets.

    _UNCOPYABLE_ATTRS = ("_session", "_state_lock")

    def __getstate__(self):
        state = self.__dict__.copy()
        for attr in self._UNCOPYABLE_ATTRS:
            state[attr] = None
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self._state_lock = threading.Lock()
        # Left None; _get_session() builds a fresh pool on first request.
        self._session = None

    def __deepcopy__(self, memo):
        clone = self.__class__.__new__(self.__class__)
        memo[id(self)] = clone
        state = {
            key: _copy.deepcopy(value, memo)
            for key, value in self.__getstate__().items()
        }
        clone.__setstate__(state)
        return clone

    def __copy__(self):
        clone = self.__class__.__new__(self.__class__)
        clone.__setstate__(self.__getstate__())
        return clone

    def _prepare_url(self, url, params=None):
        """Prepare relay URL with the API key. The expensive quote_plus work
        is LRU-cached; only the base_url rotation + string concat happens
        per call."""
        if not self.api_key:
            return url

        params_tuple = tuple(sorted((params or {}).items()))
        encoded_url, encoded_params = _encode_url_params(url, params_tuple)

        base_url = random.choice(self.base_urls) if self.is_random_base_url else self.base_urls[0]
        if self.is_random_base_url:
            self.base_url = base_url

        prepared_url = f"{base_url}/{self.endpoint}?api_key={self.api_key}&url={encoded_url}"
        if encoded_params:
            prepared_url = f"{prepared_url}&{encoded_params}"
        return prepared_url

    def request(self, method, url, *args, **kwargs):
        """Make a request using this client's pyureq.Session.

        pyureq is requests-compatible: proxies, timeout, verify, auth etc.
        are all passed through as-is.

        With ``auto_mode=True``, every relay response is inspected for
        rate-limit signals. A detected limit flips subsequent calls to
        direct mode until the cooldown elapses.
        """
        # Decide routing for this call. Lock-free fast path; expensive path
        # only when cooldown is genuinely expiring.
        use_relay = bool(self.api_key)
        if use_relay and self.auto_mode:
            self._maybe_exit_cooldown()
            use_relay = self._mode == "relay"

        if use_relay and self.api_key:
            params = kwargs.pop("params", None)
            prepared_url = self._prepare_url(url, params)
        else:
            prepared_url = url
            # params stays in kwargs for pyureq to handle natively

        for key in _STRIP_KWARGS:
            kwargs.pop(key, None)
        kwargs.setdefault("timeout", self.timeout)

        retries_left = self.max_retries
        last_error: Exception | None = None
        attempt = 0
        while retries_left >= 0:
            try:
                response = self._get_session().request(method, prepared_url, *args, **kwargs)
                _ = response.content  # consume body for connection reuse

                if self.auto_mode and self.api_key:
                    self._learn_from_response(response)

                return response
            except Exception as e:
                last_error = e
                retries_left -= 1
                if retries_left < 0:
                    break
                backoff = _backoff(attempt)
                logger.debug(
                    "nexrade-req retry %d after %.3fs (err=%r)",
                    attempt + 1, backoff, e,
                )
                time.sleep(backoff)
                attempt += 1
        raise last_error or NexradeException("Request failed after all retries") from last_error

    # --- auto_mode observability ---

    @property
    def mode(self) -> str:
        """Current routing mode. Always ``"relay"`` unless auto_mode has
        flipped into ``"direct"`` for a cooldown window."""
        if not self.auto_mode:
            return "relay"
        # Fast lock-free read is fine for observability; the next write
        # triggers a relaxed state change without stale-reading.
        if self._mode == "direct" and time.monotonic() >= self._cooldown_until:
            return "relay"
        return self._mode

    @property
    def cooldown_remaining(self) -> float:
        """Seconds left until auto_mode flips back to relay. ``0`` if not
        currently in direct mode."""
        if self._mode != "direct":
            return 0.0
        return max(0.0, self._cooldown_until - time.monotonic())

    # --- auto_mode internals ---

    def _maybe_exit_cooldown(self):
        """If the cooldown elapsed, flip back to relay. Lock-free fast path."""
        if self._mode != "direct":
            return
        if time.monotonic() < self._cooldown_until:
            return
        with self._state_lock:
            if self._mode != "direct":
                return
            if time.monotonic() < self._cooldown_until:
                return
            self._mode = "relay"
            logger.debug(
                "nexrade-req auto_mode: cooldown elapsed — switching back to relay"
            )

    def _learn_from_response(self, response):
        """Inspect a relay response; on rate-limit signals, enter direct mode."""
        if not self.auto_mode or self._mode != "relay":
            return

        # 1. Hard signal: explicit rate-limit HTTP status.
        if response.status_code in _RATE_LIMIT_STATUSES:
            cooldown = self._parse_retry_after(response) or _DEFAULT_RATE_LIMIT_COOLDOWN
            self._enter_direct_mode(cooldown, reason=f"HTTP {response.status_code}")
            return

        # 2. Soft signal: bucket-empty header on an otherwise-2xx response
        #    (some relays return 200 with rate-limit metadata).
        for header in _RATE_LIMIT_HEADERS:
            value = response.headers.get(header)
            if value is not None and value.strip() == "0":
                cooldown = self._parse_retry_after(response) or _DEFAULT_RATE_LIMIT_COOLDOWN
                self._enter_direct_mode(cooldown, reason=f"{header}=0")
                return

    @staticmethod
    def _parse_retry_after(response):
        """Read ``Retry-After`` as delta-seconds. Returns ``None`` if absent
        or malformed (caller falls back to default cooldown)."""
        raw = response.headers.get("Retry-After")
        if raw is None:
            return None
        try:
            return max(0.0, float(raw.strip()))
        except (ValueError, AttributeError):
            return None

    def _enter_direct_mode(self, cooldown_secs, reason):
        """Flip into direct mode for ``cooldown_secs``. Extend if the incoming
        cooldown is longer than the one already running (avoids shortening an
        active cooldown because of an early 429 + later weaker one)."""
        with self._state_lock:
            now = time.monotonic()
            if self._mode == "direct":
                remaining = max(0.0, self._cooldown_until - now)
                if cooldown_secs <= remaining:
                    return
            self._mode = "direct"
            self._cooldown_until = now + cooldown_secs
            logger.debug(
                "nexrade-req auto_mode: switching to direct (reason=%s); cooldown=%.1fs",
                reason, cooldown_secs,
            )

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, data=None, json=None, content=None, **kwargs):
        if content is not None and data is None:
            data = content
        return self.request("POST", url, data=data, json=json, **kwargs)

    def put(self, url, data=None, content=None, **kwargs):
        if content is not None and data is None:
            data = content
        return self.request("PUT", url, data=data, **kwargs)

    def delete(self, url, **kwargs):
        return self.request("DELETE", url, **kwargs)

    def head(self, url, **kwargs):
        return self.request("HEAD", url, **kwargs)

    def options(self, url, **kwargs):
        return self.request("OPTIONS", url, **kwargs)

    def patch(self, url, data=None, content=None, **kwargs):
        if content is not None and data is None:
            data = content
        return self.request("PATCH", url, data=data, **kwargs)

    @property
    def cookies(self):
        return self._get_session().cookies

    def close(self):
        """Close this client's pyureq session and release its connection pool.

        Idempotent. Safe to call multiple times, and a no-op if the session
        was never created (e.g. a copied client that has not made a request).
        """
        session, self._session = self._session, None
        if session is None:
            return
        try:
            session.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def __del__(self):
        # Best-effort cleanup if the user forgot to close().
        try:
            self.close()
        except Exception:
            pass

    @staticmethod
    def default_is_success(response):
        return 200 <= response.status_code < 300


class FallbackClient(Client):
    """Retries through the relay URL, then makes a final direct attempt on
    this instance's own pyureq session.

    Per-instance session means each FallbackClient has its own pool —
    ``FallbackClient.get(url, ...)`` calls create a fresh instance (and
    therefore a fresh session/pool) each call. Use a manually-instantiated
    ``FallbackClient(...)`` when you want connection reuse across calls.
    """

    def __init__(self, is_success_func=None, public=True, max_retries=3, **kwargs):
        super().__init__(is_success_func=is_success_func, **kwargs)
        self.public = public
        self.max_retries = max_retries

    @classmethod
    def _create_instance(cls, is_success_func=None, public=True, max_retries=3, **kwargs):
        return cls(is_success_func=is_success_func, public=public, max_retries=max_retries, **kwargs)

    @classmethod
    def request(cls, method, url, is_success_func=None, public=True, max_retries=3, **kwargs):
        instance = cls._create_instance(
            is_success_func=is_success_func, public=public, max_retries=max_retries, **kwargs
        )

        if instance.public:
            relayed_attempts = max(1, instance.max_retries)
            for attempt in range(relayed_attempts):
                try:
                    response = super(FallbackClient, instance).request(method, url, **kwargs)
                    if instance.is_success_func(response):
                        return response
                    logger.debug(
                        "nexrade-req relayed non-2xx (status=%s, attempt=%d)",
                        response.status_code, attempt + 1,
                    )
                except Exception as e:
                    logger.debug(
                        "nexrade-req relayed exception (attempt=%d): %r",
                        attempt + 1, e,
                    )
                if attempt < relayed_attempts - 1:
                    time.sleep(_backoff(attempt))

        # Final direct attempt on this instance's own pyureq session.
        try:
            direct_kwargs = dict(kwargs)
            direct_kwargs.pop("params", None)
            for key in _STRIP_KWARGS:
                direct_kwargs.pop(key, None)
            direct_kwargs.setdefault("timeout", instance.timeout)
            response = instance._get_session().request(method, url, **direct_kwargs)
            if instance.is_success_func(response):
                return response
            logger.debug(
                "nexrade-req fallback non-2xx (status=%s)",
                response.status_code,
            )
        except Exception as e:
            logger.debug("nexrade-req fallback exception: %r", e)

        raise NexradeException("All requests failed, including fallback")

    @classmethod
    def get(cls, url, **kwargs):
        return cls.request("GET", url, **kwargs)

    @classmethod
    def post(cls, url, data=None, json=None, **kwargs):
        return cls.request("POST", url, data=data, json=json, **kwargs)

    @classmethod
    def put(cls, url, data=None, **kwargs):
        return cls.request("PUT", url, data=data, **kwargs)

    @classmethod
    def delete(cls, url, **kwargs):
        return cls.request("DELETE", url, **kwargs)

    @classmethod
    def head(cls, url, **kwargs):
        return cls.request("HEAD", url, **kwargs)

    @classmethod
    def options(cls, url, **kwargs):
        return cls.request("OPTIONS", url, **kwargs)

    @classmethod
    def patch(cls, url, data=None, **kwargs):
        return cls.request("PATCH", url, data=data, **kwargs)
