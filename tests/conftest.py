import json
from datetime import UTC, datetime

import pytest

from gridcast.series import SERIES

QUARTER_MS = 15 * 60 * 1000


def ms(*args) -> int:
    return int(datetime(*args, tzinfo=UTC).timestamp() * 1000)


class FakeSmard:
    """Stands in for SMARD: hand-made weeks, so tests need no network and every answer is known."""

    def __init__(self):
        self.files = {s.smard_id: {} for s in SERIES}
        self.requests = []
        self.broken = set()

    def put(self, smard_id: int, week: int, values: list, created: int = 1) -> None:
        pairs = [[week + i * QUARTER_MS, value] for i, value in enumerate(values)]
        self.files[smard_id][week] = json.dumps(
            {"meta_data": {"version": 1, "created": created}, "series": pairs}
        )

    def fetch_index(self, smard_id: int) -> list[int]:
        return sorted(self.files[smard_id])

    def fetch_week(self, smard_id: int, week: int) -> str:
        self.requests.append((smard_id, week))
        if (smard_id, week) in self.broken:
            raise ConnectionError("SMARD is down")
        return self.files[smard_id][week]


@pytest.fixture
def smard():
    return FakeSmard()


@pytest.fixture(scope="session")
def spark(tmp_path_factory):
    from gridcast.pipeline.spark import get_spark

    session = get_spark(str(tmp_path_factory.mktemp("lakehouse")))
    yield session
    session.stop()


@pytest.fixture
def schema(spark, request):
    name = f"t_{abs(hash(request.node.name))}"
    spark.sql(f"CREATE SCHEMA {name}")
    yield name
    spark.sql(f"DROP SCHEMA {name} CASCADE")
