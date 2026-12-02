CREATE TABLE sampling_audits (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    dataset_checksum char(64) NOT NULL,
    population_size integer NOT NULL CHECK (population_size >= 1),
    sample_size integer NOT NULL CHECK (sample_size >= 1),
    seed text NOT NULL,
    state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','closed')),
    revision bigint NOT NULL DEFAULT 0,
    design jsonb NOT NULL,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    CHECK (sample_size <= population_size),
    CHECK ((state='closed') = (closed_at IS NOT NULL))
);
CREATE TABLE sampling_audit_units (
    audit_id uuid NOT NULL REFERENCES sampling_audits(id),
    umbrella_id text NOT NULL,
    frame_family text NOT NULL,
    draw text NOT NULL CHECK (draw IN ('first','supplementary')),
    inclusion_probability double precision NOT NULL CHECK (inclusion_probability > 0 AND inclusion_probability <= 1),
    replaces text,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','measured','unretrievable')),
    missed boolean,
    receipt_key text,
    created_at timestamptz NOT NULL DEFAULT now(),
    measured_at timestamptz,
    PRIMARY KEY (audit_id, umbrella_id),
    CHECK ((status='measured') = (missed IS NOT NULL)),
    CHECK ((status='measured') = (measured_at IS NOT NULL)),
    CHECK ((draw='supplementary') = (replaces IS NOT NULL))
);
CREATE UNIQUE INDEX sampling_audit_units_receipt_key
    ON sampling_audit_units (audit_id, receipt_key) WHERE receipt_key IS NOT NULL;
CREATE INDEX sampling_audit_units_status ON sampling_audit_units (audit_id, draw, status);
CREATE TABLE sampling_audit_estimates (
    audit_id uuid NOT NULL REFERENCES sampling_audits(id),
    revision bigint NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (audit_id, revision)
);
CREATE TABLE sampling_audit_signoffs (
    id uuid PRIMARY KEY,
    audit_id uuid NOT NULL REFERENCES sampling_audits(id),
    revision bigint NOT NULL,
    payload jsonb NOT NULL,
    signed_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (audit_id, revision)
);
