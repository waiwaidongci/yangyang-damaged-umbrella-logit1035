import secrets
from uuid import uuid4

from src.database import pool
from src.domain import sampling
from src.enums import AuditState, Draw, ReceiptOutcome, UnitStatus
from src.errors import Problem
from src.models import audit as events
from src.models import audits, datasets


def _population(dataset):
    # 新送修伞：批次里尚未完成处置量取的行。
    return [
        {"umbrella_id": row["id"], "frame_family": row["frame_family"]}
        for row in dataset["rows"]
        if not row["observed"]
    ]


def open_audit(data, actor_id):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, data.dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        population = _population(dataset)
        if not population:
            raise Problem(422, "population_empty", "该批次没有新送修伞（observed=0）。")
        if data.sample_size > len(population):
            raise Problem(422, "sample_exceeds_population", "抽样量超过本批新送修伞总数。")
        if data.sample_size < len({row["frame_family"] for row in population}):
            raise Problem(422, "sample_below_strata", "抽样量至少要覆盖每种伞架规格。")
        seed = secrets.token_hex(8)
        units, design = sampling.first_draw(population, data.sample_size, seed)
        row, created = audits.insert(
            conn, uuid4(), data.name, dataset["id"], dataset["checksum"],
            len(population), data.sample_size, seed, design, actor_id,
        )
        if created:
            # 开查即锁定首抽伞、入选概率、随机种子与批次校验和。
            audits.insert_units(conn, row["id"], units)
            pending = [dict(unit, status=UnitStatus.PENDING, missed=None) for unit in units]
            audits.insert_estimate(conn, row["id"], 0, {**sampling.estimate(len(population), pending, []), "revision": 0})
            events.record(conn, actor_id, "sampling_audit.opened", row["id"], {
                "dataset_id": str(dataset["id"]), "population": len(population), "sample_size": data.sample_size,
            })
        elif row["dataset_id"] != dataset["id"] or row["sample_size"] != data.sample_size:
            raise Problem(409, "audit_name_conflict", "That name already identifies a different sampling audit.")
        audit_id = row["id"]
    return detail(audit_id)


def record_receipt(audit_id, data, actor_id, key):
    with pool.connection() as conn:
        audit = audits.retrieve(conn, audit_id, lock=True)
        if audit is None:
            raise Problem(404, "audit_missing", "Sampling audit was not found.")
        if key is not None:
            holder = audits.unit_by_receipt_key(conn, audit_id, key)
            if holder is not None and holder["umbrella_id"] != data.umbrella_id:
                raise Problem(409, "receipt_key_conflict", "Use a different idempotency key for this receipt.")
        unit = audits.unit(conn, audit_id, data.umbrella_id)
        if unit is None:
            raise Problem(404, "unit_not_drawn", "该伞不在本单的锁定样本里。")
        supplementary = None
        if unit["status"] == UnitStatus.MEASURED:
            if data.outcome != ReceiptOutcome.MEASURED or data.missed != unit["missed"]:
                raise Problem(409, "receipt_final", "实测回执已入账，不能改写。")
            # 回执重试：原样返回，不重复计数。
        elif data.outcome == ReceiptOutcome.UNRETRIEVABLE:
            if unit["status"] == UnitStatus.PENDING:
                unit = audits.mark_unretrievable(conn, audit_id, data.umbrella_id, key)
                if unit["draw"] == Draw.FIRST and audit["state"] == AuditState.OPEN:
                    supplementary = _draw_supplementary(conn, audit, unit, actor_id)
                _accept(conn, audit, unit, actor_id)
            # 已登记取不到的重试：原样返回，不重复计数。
        else:
            # 实测回执：pending 正常入账；unretrievable 属晚到实测，结单后照收并收窄区间。
            unit = audits.mark_measured(conn, audit_id, data.umbrella_id, data.missed, key)
            _accept(conn, audit, unit, actor_id)
        estimate = audits.current_estimate(conn, audit_id)
        return {
            "unit": unit, "revision": estimate["revision"],
            "estimate": estimate["payload"], "supplementary": supplementary,
        }


def _accept(conn, audit, unit, actor_id):
    revision = audits.bump_revision(conn, audit["id"])
    recompute(conn, audit, revision)
    events.record(conn, actor_id, "sampling_audit.receipt", audit["id"], {
        "umbrella_id": unit["umbrella_id"], "status": unit["status"], "revision": revision,
    })


def _draw_supplementary(conn, audit, unit, actor_id):
    dataset = datasets.retrieve(conn, audit["dataset_id"])
    drawn = {row["umbrella_id"] for row in audits.units(conn, audit["id"])}
    candidates = sorted(
        row["umbrella_id"] for row in _population(dataset)
        if row["frame_family"] == unit["frame_family"] and row["umbrella_id"] not in drawn
    )
    if not candidates:
        events.record(conn, actor_id, "sampling_audit.supplementary_exhausted", audit["id"], {
            "umbrella_id": unit["umbrella_id"], "frame_family": unit["frame_family"],
        })
        return None
    chosen = sampling.supplementary_pick(candidates, audit["seed"], unit["umbrella_id"])
    audits.insert_units(conn, audit["id"], [{
        "umbrella_id": chosen, "frame_family": unit["frame_family"], "draw": Draw.SUPPLEMENTARY.value,
        "inclusion_probability": 1 / len(candidates), "replaces": unit["umbrella_id"],
    }])
    events.record(conn, actor_id, "sampling_audit.supplementary", audit["id"], {
        "umbrella_id": chosen, "replaces": unit["umbrella_id"], "frame_family": unit["frame_family"],
    })
    return audits.unit(conn, audit["id"], chosen)


def recompute(conn, audit, revision):
    """按锁定的首抽设计重算；按旧记录算出的晚到版本被版本守卫挡下，不覆盖新版。"""
    first = audits.units(conn, audit["id"], draw=Draw.FIRST.value)
    supplementary = audits.units(conn, audit["id"], draw=Draw.SUPPLEMENTARY.value)
    payload = {**sampling.estimate(audit["population_size"], first, supplementary), "revision": revision}
    audits.insert_estimate(conn, audit["id"], revision, payload)
    return payload


def close(audit_id, actor_id):
    with pool.connection() as conn:
        audit = audits.retrieve(conn, audit_id, lock=True)
        if audit is None:
            raise Problem(404, "audit_missing", "Sampling audit was not found.")
        if audit["state"] == AuditState.OPEN:
            counts = audits.status_counts(conn, audit_id)
            pending = sum(n for (_draw, status), n in counts.items() if status == UnitStatus.PENDING)
            if pending:
                raise Problem(409, "audit_not_ready", f"还有 {pending} 把已抽伞未回执，补抽做完才能结单。")
            audits.close(conn, audit_id)
            events.record(conn, actor_id, "sampling_audit.closed", audit_id, {"revision": audit["revision"]})
    return detail(audit_id)


def signoff(audit_id, actor_id):
    with pool.connection() as conn:
        audit = audits.retrieve(conn, audit_id, lock=True)
        if audit is None:
            raise Problem(404, "audit_missing", "Sampling audit was not found.")
        if audit["state"] != AuditState.CLOSED:
            raise Problem(409, "audit_open", "结单后才能收班签核。")
        estimate = audits.current_estimate(conn, audit_id)
        created = audits.insert_signoff(conn, uuid4(), audit_id, estimate["revision"], estimate["payload"], actor_id)
        row = audits.signoff_by_revision(conn, audit_id, estimate["revision"])
        if created:
            events.record(conn, actor_id, "sampling_audit.signed", audit_id, {
                "revision": estimate["revision"], "signoff_id": str(row["id"]),
            })
        return row


def detail(audit_id):
    with pool.connection() as conn:
        audit = audits.retrieve(conn, audit_id)
        if audit is None:
            raise Problem(404, "audit_missing", "Sampling audit was not found.")
        estimate = audits.current_estimate(conn, audit_id)
        return {
            **audit, "dataset_sha256": audit["dataset_checksum"],
            "estimate": estimate["payload"] if estimate else None,
        }


def list_audits(limit, offset):
    with pool.connection() as conn:
        return audits.latest(conn, limit, offset)


def list_units(audit_id, draw, limit, offset):
    with pool.connection() as conn:
        if audits.retrieve(conn, audit_id) is None:
            raise Problem(404, "audit_missing", "Sampling audit was not found.")
        return audits.units(conn, audit_id, draw=draw.value if draw else None, limit=limit, offset=offset)


def list_signoffs(audit_id):
    with pool.connection() as conn:
        if audits.retrieve(conn, audit_id) is None:
            raise Problem(404, "audit_missing", "Sampling audit was not found.")
        return audits.signoffs(conn, audit_id)
