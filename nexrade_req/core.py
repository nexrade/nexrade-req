import time
import logging
import random
import threading
from collections import OrderedDict
from urllib.parse import quote_plus

import pyureq

from .exceptions import NexradeException

logger = logging.getLogger("nexrade.req")

# Shared pyureq Session used by all instances.
_global_client = None
_client_lock = threading.Lock()


def _get_global_client() -> pyureq.Session:
    """Lazily create and return the process-wide HTTP session."""
    global _global_client
    if _global_client is None:
        with _client_lock:
            if _global_client is None:
                _global_client = pyureq.Session()
    return _global_client


# URL cache for _prepare_url (avoids repeated quote_plus + build when same url/params/base)
_PREPARE_URL_CACHE: OrderedDict = OrderedDict()
_PREPARE_URL_CACHE_MAXSIZE = 256

# Keys to strip from request kwargs (not supported by pyureq)
_STRIP_KWARGS = frozenset(("impersonate", "impersonate_os", "http2_only"))

DEFAULT_BASE_URLS = (
    "https://nexrade-node.pages.dev",
    "https://nexrade-node-2.pages.dev",
    "https://nexrade-node-3.pages.dev",
    "https://nexrade-node-4.pages.dev",
    "https://nexrade-node-5.pages.dev",
    "https://nexrade-node-6.pages.dev",
    "https://nexrade-node-7.pages.dev",
)


class Client:
    """Thread-safe HTTP session for Nexrade relay routing."""

    def __init__(self, api_key=None, is_success_func=None, use_cache=True,
                 base_urls=(), is_random_base_url=True, endpoint="api/scraper",
                 max_retries=1, **kwargs):
        """Initialize nexrade-req session."""
        self.api_key = api_key
        self.is_success_func = is_success_func or self.default_is_success
        self.base_urls = list(base_urls) if base_urls else list(DEFAULT_BASE_URLS)
        self.endpoint = endpoint
        self.is_random_base_url = is_random_base_url
        self.base_url = self.base_urls[0]
        self.use_cache = use_cache
        self.timeout = kwargs.get("timeout", 6)
        self.max_retries = max_retries

    def _get_session(self) -> pyureq.Session:
        """Return the shared global HTTP session."""
        return _get_global_client()

    def _prepare_url(self, url, params=None):
        """Prepare URL with API key if needed. Uses a small cache when same url/params/base."""
        if not self.api_key:
            return url

        base_url = random.choice(self.base_urls) if self.is_random_base_url else self.base_urls[0]
        if self.is_random_base_url:
            self.base_url = base_url

        # Cache only when base is deterministic (single base or not random)
        use_cache = not self.is_random_base_url or len(self.base_urls) <= 1
        if use_cache:
            params_tuple = tuple(sorted((params or {}).items()))
            cache_key = (url, params_tuple, base_url)
            if cache_key in _PREPARE_URL_CACHE:
                _PREPARE_URL_CACHE.move_to_end(cache_key)
                return _PREPARE_URL_CACHE[cache_key]

        encoded_url = quote_plus(url)
        prepared_url = f"{base_url}/{self.endpoint}?api_key={self.api_key}&url={encoded_url}"

        if params:
            filtered = [(k, v) for k, v in params.items() if v is not None]
            if filtered:
                prepared_url = f"{prepared_url}&{'&'.join(f'{k}={quote_plus(str(v))}' for k, v in filtered)}"

        if use_cache:
            _PREPARE_URL_CACHE[cache_key] = prepared_url
            _PREPARE_URL_CACHE.move_to_end(cache_key)
            if len(_PREPARE_URL_CACHE) > _PREPARE_URL_CACHE_MAXSIZE:
                _PREPARE_URL_CACHE.popitem(last=False)

        return prepared_url

    def request(self, method, url, *args, **kwargs):
        """Make a request using pyureq.Session.

        pyureq is requests-compatible: proxies, timeout, verify, auth etc.
        are all passed through as-is.
        """
        if self.api_key:
            params = kwargs.pop("params", None)
        else:
            params = kwargs.get("params")
        prepared_url = self._prepare_url(url, params)

        for key in _STRIP_KWARGS:
            kwargs.pop(key, None)
        kwargs.setdefault("timeout", self.timeout)

        retries_left = self.max_retries
        last_error = None
        while retries_left >= 0:
            try:
                response = self._get_session().request(method, prepared_url, *args, **kwargs)
                _ = response.content  # consume body for connection reuse
                return response
            except Exception as e:
                last_error = e
                retries_left -= 1
                if retries_left < 0:
                    break
                time.sleep(0.1)
        raise last_error or NexradeException("Request failed after all retries") from last_error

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
        """No-op for compatibility; uses shared global session."""
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    @staticmethod
    def default_is_success(response):
        return 200 <= response.status_code < 300


class FallbackClient(Client):
    def __init__(self, is_success_func=None, public=True, max_retries=3, **kwargs):
        super().__init__(is_success_func=is_success_func, **kwargs)
        self.fallback_session = pyureq.Session()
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
            for attempt in range(instance.max_retries):
                try:
                    response = super(FallbackClient, instance).request(method, url, **kwargs)
                    if instance.is_success_func(response):
                        print(f"PASS (attempt {attempt + 1})")
                        return response
                    else:
                        print(f"Request failed (attempt {attempt + 1}): Status code {response.status_code}")
                except Exception as e:
                    print(f"Request exception (attempt {attempt + 1}): {str(e)}")

                if attempt < instance.max_retries - 1:
                    time.sleep(0.01)

        # All attempts failed or request is not public, try fallback
        try:
            response = instance.fallback_session.request(method, url, **kwargs)
            if instance.is_success_func(response):
                print("PASS (fallback)")
                return response
            else:
                print(f"Fallback request failed: Status code {response.status_code}")
        except Exception as e:
            print(f"Fallback request exception: {str(e)}")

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
