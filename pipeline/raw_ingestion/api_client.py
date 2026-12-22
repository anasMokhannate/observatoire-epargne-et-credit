"""Everything that talks to the data.gov.ma API (CKAN): settings, data types and the client.

The rest of the pipeline only uses `CkanClient.resources()` and `CkanClient.download()`,
so switching portal or mocking it in tests only touches this file.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import requests

# ---------------------------------------------------------------- settings

CKAN_BASE_URL = "https://data.gov.ma/data/api/3/action"
USER_AGENT = "morocco-savings-credit-monitor/0.1 (open-data research project)"
DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_RETRIES = 3
DEFAULT_PAUSE_SECONDS = 2.0  # pause after each request, to stay polite to the portal


# ---------------------------------------------------------------- data types


@dataclass(frozen=True)
class Resource:
    """One file published in a CKAN dataset."""

    dataset_id: str
    resource_id: str
    name: str
    url: str
    declared_format: str
    last_modified: str | None


class CkanError(RuntimeError):
    """The portal could not be reached or answered with an error."""


# ---------------------------------------------------------------- client


class CkanClient:
    """Client for one CKAN portal (data.gov.ma by default).

    Every successful request is followed by a pause (`pause_seconds`) so a long run never floods
    the portal. Tests pass `pause_seconds=0` and a fake `session`.
    """

    def __init__(
        self,
        base_url: str = CKAN_BASE_URL,
        session: requests.Session | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        retries: int = DEFAULT_RETRIES,
        pause_seconds: float = DEFAULT_PAUSE_SECONDS,
    ):
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        # Plain assignment: requests already sets "python-requests/x.y", so setdefault would keep it
        self.session.headers["User-Agent"] = USER_AGENT
        self.timeout = timeout
        self.retries = retries
        self.pause_seconds = pause_seconds

    def _get(self, url: str, **kwargs) -> requests.Response:
        """GET with retries: waits 2 s, then 4 s… between attempts on network or server errors."""
        last_error: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                resp = self.session.get(url, timeout=self.timeout, **kwargs)
                if resp.status_code >= 500:
                    raise CkanError(f"HTTP {resp.status_code} for {url}")
                resp.raise_for_status()
                time.sleep(self.pause_seconds)
                return resp
            except (requests.RequestException, CkanError) as exc:
                last_error = exc
                if attempt < self.retries:
                    time.sleep(2**attempt)
        raise CkanError(f"GET {url} failed after {self.retries} attempts: {last_error}")

    def package_show(self, dataset_id: str) -> dict:
        """Raw CKAN metadata of one dataset."""
        resp = self._get(f"{self.base_url}/package_show", params={"id": dataset_id})
        payload = resp.json()
        if not payload.get("success"):
            raise CkanError(f"package_show failed for {dataset_id}: {payload.get('error')}")
        return payload["result"]

    def resources(self, dataset_id: str) -> list[Resource]:
        """The files of one dataset."""
        pkg = self.package_show(dataset_id)
        return [
            Resource(
                dataset_id=dataset_id,
                resource_id=r["id"],
                name=(r.get("name") or "").strip(),
                url=r["url"],
                declared_format=(r.get("format") or "").upper(),
                last_modified=r.get("last_modified") or r.get("metadata_modified"),
            )
            for r in pkg.get("resources", [])
        ]

    def download(self, url: str) -> bytes:
        """The bytes of one file."""
        return self._get(url).content