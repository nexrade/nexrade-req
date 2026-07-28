import threading

from .core import Client, FallbackClient

# Thread-local storage. Each thread gets its own Client instance with its
# own pyureq.Session. That means 300 threads making concurrent calls from
# ``req.get(...)`` etc. each have their own independent connection pool,
# so no thread queues on another thread's pool — they all run in parallel
# up to upstream's limit.
#
# The first call in a thread sets the kwargs for that thread; subsequent
# calls in the same thread with different kwargs are silently ignored,
# same as the previous global-singleton behavior, just scoped per-thread.
_thread_local = threading.local()


def get_global_session(**kwargs) -> Client:
    """Get or create a thread-local Client.

    Each thread owns its own Client and pyureq.Session, so concurrent
    threads do not compete for one shared connection pool. Use this
    pattern explicitly when you want per-thread isolation:

        thread_local_client = nexrade_req.get_global_session(api_key="...")

    Or just call ``req.get(...)`` etc. — they go through the same
    thread-local Client.
    """
    client = getattr(_thread_local, "client", None)
    if client is None:
        client = Client(**kwargs)
        _thread_local.client = client
    return client


def request(method, url, **kwargs):
    """Issue a request via the thread-local Client."""
    session = get_global_session(**kwargs)
    return session.request(method=method, url=url, **kwargs)


def get(url, **kwargs):
    """GET request via the thread-local Client."""
    session = get_global_session(**kwargs)
    return session.get(url, **kwargs)


def post(url, data=None, json=None, **kwargs):
    """POST request via the thread-local Client."""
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


__all__ = [
    "Client", "FallbackClient",
    "request", "get", "post", "put", "delete", "head", "options", "patch",
    "get_global_session",
]
