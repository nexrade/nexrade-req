"""Tests that a Client survives copy/deepcopy/pickle.

Clients are routinely stored inside a user's config dict, and that dict gets
deep-copied. A Client owns a threading.Lock and a pyureq.Session (urllib3
pool), neither of which can be pickled, so it drops both on the way out and
rebuilds them lazily on the way in.

Regression guard for "TypeError: cannot pickle '_thread.lock' object".
"""
import copy
import pickle

import nexrade_req as req
from nexrade_req.core import FallbackClient


def test_deepcopy_client_in_config_dict():
    config = {"scraping": req.Client(api_key="k", auto_mode=True, timeout=9)}

    clone = copy.deepcopy(config)

    assert clone["scraping"] is not config["scraping"]
    assert clone["scraping"].api_key == "k"
    assert clone["scraping"].timeout == 9
    assert clone["scraping"].auto_mode is True


def test_deepcopy_gives_independent_mutable_state():
    original = req.Client(api_key="k", base_urls=["https://a.test"])

    clone = copy.deepcopy(original)
    clone.base_urls.append("https://b.test")

    assert original.base_urls == ["https://a.test"]
    assert clone.base_urls == ["https://a.test", "https://b.test"]


def test_shallow_copy_client():
    clone = copy.copy(req.Client(api_key="k", endpoint="market-data"))

    assert clone.api_key == "k"
    assert clone.endpoint == "market-data"


def test_pickle_roundtrip():
    clone = pickle.loads(pickle.dumps(req.Client(api_key="k", max_retries=4)))

    assert clone.api_key == "k"
    assert clone.max_retries == 4
    assert clone.mode == "relay"


def test_copied_client_builds_its_own_session():
    original = req.Client(api_key="k")
    clone = copy.deepcopy(original)

    assert clone._session is None, "session must not be carried across a copy"

    session = clone._get_session()
    assert session is not None
    assert session is not original._get_session()
    assert clone._get_session() is session, "session must be cached after build"


def test_copied_client_is_usable_and_closeable():
    clone = copy.deepcopy(req.Client(api_key="k"))

    prepared = clone._prepare_url("https://x.test/v1", {"a": 1})
    assert prepared.startswith("https://api.nexrade.com/market-data?api_key=k&url=")

    clone.close()
    clone.close()  # idempotent


def test_close_before_any_request_is_a_noop():
    copy.deepcopy(req.Client(api_key="k")).close()


def test_deepcopy_preserves_auto_mode_cooldown_state():
    original = req.Client(api_key="k", auto_mode=True)
    original._enter_direct_mode(60.0, reason="test")

    clone = copy.deepcopy(original)

    assert clone.mode == "direct"
    assert clone.cooldown_remaining > 0
    # The rebuilt lock must be a real, usable lock.
    clone._enter_direct_mode(120.0, reason="test-2")
    assert clone.cooldown_remaining > 60


def test_deepcopy_fallback_client_subclass():
    clone = copy.deepcopy(FallbackClient(api_key="k", public=True, max_retries=3))

    assert isinstance(clone, FallbackClient)
    assert clone.public is True
    assert clone.max_retries == 3
