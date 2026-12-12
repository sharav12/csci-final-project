import threading
from datetime import timedelta

import pytest

from app.context import ServiceHub
from app.exceptions import (ConflictError, LockLostError, NotFoundError, PermissionDeniedError,
                            RecordLockedError, ValidationError)
from app.seed import DEMO_PASSWORD

GOOD = {"first_name": "Ann", "last_name": "Lee", "dob": "1990-04-02",
        "phone": "+34 600 123 123", "email": "ann@example.com"}


# ---------------------------------------------------------------- patients
def test_unique_sequential_patient_ids(hub, users):
    a = hub.patients.create(users["reception"], GOOD)
    b = hub.patients.create(users["reception"], {**GOOD, "first_name": "Bob"})
    assert a == "PAT-0004" and b == "PAT-0005"        # three patients are seeded


def test_duplicate_patient_rejected(hub, users):
    hub.patients.create(users["reception"], GOOD)
    with pytest.raises(ConflictError):
        hub.patients.create(users["reception"], GOOD)


@pytest.mark.parametrize("bad", [
    {"first_name": ""}, {"last_name": "  "}, {"dob": "not-a-date"}, {"dob": "2999-01-01"},
    {"email": "nope"}, {"phone": "abc"}])
def test_patient_validation(hub, users, bad):
    with pytest.raises(ValidationError):
        hub.patients.create(users["reception"], {**GOOD, **bad})


def test_search(hub, users):
    assert [p["patient_id"] for p in hub.patients.search(users["reception"], "smith")] == ["PAT-0001"]
    assert hub.patients.search(users["reception"], "PAT-0002")[0]["last_name"] == "Jones"
    assert len(hub.patients.search(users["reception"], "")) == 3


def test_patient_associated_with_several_specialists(hub, users):
    depts = {s["department"] for s in hub.patients.specialists_of(users["reception"], "PAT-0001")}
    assert depts == {"Dentistry", "Podiatry"}


# ---------------------------------------------------------------- locking
def test_second_user_cannot_edit_while_locked(hub, users):
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    with pytest.raises(RecordLockedError) as exc:
        hub.locks.acquire(users["dr.wilson"], "PAT-0003")
    assert "Dr. Michael Brown" in str(exc.value)
    assert "currently being edited" in str(exc.value)


def test_release_allows_next_user(hub, users):
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    assert hub.locks.release(users["dr.brown"], "PAT-0003") is True
    assert hub.locks.acquire(users["dr.wilson"], "PAT-0003").holder_id == users["dr.wilson"].user_id


def test_release_by_non_holder_does_nothing(hub, users):
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    assert hub.locks.release(users["dr.wilson"], "PAT-0003") is False
    assert hub.locks.current("PAT-0003").holder_id == users["dr.brown"].user_id


def test_same_user_reacquire_renews_lease(hub, users, clock):
    first = hub.locks.acquire(users["dr.brown"], "PAT-0003")
    clock.advance(minutes=10)
    second = hub.locks.acquire(users["dr.brown"], "PAT-0003")
    assert second.expiry == first.expiry + timedelta(minutes=10)


def test_expired_lock_can_be_taken_over(hub, users, clock):
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    clock.advance(minutes=16)                       # default timeout is 15 minutes
    assert hub.locks.current("PAT-0003") is None
    info = hub.locks.acquire(users["dr.wilson"], "PAT-0003")
    assert info.holder_id == users["dr.wilson"].user_id
    actions = [e["action"] for e in hub.audit.entries(users["sysadmin"], "patient", "PAT-0003")]
    assert "LOCK_EXPIRED" in actions


def test_timeout_is_configurable(hub, users, clock):
    hub.locks.set_timeout(users["sysadmin"], 2)
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    clock.advance(minutes=3)
    assert hub.locks.current("PAT-0003") is None
    with pytest.raises(PermissionDeniedError):
        hub.locks.set_timeout(users["dr.brown"], 5)
    with pytest.raises(ValidationError):
        hub.locks.set_timeout(users["sysadmin"], 0)


def test_only_users_with_edit_permission_get_lock(hub, users):
    with pytest.raises(PermissionDeniedError):
        hub.locks.acquire(users["finance"], "PAT-0003")


def test_lock_unknown_patient(hub, users):
    with pytest.raises(NotFoundError):
        hub.locks.acquire(users["dr.brown"], "PAT-9999")


def test_update_requires_lock(hub, users):
    with pytest.raises(LockLostError):
        hub.patients.update(users["dr.brown"], "PAT-0003", {"phone": "+34 600 000 111"}, 1)


def test_update_with_lock_bumps_version_and_audits(hub, users):
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    row = hub.patients.update(users["dr.brown"], "PAT-0003", {"phone": "+34 600 000 111"}, 1)
    assert row["phone"] == "+34 600 000 111" and row["version"] == 2
    e = hub.audit.entries(users["sysadmin"], "patient", "PAT-0003")[0]
    assert e["action"] == "UPDATE" and "+34 600 333 444" in e["old_value"]


def test_stale_version_is_rejected_no_overwrite(hub, users):
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    hub.patients.update(users["dr.brown"], "PAT-0003", {"address": "Madrid"}, 1)
    with pytest.raises(ConflictError):               # same user, outdated copy
        hub.patients.update(users["dr.brown"], "PAT-0003", {"address": "Elsewhere"}, 1)
    assert hub.patients.get(users["dr.brown"], "PAT-0003")["address"] == "Madrid"


def test_update_after_lock_expired_is_rejected(hub, users, clock):
    hub.locks.acquire(users["dr.brown"], "PAT-0003")
    clock.advance(minutes=20)
    hub.locks.acquire(users["dr.wilson"], "PAT-0003")     # someone else took over
    with pytest.raises(LockLostError):
        hub.patients.update(users["dr.brown"], "PAT-0003", {"address": "Late edit"}, 1)


def test_lock_is_enforced_across_two_connections(tmp_path, clock):
    """Two separate application instances (two DB connections) share one database file."""
    from app.seed import seed
    path = tmp_path / "shared.db"
    h1 = ServiceHub(db_path=path, attachments_dir=tmp_path / "a", clock=clock)
    seed(h1)
    h2 = ServiceHub(db_path=path, attachments_dir=tmp_path / "a", clock=clock)
    u1, u2 = h1.auth.login("dr.brown", DEMO_PASSWORD), h2.auth.login("dr.wilson", DEMO_PASSWORD)
    h1.locks.acquire(u1, "PAT-0003")
    with pytest.raises(RecordLockedError):
        h2.locks.acquire(u2, "PAT-0003")
    h1.locks.release(u1, "PAT-0003")
    h2.locks.acquire(u2, "PAT-0003")
    h1.close(); h2.close()


def test_simultaneous_acquire_only_one_wins(tmp_path, clock):
    """Race: many threads, each with its own connection, try to take the same lock."""
    from app.seed import seed
    path = tmp_path / "race.db"
    h0 = ServiceHub(db_path=path, attachments_dir=tmp_path / "a", clock=clock)
    seed(h0)
    results, errors = [], []

    def worker(username):
        hub = ServiceHub(db_path=path, attachments_dir=tmp_path / "a", clock=clock)
        try:
            user = hub.auth.login(username, DEMO_PASSWORD)
            hub.locks.acquire(user, "PAT-0003")
            results.append(username)
        except RecordLockedError:
            errors.append(username)
        finally:
            hub.close()

    names = ["dr.brown", "dr.wilson", "dr.green", "reception"] * 2
    threads = [threading.Thread(target=worker, args=(n,)) for n in names]
    for t in threads: t.start()
    for t in threads: t.join()
    winners = set(results)
    assert len(winners) == 1                 # exactly one user holds the lock
    assert len(results) + len(errors) == len(names)
    h0.close()
