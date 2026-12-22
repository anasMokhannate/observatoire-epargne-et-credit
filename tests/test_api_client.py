"""The data.gov.ma client, with a fake HTTP session: no network, no waiting."""

import pytest
import requests

from pipeline.raw_ingestion import api_client
from pipeline.raw_ingestion.api_client import USER_AGENT, CkanClient, CkanError, Resource


class FakeResponse:
    """The parts of `requests.Response` the client uses."""

    def __init__(self, status_code=200, payload=None, content=b""):
        self.status_code = status_code
        self.payload = payload
        self.content = content

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    """Returns the prepared answers in order and records every request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.headers = {}
        self.calls = []

    def get(self, url, timeout, **kwargs):
        self.calls.append((url, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def sleeps(monkeypatch):
    """Record the pauses instead of waiting."""
    waited = []
    monkeypatch.setattr(api_client.time, "sleep", waited.append)
    return waited


def test_real_session_sends_project_user_agent():
    assert CkanClient().session.headers["User-Agent"] == USER_AGENT


def test_resources_are_read_from_package_show(sleeps):
    payload = {
        "success": True,
        "result": {
            "resources": [
                {"id": "r1", "name": " A.xls ", "url": "https://x/a.xls", "format": "xls",
                 "last_modified": "2026-01-02T10:00:00", "metadata_modified": "2026-02-01T00:00:00"},
                {"id": "r2", "name": None, "url": "https://x/b", "format": None,
                 "last_modified": None, "metadata_modified": "2026-02-01T00:00:00"},
            ]
        },
    }
    session = FakeSession(FakeResponse(payload=payload))
    client = CkanClient(base_url="https://portal/api/", session=session, pause_seconds=0.5)

    assert client.resources("ds") == [
        Resource("ds", "r1", "A.xls", "https://x/a.xls", "XLS", "2026-01-02T10:00:00"),
        Resource("ds", "r2", "", "https://x/b", "", "2026-02-01T00:00:00"),  # date falls back
    ]
    assert session.calls == [("https://portal/api/package_show", {"params": {"id": "ds"}})]
    assert sleeps == [0.5]  # the polite pause after a successful request


def test_server_error_is_retried(sleeps):
    session = FakeSession(FakeResponse(503), requests.ConnectionError("reset"), FakeResponse(content=b"ok"))
    client = CkanClient(session=session, pause_seconds=0)
    assert client.download("https://x/f") == b"ok"
    assert sleeps == [2, 4, 0]


def test_gives_up_after_last_attempt(sleeps):
    session = FakeSession(FakeResponse(500), FakeResponse(500), FakeResponse(500))
    with pytest.raises(CkanError, match="failed after 3 attempts"):
        CkanClient(session=session, pause_seconds=0).download("https://x/f")
    assert sleeps == [2, 4]


def test_unsuccessful_answer_raises(sleeps):
    session = FakeSession(FakeResponse(payload={"success": False, "error": "Not found"}))
    with pytest.raises(CkanError, match="Not found"):
        CkanClient(session=session, pause_seconds=0).package_show("nope")
