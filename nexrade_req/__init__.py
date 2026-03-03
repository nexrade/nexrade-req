from .api import request, get, post, put, delete, head, options, patch, FallbackClient
from .core import Client
from .exceptions import NexradeException
import atexit

__version__ = "1.0.0"
__all__ = [
    "request", "get", "post", "put", "delete", "head", "options", "patch",
    "Client", "FallbackClient", "NexradeException",
]


def _cleanup_sessions():
    from .api import _global_session
    if _global_session is not None:
        try:
            _global_session.close()
        except Exception:
            pass


atexit.register(_cleanup_sessions)
