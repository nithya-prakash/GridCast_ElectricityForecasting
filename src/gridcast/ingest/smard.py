"""A small client for SMARD's public chart data. Each file holds one series for one week."""

import json

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from gridcast.series import REGION, RESOLUTION

BASE_URL = "https://www.smard.de/app/chart_data"


def week_url(smard_id: int, week_start_ms: int) -> str:
    return f"{BASE_URL}/{smard_id}/{REGION}/{smard_id}_{REGION}_{RESOLUTION}_{week_start_ms}.json"


def parse_week(body: str) -> list[list]:
    """Return the [timestamp_ms, value] pairs, or raise ValueError if the file is not usable."""
    series = json.loads(body).get("series")
    if not series or any(len(pair) != 2 or pair[0] is None for pair in series):
        raise ValueError("unexpected SMARD file structure")
    return series


class SmardClient:
    def __init__(self) -> None:
        # Wait and try again on network errors and temporary server errors.
        retry = Retry(total=4, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504))
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "gridcast/0.1"
        self.session.mount("https://", HTTPAdapter(max_retries=retry, pool_maxsize=8))

    def _get(self, url: str) -> requests.Response:
        response = self.session.get(url, timeout=30)
        response.raise_for_status()
        return response

    def fetch_index(self, smard_id: int) -> list[int]:
        """Start times (ms) of all weeks SMARD has for this series."""
        return self._get(f"{BASE_URL}/{smard_id}/{REGION}/index_{RESOLUTION}.json").json()["timestamps"]

    def fetch_week(self, smard_id: int, week_start_ms: int) -> str:
        """The original file content, unchanged."""
        return self._get(week_url(smard_id, week_start_ms)).content.decode("utf-8")
