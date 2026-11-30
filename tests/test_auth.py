import logging
import argparse
import os
import requests
from ikomia import authenticate
from ikomia.core.auth import LoginSession, ik_api_session
from dotenv import load_dotenv

logger = logging.getLogger(__name__)


def test_authenticate_from_env():
    logger.info("===== Test::authentication from env =====")
    authenticate()
    assert ik_api_session is not None
    assert ik_api_session.token is not None


def test_authenticate_from_params():
    logger.info("===== Test::authentication from env =====")
    load_dotenv()
    username = os.environ.get("IKOMIA_USER")
    password = os.environ.get("IKOMIA_PWD")
    authenticate(username=username, password=password)
    assert ik_api_session is not None
    assert ik_api_session.token is not None

    token = os.environ.get("IKOMIA_TOKEN")
    authenticate(token=token)
    assert ik_api_session is not None
    assert ik_api_session.token is not None


class _FakeResponse:
    def __init__(self, ok: bool):
        self.ok = ok

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError("401 Unauthorized")


def _offline_session(monkeypatch, ok: bool = True):
    """LoginSession whose HTTP GET is replaced by a counter: no network needed."""
    session = LoginSession()
    session.token = "token-a"
    calls = []

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        return _FakeResponse(session.ok)

    session.ok = ok
    monkeypatch.setattr(session.session, "get", fake_get)
    return session, calls


def test_is_authenticated_cache(monkeypatch):
    logger.info("===== Test::is_authenticated() result cache =====")
    session, calls = _offline_session(monkeypatch)
    now = [1000.0]
    monkeypatch.setattr("ikomia.core.auth.time.monotonic", lambda: now[0])

    # Repeated calls within the TTL send a single request
    assert session.is_authenticated()
    assert session.is_authenticated()
    assert len(calls) == 1

    # force bypasses the cache
    assert session.is_authenticated(force=True)
    assert len(calls) == 2

    # Expired entry: checked again, and a failure is reported
    session.ok = False
    now[0] += session.auth_cache_ttl + 1
    assert not session.is_authenticated()
    assert len(calls) == 3

    # A failure is cached too (no request storm when the platform is down)
    assert not session.is_authenticated()
    assert len(calls) == 3

    # Another token invalidates the cache
    session.ok = True
    session.token = "token-b"
    assert session.is_authenticated()
    assert len(calls) == 4

    # Explicit reset
    session.clear_auth_cache()
    assert session.is_authenticated()
    assert len(calls) == 5

    # No token: no request
    session.token = None
    assert not session.is_authenticated()
    assert len(calls) == 5


def test_authenticate_fills_cache(monkeypatch):
    logger.info("===== Test::authenticate() fills is_authenticated() cache =====")
    session, calls = _offline_session(monkeypatch)
    session.authenticate(token="token-c")
    assert len(calls) == 1
    assert session.is_authenticated()
    assert len(calls) == 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tests",
                        type=str,
                        default='all',
                        help="List of tests to execute (comma-separated string, default=all)")

    opt = parser.parse_args()
    running_tests = opt.tests.split(',')

    if 'all' in running_tests or 'auth_from_env' in running_tests:
        test_authenticate_from_env()
    if 'all' in running_tests or 'auth_from_params' in running_tests:
        test_authenticate_from_params()
