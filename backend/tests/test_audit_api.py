from uuid import UUID, uuid4

import pytest
from conftest import DB_AVAILABLE
from fastapi.testclient import TestClient

from src.domain.fixture import sample_rows

pytestmark = pytest.mark.skipif(not DB_AVAILABLE, reason="PostgreSQL test database is not reachable")

PASSWORD = "Local-damaged-2026!"


@pytest.fixture(scope="session")
def client():
    import src.routes.audits as audit_routes
    import src.routes.auth as auth_routes
    import src.routes.datasets as dataset_routes

    for module in (audit_routes, auth_routes, dataset_routes):
        module.write_allowed = lambda *args, **kwargs: True
    from src.app import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db(client):
    from src.database import pool

    with pool.connection() as conn:
        conn.execute(
            "TRUNCATE sampling_audit_signoffs, sampling_audit_estimates, sampling_audit_units, "
            "sampling_audits, reviews, runs, datasets, users, audit_events"
        )
    return client


@pytest.fixture()
def principals(db):
    from src.database import pool
    from src.models import users
    from src.security import password_digest

    with pool.connection() as conn:
        for role in ("analyst", "reviewer", "reader"):
            users.insert(conn, role, role, password_digest(PASSWORD))
    headers = {}
    for role in ("analyst", "reviewer", "reader"):
        response = db.post("/api/auth/login", json={"username": role, "password": PASSWORD})
        assert response.status_code == 200, response.text
        headers[role] = {"Authorization": f"Bearer {response.json()['access_token']}"}
    return headers


@pytest.fixture()
def dataset_id(db, principals):
    response = db.post(
        "/api/umbrella-intakes", headers=principals["analyst"],
        json={"name": "shift-batch-U21.json", "rows": sample_rows()},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture()
def audit_id(db, principals, dataset_id):
    response = db.post(
        "/api/sampling-audits", headers=principals["analyst"],
        json={"name": "shift-2026-12-02-morning", "dataset_id": dataset_id, "sample_size": 12},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def first_units(db, principals, audit_id):
    response = db.get(f"/api/sampling-audits/{audit_id}/units", headers=principals["reader"])
    assert response.status_code == 200, response.text
    return [unit for unit in response.json() if unit["draw"] == "first"]


def test_open_locks_first_draw_and_probabilities(db, principals, dataset_id, audit_id):
    response = db.get(f"/api/sampling-audits/{audit_id}", headers=principals["reader"])
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["state"] == "open"
    assert detail["revision"] == 0
    assert detail["population_size"] == 32
    assert detail["sample_size"] == 12
    assert detail["closed_at"] is None
    strata = {row["frame_family"]: row for row in detail["design"]["strata"]}
    assert {name: row["population"] for name, row in strata.items()} == {
        "r55-a": 10, "r60-b": 11, "r70-c": 11,
    }
    assert sum(row["first_draw"] for row in strata.values()) == 12
    assert all(row["first_draw"] >= 1 for row in strata.values())

    units = first_units(db, principals, audit_id)
    assert len(units) == 12
    assert len({unit["umbrella_id"] for unit in units}) == 12
    for unit in units:
        stratum = strata[unit["frame_family"]]
        assert unit["inclusion_probability"] == pytest.approx(
            stratum["first_draw"] / stratum["population"]
        )
        assert unit["status"] == "pending"

    estimate = detail["estimate"]
    assert estimate["revision"] == 0
    assert estimate["missed_rate"]["estimate"] is None
    assert estimate["missed_rate"]["lower"] == 0
    assert estimate["missed_rate"]["upper"] == 1
    assert estimate["missed_count"] == {"lower": 0, "upper": 32}


def test_open_is_replay_safe_and_validates_sample_size(db, principals, dataset_id, audit_id):
    replay = db.post(
        "/api/sampling-audits", headers=principals["analyst"],
        json={"name": "shift-2026-12-02-morning", "dataset_id": dataset_id, "sample_size": 12},
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == audit_id

    conflict = db.post(
        "/api/sampling-audits", headers=principals["analyst"],
        json={"name": "shift-2026-12-02-morning", "dataset_id": dataset_id, "sample_size": 10},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "audit_name_conflict"

    oversized = db.post(
        "/api/sampling-audits", headers=principals["analyst"],
        json={"name": "shift-oversized", "dataset_id": dataset_id, "sample_size": 40},
    )
    assert oversized.status_code == 422
    assert oversized.json()["code"] == "sample_exceeds_population"

    below_strata = db.post(
        "/api/sampling-audits", headers=principals["analyst"],
        json={"name": "shift-below-strata", "dataset_id": dataset_id, "sample_size": 2},
    )
    assert below_strata.status_code == 422
    assert below_strata.json()["code"] == "sample_below_strata"

    missing = db.post(
        "/api/sampling-audits", headers=principals["analyst"],
        json={"name": "shift-missing-dataset", "dataset_id": str(uuid4()), "sample_size": 5},
    )
    assert missing.status_code == 404


def test_open_rejects_batch_without_new_arrivals(db, principals):
    rows = [dict(row, observed=1) for row in sample_rows()]
    response = db.post(
        "/api/umbrella-intakes", headers=principals["analyst"],
        json={"name": "shift-batch-finished.json", "rows": rows},
    )
    assert response.status_code == 201, response.text
    dataset_id = response.json()["id"]
    response = db.post(
        "/api/sampling-audits", headers=principals["analyst"],
        json={"name": "shift-no-arrivals", "dataset_id": dataset_id, "sample_size": 5},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "population_empty"


def test_receipts_weight_first_draw_and_retries_do_not_double_count(db, principals, audit_id):
    units = first_units(db, principals, audit_id)
    first, second = units[0], units[1]

    receipt = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers={**principals["analyst"], "Idempotency-Key": "rcpt-1"},
        json={"umbrella_id": first["umbrella_id"], "outcome": "measured", "missed": True},
    )
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["revision"] == 1
    assert receipt.json()["unit"]["status"] == "measured"

    for key in ("rcpt-1", "rcpt-1b"):
        retry = db.post(
            f"/api/sampling-audits/{audit_id}/receipts", headers={**principals["analyst"], "Idempotency-Key": key},
            json={"umbrella_id": first["umbrella_id"], "outcome": "measured", "missed": True},
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["revision"] == 1
        assert retry.json()["estimate"]["first_draw"]["measured"] == 1

    conflicting = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
        json={"umbrella_id": first["umbrella_id"], "outcome": "measured", "missed": False},
    )
    assert conflicting.status_code == 409
    assert conflicting.json()["code"] == "receipt_final"

    key_conflict = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers={**principals["analyst"], "Idempotency-Key": "rcpt-1"},
        json={"umbrella_id": second["umbrella_id"], "outcome": "measured", "missed": True},
    )
    assert key_conflict.status_code == 409
    assert key_conflict.json()["code"] == "receipt_key_conflict"

    unknown = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
        json={"umbrella_id": "umbrella-999", "outcome": "measured", "missed": True},
    )
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "unit_not_drawn"

    second_receipt = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
        json={"umbrella_id": second["umbrella_id"], "outcome": "measured", "missed": False},
    )
    assert second_receipt.status_code == 200, second_receipt.text
    body = second_receipt.json()
    assert body["revision"] == 2

    weight_first = 1 / first["inclusion_probability"]
    weight_second = 1 / second["inclusion_probability"]
    weight_open = sum(1 / unit["inclusion_probability"] for unit in units[2:])
    estimate = body["estimate"]
    assert estimate["missed_rate"]["estimate"] == pytest.approx(weight_first / (weight_first + weight_second))
    assert estimate["missed_rate"]["lower"] == pytest.approx(weight_first / 32)
    assert estimate["missed_rate"]["upper"] == pytest.approx((weight_first + weight_open) / 32)
    assert estimate["missed_count"]["lower"] == pytest.approx(weight_first)
    assert estimate["missed_count"]["upper"] == pytest.approx(weight_first + weight_open)


def close_out_audit(db, principals, audit_id):
    """量完全部首抽，留一把登记取不到并补抽，再量完补抽后结单。"""
    units = first_units(db, principals, audit_id)
    target = next(unit for unit in units if unit["frame_family"] == "r55-a")
    for index, unit in enumerate(units):
        if unit["umbrella_id"] == target["umbrella_id"]:
            continue
        response = db.post(
            f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
            json={"umbrella_id": unit["umbrella_id"], "outcome": "measured", "missed": index % 2 == 0},
        )
        assert response.status_code == 200, response.text
    unretrievable = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
        json={"umbrella_id": target["umbrella_id"], "outcome": "unretrievable"},
    )
    assert unretrievable.status_code == 200, unretrievable.text
    return target, unretrievable.json()


def test_supplementary_close_signoff_and_late_arrivals(db, principals, audit_id):
    target, body = close_out_audit(db, principals, audit_id)
    supplementary = body["supplementary"]
    assert supplementary is not None
    assert supplementary["frame_family"] == "r55-a"
    assert supplementary["replaces"] == target["umbrella_id"]
    assert supplementary["status"] == "pending"
    detail = db.get(f"/api/sampling-audits/{audit_id}", headers=principals["reader"]).json()
    stratum = next(row for row in detail["design"]["strata"] if row["frame_family"] == "r55-a")
    pool = stratum["population"] - stratum["first_draw"]
    assert supplementary["inclusion_probability"] == pytest.approx(1 / pool)

    early_close = db.post(f"/api/sampling-audits/{audit_id}/close", headers=principals["analyst"])
    assert early_close.status_code == 409
    assert early_close.json()["code"] == "audit_not_ready"

    measured = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
        json={"umbrella_id": supplementary["umbrella_id"], "outcome": "measured", "missed": False},
    )
    assert measured.status_code == 200, measured.text

    closed = db.post(f"/api/sampling-audits/{audit_id}/close", headers=principals["analyst"])
    assert closed.status_code == 200, closed.text
    assert closed.json()["state"] == "closed"
    assert closed.json()["closed_at"] is not None
    again = db.post(f"/api/sampling-audits/{audit_id}/close", headers=principals["analyst"])
    assert again.status_code == 200
    assert again.json()["closed_at"] == closed.json()["closed_at"]

    retry_unretrievable = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
        json={"umbrella_id": target["umbrella_id"], "outcome": "unretrievable"},
    )
    assert retry_unretrievable.status_code == 200
    assert retry_unretrievable.json()["revision"] == closed.json()["revision"]
    supplementary_units = db.get(
        f"/api/sampling-audits/{audit_id}/units?draw=supplementary", headers=principals["reader"],
    ).json()
    assert len(supplementary_units) == 1

    forbidden = db.post(f"/api/sampling-audits/{audit_id}/signoffs", headers=principals["analyst"])
    assert forbidden.status_code == 403
    signed = db.post(f"/api/sampling-audits/{audit_id}/signoffs", headers=principals["reviewer"])
    assert signed.status_code == 201, signed.text
    snapshot = signed.json()
    assert snapshot["signer"] == "reviewer"
    assert snapshot["revision"] == closed.json()["revision"]
    assert snapshot["payload"]["first_draw"]["unretrievable"] == 1
    signed_upper = snapshot["payload"]["missed_rate"]["upper"]
    signed_lower = snapshot["payload"]["missed_rate"]["lower"]

    late = db.post(
        f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
        json={"umbrella_id": target["umbrella_id"], "outcome": "measured", "missed": True},
    )
    assert late.status_code == 200, late.text
    late_body = late.json()
    assert late_body["revision"] == snapshot["revision"] + 1
    assert late_body["estimate"]["first_draw"]["unretrievable"] == 0
    assert late_body["estimate"]["first_draw"]["measured"] == 12
    late_rate = late_body["estimate"]["missed_rate"]
    # 晚到实测收窄区间：未回的权重从不确定区里移除，宽度变窄。
    assert late_rate["lower"] > signed_lower
    assert late_rate["upper"] <= signed_upper
    assert late_rate["upper"] - late_rate["lower"] < signed_upper - signed_lower

    stayed_closed = db.get(f"/api/sampling-audits/{audit_id}", headers=principals["reader"]).json()
    assert stayed_closed["state"] == "closed"
    assert stayed_closed["closed_at"] == closed.json()["closed_at"]
    assert stayed_closed["estimate"]["revision"] == late_body["revision"]

    signoffs = db.get(f"/api/sampling-audits/{audit_id}/signoffs", headers=principals["reader"]).json()
    assert len(signoffs) == 1
    assert signoffs[0]["payload"]["first_draw"]["unretrievable"] == 1
    assert signoffs[0]["payload"]["missed_rate"]["upper"] == signed_upper

    resigned = db.post(f"/api/sampling-audits/{audit_id}/signoffs", headers=principals["reviewer"])
    assert resigned.status_code == 201
    assert resigned.json()["revision"] == late_body["revision"]
    assert resigned.json()["payload"]["first_draw"]["unretrievable"] == 0
    signoffs = db.get(f"/api/sampling-audits/{audit_id}/signoffs", headers=principals["reader"]).json()
    assert [row["revision"] for row in signoffs] == [late_body["revision"], snapshot["revision"]]


def test_stale_recompute_never_overwrites_newer_estimate(db, principals, audit_id):
    from src.database import pool
    from src.models import audits as audit_rows
    from src.services import audits as audit_service

    units = first_units(db, principals, audit_id)
    for unit in units[:2]:
        response = db.post(
            f"/api/sampling-audits/{audit_id}/receipts", headers=principals["analyst"],
            json={"umbrella_id": unit["umbrella_id"], "outcome": "measured", "missed": True},
        )
        assert response.status_code == 200, response.text
    current = db.get(f"/api/sampling-audits/{audit_id}", headers=principals["reader"]).json()["estimate"]
    assert current["revision"] == 2

    with pool.connection() as conn:
        audit = audit_rows.retrieve(conn, UUID(audit_id))
        audit_service.recompute(conn, audit, 0)  # 按旧记录重算的晚到结果
        audit_rows.insert_estimate(conn, UUID(audit_id), 1, {"stale": True})

    after = db.get(f"/api/sampling-audits/{audit_id}", headers=principals["reader"]).json()["estimate"]
    assert after["revision"] == 2
    assert after == current


def test_roles_and_authentication(db, principals, audit_id):
    assert db.get(f"/api/sampling-audits/{audit_id}").status_code == 401
    assert db.post(f"/api/sampling-audits/{audit_id}/close").status_code == 401

    units = first_units(db, principals, audit_id)
    receipt = {"umbrella_id": units[0]["umbrella_id"], "outcome": "measured", "missed": True}
    for role in ("reviewer", "reader"):
        response = db.post(f"/api/sampling-audits/{audit_id}/receipts", headers=principals[role], json=receipt)
        assert response.status_code == 403
    response = db.post(
        "/api/sampling-audits", headers=principals["reviewer"],
        json={"name": "shift-forbidden", "dataset_id": str(uuid4()), "sample_size": 5},
    )
    assert response.status_code == 403
    response = db.post(f"/api/sampling-audits/{audit_id}/signoffs", headers=principals["reader"])
    assert response.status_code == 403
    response = db.get(f"/api/sampling-audits/{audit_id}/signoffs", headers=principals["reader"])
    assert response.status_code == 200
