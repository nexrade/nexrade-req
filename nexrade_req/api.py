from .core import Client, FallbackClient
import threading

_session = None
_fallback_session = None
_global_session = None
_session_lock = threading.Lock()


def get_session(fallback=False, is_success_func=None, public=True, use_cache=False, max_retries=3, **kwargs):
    global _session, _fallback_session
    if fallback:
        if _fallback_session is None:
            _fallback_session = FallbackClient(
                is_success_func=is_success_func, public=public, max_retries=max_retries, **kwargs
            )
        return _fallback_session
    else:
        if _session is None:
            _session = Client(**kwargs)
        return _session


def get_global_session(**kwargs):
    """Get or create the global session singleton"""
    global _global_session
    if _global_session is None:
        with _session_lock:
            if _global_session is None:
                _global_session = Client(**kwargs)
    return _global_session


def request(method, url, fallback=False, is_success_func=None, public=True, use_cache=False, max_retries=3, **kwargs):
    session = get_session(fallback, is_success_func, public, use_cache, max_retries, **kwargs)
    return session.request(method=method, url=url, **kwargs)


def get(url, **kwargs):
    """GET request with session reuse"""
    session = get_global_session(**kwargs)
    return session.get(url, **kwargs)


def post(url, data=None, json=None, **kwargs):
    """POST request with session reuse"""
    session = get_global_session(**kwargs)
    return session.post(url, data=data, json=json, **kwargs)


def put(url, data=None, **kwargs):
    session = get_global_session(**kwargs)
    return session.put(url, data=data, **kwargs)


def delete(url, **kwargs):
    session = get_global_session(**kwargs)
    return session.delete(url, **kwargs)


def head(url, **kwargs):
    session = get_global_session(**kwargs)
    return session.head(url, **kwargs)


def options(url, **kwargs):
    session = get_global_session(**kwargs)
    return session.options(url, **kwargs)


def patch(url, data=None, **kwargs):
    session = get_global_session(**kwargs)
    return session.patch(url, data=data, **kwargs)
