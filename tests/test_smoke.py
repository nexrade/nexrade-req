import nexrade_req


def test_version():
    assert nexrade_req.__version__ == "1.0.5"


def test_public_api():
    for name in ["request", "get", "post", "put", "delete", "head", "options", "patch"]:
        assert callable(getattr(nexrade_req, name))


def test_client_instantiation():
    client = nexrade_req.Client()
    assert client is not None
    client.close()


def test_exception_hierarchy():
    assert issubclass(nexrade_req.NexradeException, Exception)
