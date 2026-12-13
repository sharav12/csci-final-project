import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.security as _sec               # noqa: E402
_sec._ITERATIONS = 1000                  # fast password hashing for tests only
from app.clock import FixedClock          # noqa: E402
from app.context import ServiceHub        # noqa: E402
from app.seed import DEMO_PASSWORD, seed  # noqa: E402
from app.services.appointments import MockNotifier  # noqa: E402


@pytest.fixture
def clock():
    return FixedClock(datetime(2026, 11, 17, 9, 0, 0))


@pytest.fixture
def notifier():
    return MockNotifier()


@pytest.fixture
def hub(tmp_path, clock, notifier):
    h = ServiceHub(db_path=tmp_path / "test.db", attachments_dir=tmp_path / "att",
                   clock=clock, notifier=notifier)
    seed(h)
    yield h
    h.close()


@pytest.fixture
def users(hub):
    return {name: hub.auth.login(name, DEMO_PASSWORD)
            for name in ("sysadmin", "reception", "dr.brown", "dr.wilson", "dr.green", "finance")}


@pytest.fixture
def new_patient(hub, users):
    """Register a fresh patient with no cases (the seeded John Smith already has two)."""
    return hub.patients.create(users["reception"], {
        "first_name": "Lucy", "last_name": "Test", "dob": "2000-01-01",
        "email": "lucy@example.com", "phone": "+34 611 222 333"})
