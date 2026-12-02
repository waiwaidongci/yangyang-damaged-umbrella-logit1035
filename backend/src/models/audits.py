from psycopg.types.json import Jsonb


SUMMARY = ("id, name, dataset_id, dataset_checksum, population_size, sample_size, "
           "seed, state, revision, design, created_at, closed_at")


def insert(conn, audit_id, name, dataset_id, checksum, population_size, sample_size, seed, design, actor_id):
    created = conn.execute(
        f"""INSERT INTO sampling_audits(id,name,dataset_id,dataset_checksum,population_size,sample_size,seed,design,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING RETURNING {SUMMARY}""",
        (audit_id, name, dataset_id, checksum, population_size, sample_size, seed, Jsonb(design), actor_id),
    ).fetchone()
    if created:
        return created, True
    return conn.execute(f"SELECT {SUMMARY} FROM sampling_audits WHERE name=%s", (name,)).fetchone(), False


def retrieve(conn, audit_id, lock=False):
    statement = f"SELECT {SUMMARY} FROM sampling_audits WHERE id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (audit_id,)).fetchone()


def latest(conn, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM sampling_audits ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def bump_revision(conn, audit_id):
    return conn.execute(
        "UPDATE sampling_audits SET revision=revision+1 WHERE id=%s RETURNING revision", (audit_id,),
    ).fetchone()["revision"]


def close(conn, audit_id):
    return conn.execute(
        f"UPDATE sampling_audits SET state='closed', closed_at=now() WHERE id=%s AND state='open' RETURNING {SUMMARY}",
        (audit_id,),
    ).fetchone()


def insert_units(conn, audit_id, units):
    for unit in units:
        conn.execute(
            """INSERT INTO sampling_audit_units(audit_id,umbrella_id,frame_family,draw,inclusion_probability,replaces)
            VALUES (%s,%s,%s,%s,%s,%s)""",
            (audit_id, unit["umbrella_id"], unit["frame_family"], unit["draw"],
             unit["inclusion_probability"], unit["replaces"]),
        )


def units(conn, audit_id, draw=None, limit=None, offset=0):
    query = "SELECT * FROM sampling_audit_units WHERE audit_id=%s"
    args = [audit_id]
    if draw is not None:
        query += " AND draw=%s"
        args.append(draw)
    query += " ORDER BY draw, frame_family, umbrella_id"
    if limit is not None:
        query += " LIMIT %s OFFSET %s"
        args += [limit, offset]
    return conn.execute(query, args).fetchall()


def unit(conn, audit_id, umbrella_id):
    return conn.execute(
        "SELECT * FROM sampling_audit_units WHERE audit_id=%s AND umbrella_id=%s",
        (audit_id, umbrella_id),
    ).fetchone()


def unit_by_receipt_key(conn, audit_id, key):
    return conn.execute(
        "SELECT * FROM sampling_audit_units WHERE audit_id=%s AND receipt_key=%s",
        (audit_id, key),
    ).fetchone()


def mark_unretrievable(conn, audit_id, umbrella_id, key):
    return conn.execute(
        """UPDATE sampling_audit_units SET status='unretrievable', receipt_key=COALESCE(%s, receipt_key)
        WHERE audit_id=%s AND umbrella_id=%s AND status='pending' RETURNING *""",
        (key, audit_id, umbrella_id),
    ).fetchone()


def mark_measured(conn, audit_id, umbrella_id, missed, key):
    return conn.execute(
        """UPDATE sampling_audit_units SET status='measured', missed=%s,
        receipt_key=COALESCE(%s, receipt_key), measured_at=now()
        WHERE audit_id=%s AND umbrella_id=%s AND status IN ('pending','unretrievable') RETURNING *""",
        (missed, key, audit_id, umbrella_id),
    ).fetchone()


def status_counts(conn, audit_id):
    rows = conn.execute(
        "SELECT draw, status, count(*) AS n FROM sampling_audit_units WHERE audit_id=%s GROUP BY draw, status",
        (audit_id,),
    ).fetchall()
    return {(row["draw"], row["status"]): row["n"] for row in rows}


def insert_estimate(conn, audit_id, revision, payload):
    # 按旧记录重算的晚到版本在这里被主键挡下，不覆盖新版。
    return conn.execute(
        """INSERT INTO sampling_audit_estimates(audit_id,revision,payload) VALUES (%s,%s,%s)
        ON CONFLICT(audit_id,revision) DO NOTHING RETURNING revision""",
        (audit_id, revision, Jsonb(payload)),
    ).fetchone()


def current_estimate(conn, audit_id):
    return conn.execute(
        """SELECT revision, payload, created_at FROM sampling_audit_estimates
        WHERE audit_id=%s ORDER BY revision DESC LIMIT 1""",
        (audit_id,),
    ).fetchone()


def insert_signoff(conn, signoff_id, audit_id, revision, payload, actor_id):
    created = conn.execute(
        """INSERT INTO sampling_audit_signoffs(id,audit_id,revision,payload,signed_by)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT(audit_id,revision) DO NOTHING RETURNING id""",
        (signoff_id, audit_id, revision, Jsonb(payload), actor_id),
    ).fetchone()
    return created is not None


def signoff_by_revision(conn, audit_id, revision):
    return conn.execute(
        """SELECT s.id, s.audit_id, s.revision, s.payload, s.created_at, u.username AS signer
        FROM sampling_audit_signoffs s LEFT JOIN users u ON u.id=s.signed_by
        WHERE s.audit_id=%s AND s.revision=%s""",
        (audit_id, revision),
    ).fetchone()


def signoffs(conn, audit_id):
    return conn.execute(
        """SELECT s.id, s.audit_id, s.revision, s.payload, s.created_at, u.username AS signer
        FROM sampling_audit_signoffs s LEFT JOIN users u ON u.id=s.signed_by
        WHERE s.audit_id=%s ORDER BY s.revision DESC, s.id DESC""",
        (audit_id,),
    ).fetchall()
