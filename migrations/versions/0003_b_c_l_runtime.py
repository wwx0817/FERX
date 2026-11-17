"""Exact B30ad/C0b43/L1ef inputs: one 0002 successor; no model imports.

This schema does not grant missing identity/approval/publish providers. The L
proposal's heading says four tables but enumerates five; all five are preserved.
C's outbound intent is persisted in its claim row, in the same transaction.
"""

from alembic import op

from ferx.bootstrap.p1_runtime import MIGRATION_ROLE_GUARD_SQL, ExecutionPermit

revision = "0003_b_c_l_runtime"
down_revision = "0002_d_g_runtime"
branch_labels = None
depends_on = None

INPUT_SOURCES = {
    "B": "30adadc46c1b19ddfe1b8b52463ae216a50455ce",
    "C": "0b4367c429a21385dd895010540bba603d0d2f90",
    "L": "1efce7e22597281a48040c2ee28cc27cdb3f8ff3",
}
TABLE_PRIVILEGES = {
    "b_session": ("SELECT", "INSERT"),
    "b_message": ("SELECT", "INSERT"),
    "b_run": ("SELECT", "INSERT"),
    "b_idempotency": ("SELECT", "INSERT"),
    "c_task": ("SELECT", "INSERT"),
    "c_operation": ("SELECT", "INSERT"),
    "c_approval": ("SELECT", "INSERT"),
    "c_claim": ("SELECT", "INSERT"),
    "c_idempotency": ("SELECT", "INSERT"),
    "l_instance_profile_revision": ("SELECT", "INSERT"),
    "l_instance_profile": ("SELECT", "INSERT"),
    "l_instance_route": ("SELECT", "INSERT"),
    "l_instance_term_example": ("SELECT", "INSERT"),
    "l_publish_request": ("SELECT", "INSERT"),
}
COLUMN_UPDATES = {
    "b_session": ("revision", "audit_ref"),
    "b_run": ("run_status", "audit_ref"),
    "c_task": ("state", "audit_ref"),
    "c_operation": (
        "state",
        "target_ref",
        "action",
        "param_digest",
        "quantity",
        "revision",
        "bound_digest",
        "approval_id",
        "approval_state",
        "approval_expires_at",
        "claim_proof_id",
        "claim_state",
        "holder_id",
        "lease_epoch",
        "lease_expires_at",
        "intent_id",
        "intent_state",
        "handling",
        "readback_state",
        "not_sent_evidence_ref",
        "audit_ref",
    ),
    "c_approval": ("state", "audit_ref"),
    "c_claim": ("state", "intent_state", "audit_ref"),
    "l_instance_profile": ("revision", "canonical_sha256"),
}

SCHEMA_SQL = (
    """CREATE TABLE public.b_session (
        tenant_id UUID NOT NULL, session_id UUID NOT NULL CHECK (session_id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
        principal_id UUID NOT NULL, role_id TEXT, department_id TEXT,
        binding_scope TEXT, mode_at_creation TEXT NOT NULL,
        execution_environment_ref TEXT CHECK (execution_environment_ref IS NULL),
        revision BIGINT NOT NULL CHECK (revision >= 1),
        created_seq BIGINT NOT NULL CHECK (created_seq >= 1),
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, session_id),
        UNIQUE (tenant_id, created_seq),
        FOREIGN KEY (tenant_id, principal_id)
            REFERENCES public.d_principals (tenant_id, principal_id),
        FOREIGN KEY (tenant_id, audit_ref)
            REFERENCES public.d_audit_events (tenant_id, audit_ref),
        CHECK (mode_at_creation IN ('AGENT_PLACEHOLDER','BOT_PLACEHOLDER')),
        CHECK ((role_id IS NULL AND department_id IS NULL AND binding_scope IS NULL)
            OR (role_id IS NOT NULL AND binding_scope IS NOT NULL AND binding_scope = 'ROLE_DEDICATED')),
        CHECK (role_id IS NULL OR char_length(role_id) > 0),
        CHECK (department_id IS NULL OR char_length(department_id) > 0)
    )""",
    """CREATE TABLE public.b_message (
        tenant_id UUID NOT NULL, message_id UUID NOT NULL CHECK (message_id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'), session_id UUID NOT NULL CHECK (session_id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
        source_label TEXT NOT NULL CHECK (source_label IN ('USER_TEXT','EXTERNAL_TEXT','MODEL_OUTPUT')),
        content TEXT NOT NULL CHECK (char_length(content) BETWEEN 1 AND 8192),
        trust TEXT NOT NULL CHECK (trust = 'UNTRUSTED'),
        effect TEXT NOT NULL CHECK (effect = 'NONE'),
        revision_after BIGINT NOT NULL CHECK (revision_after >= 2),
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, message_id),
        UNIQUE (tenant_id, session_id, revision_after),
        FOREIGN KEY (tenant_id, session_id) REFERENCES public.b_session (tenant_id, session_id),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)
    )""",
    """CREATE TABLE public.b_run (
        tenant_id UUID NOT NULL, run_id UUID NOT NULL CHECK (run_id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'), session_id UUID NOT NULL CHECK (session_id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
        revision_after BIGINT NOT NULL CHECK (revision_after >= 2),
        run_status TEXT NOT NULL CHECK (run_status IN ('SIMULATED_RECORDED','CANCELLED','TIMED_OUT','RESULT_UNKNOWN')),
        output_origin TEXT NOT NULL CHECK (output_origin = 'SIMULATED'),
        data_origin TEXT NOT NULL CHECK (data_origin = 'SYNTHETIC'),
        model_connection TEXT NOT NULL CHECK (model_connection = 'NOT_CONNECTED'),
        completion_text TEXT CHECK (completion_text IS NULL),
        versions JSONB NOT NULL CHECK (versions = '{"model_version":null,"prompt_version":null,"agent_version":null,"status":"NOT_CONNECTED","adapter_key":"SIMULATED_PLACEHOLDER","route_status":"NOT_IN_P1"}'::jsonb),
        usage JSONB NOT NULL CHECK (usage = '{"status":"UNKNOWN","input_tokens":null,"output_tokens":null}'::jsonb),
        cost JSONB NOT NULL CHECK (cost = '{"status":"UNKNOWN","amount":null,"currency":null}'::jsonb),
        ambiguity_status TEXT NOT NULL CHECK (ambiguity_status = 'AMBIGUITY_UNRESOLVED'),
        supervisor_status TEXT NOT NULL CHECK (supervisor_status = 'NOT_IN_P1'),
        review_status TEXT NOT NULL CHECK (review_status = 'NOT_IN_P1'),
        feedback_ref TEXT CHECK (feedback_ref IS NULL),
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, run_id),
        UNIQUE (tenant_id, session_id, revision_after),
        FOREIGN KEY (tenant_id, session_id) REFERENCES public.b_session (tenant_id, session_id),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)
    )""",
    """CREATE TABLE public.b_idempotency (
        tenant_id UUID NOT NULL, operation TEXT NOT NULL,
        idempotency_key UUID NOT NULL CHECK (idempotency_key::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'), payload_hash TEXT NOT NULL,
        kind TEXT NOT NULL, output JSONB, error_code TEXT, error_reason TEXT,
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, operation, idempotency_key),
        CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
        CHECK ((kind = 'SUCCESS' AND output IS NOT NULL AND jsonb_typeof(output) = 'object'
                AND error_code IS NULL AND error_reason IS NULL)
            OR (kind = 'ERROR' AND output IS NULL AND error_code IS NOT NULL)),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)
    )""",
    """CREATE TABLE public.c_task (
        tenant_id UUID NOT NULL, task_id UUID NOT NULL, owner_principal_id UUID NOT NULL,
        flow_key TEXT NOT NULL CHECK (flow_key = 'fixed.record-only'),
        state TEXT NOT NULL CHECK (state IN ('OPEN','PAUSED','CANCELLED','CLOSED')),
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, task_id),
        FOREIGN KEY (tenant_id, owner_principal_id) REFERENCES public.d_principals (tenant_id, principal_id),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)
    )""",
    """CREATE TABLE public.c_operation (
        tenant_id UUID NOT NULL, operation_id UUID NOT NULL, task_id UUID NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('AWAITING_DECISION','APPROVED','REJECTED','CLAIMED','UNKNOWN','SIMULATED_RECORDED','SUCCEEDED','FAILED_NOT_SENT')),
        target_ref TEXT NOT NULL CHECK (char_length(target_ref) > 0),
        action TEXT NOT NULL CHECK (action = 'record'),
        param_digest TEXT NOT NULL CHECK (param_digest ~ '^[0-9a-f]{64}$'),
        quantity BIGINT NOT NULL CHECK (quantity >= 1),
        revision BIGINT NOT NULL CHECK (revision >= 1),
        bound_digest TEXT NOT NULL CHECK (bound_digest ~ '^[0-9a-f]{64}$'),
        origin_idempotency_key UUID NOT NULL,
        approval_id UUID, approval_state TEXT NOT NULL DEFAULT 'PENDING',
        approval_expires_at TIMESTAMPTZ,
        approval_reusable BOOLEAN NOT NULL DEFAULT false CHECK (NOT approval_reusable),
        claim_proof_id UUID, claim_state TEXT NOT NULL DEFAULT 'UNCLAIMED',
        holder_id TEXT, lease_epoch BIGINT, lease_expires_at TIMESTAMPTZ,
        intent_id UUID, intent_state TEXT NOT NULL DEFAULT 'ABSENT',
        handling TEXT CHECK (handling IS NULL OR handling = 'NEEDS_HUMAN'),
        readback_state TEXT NOT NULL DEFAULT 'NONE' CHECK (readback_state IN ('NONE','MATCH','NOT_MATCH')),
        not_sent_evidence_ref TEXT,
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, operation_id),
        FOREIGN KEY (tenant_id, task_id) REFERENCES public.c_task (tenant_id, task_id),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref),
        CHECK ((approval_id IS NULL AND approval_state = 'PENDING')
            OR (approval_id IS NOT NULL AND approval_state IN ('APPROVED','REJECTED','REVOKED','CONSUMED')
                AND approval_expires_at IS NOT NULL)),
        CHECK ((claim_proof_id IS NULL AND claim_state = 'UNCLAIMED' AND holder_id IS NULL
                AND lease_epoch IS NULL AND lease_expires_at IS NULL AND intent_id IS NULL AND intent_state = 'ABSENT')
            OR (claim_proof_id IS NOT NULL AND claim_state IN ('CLAIMED','CONSUMED','RELEASED_NOT_SENT')
                AND holder_id IS NOT NULL AND char_length(holder_id) > 0 AND lease_epoch IS NOT NULL AND lease_epoch >= 1
                AND lease_expires_at IS NOT NULL AND intent_id IS NOT NULL AND intent_state IN ('PERSISTED','UNKNOWN'))),
        CHECK ((state = 'AWAITING_DECISION' AND approval_state = 'PENDING')
            OR (state = 'APPROVED' AND approval_state = 'APPROVED')
            OR (state = 'REJECTED' AND approval_state = 'REJECTED')
            OR (state = 'CLAIMED' AND approval_state = 'APPROVED' AND claim_state = 'CLAIMED' AND intent_state = 'PERSISTED')
            OR (state = 'UNKNOWN' AND approval_state = 'APPROVED' AND claim_state = 'CLAIMED' AND intent_state = 'UNKNOWN')
            OR (state = 'SIMULATED_RECORDED' AND approval_state = 'CONSUMED' AND claim_state = 'CONSUMED')
            OR (state = 'SUCCEEDED' AND approval_state = 'APPROVED' AND claim_state = 'CLAIMED' AND intent_state = 'UNKNOWN')
            OR (state = 'FAILED_NOT_SENT' AND approval_state = 'REVOKED' AND claim_state = 'RELEASED_NOT_SENT')),
        CHECK (state <> 'SUCCEEDED' OR readback_state = 'MATCH'),
        CHECK (state <> 'FAILED_NOT_SENT' OR (not_sent_evidence_ref IS NOT NULL AND char_length(not_sent_evidence_ref) > 0))
    )""",
    """CREATE TABLE public.c_approval (
        tenant_id UUID NOT NULL, operation_id UUID NOT NULL, approval_id UUID NOT NULL,
        target_ref TEXT NOT NULL, action TEXT NOT NULL,
        param_digest TEXT NOT NULL CHECK (param_digest ~ '^[0-9a-f]{64}$'),
        quantity BIGINT NOT NULL CHECK (quantity >= 1), revision BIGINT NOT NULL CHECK (revision >= 1),
        bound_digest TEXT NOT NULL CHECK (bound_digest ~ '^[0-9a-f]{64}$'),
        expires_at TIMESTAMPTZ NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('APPROVED','REJECTED','REVOKED','CONSUMED')),
        reusable BOOLEAN NOT NULL DEFAULT false CHECK (NOT reusable),
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, approval_id),
        UNIQUE (tenant_id, operation_id, approval_id, target_ref, action, param_digest,
            quantity, revision, bound_digest, state, expires_at),
        FOREIGN KEY (tenant_id, operation_id) REFERENCES public.c_operation (tenant_id, operation_id),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)
    )""",
    """CREATE TABLE public.c_claim (
        tenant_id UUID NOT NULL, operation_id UUID NOT NULL, claim_proof_id UUID NOT NULL,
        intent_id UUID NOT NULL, holder_id TEXT NOT NULL CHECK (char_length(holder_id) > 0),
        lease_epoch BIGINT NOT NULL CHECK (lease_epoch >= 1),
        lease_expires_at TIMESTAMPTZ NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('CLAIMED','CONSUMED','RELEASED_NOT_SENT')),
        intent_state TEXT NOT NULL CHECK (intent_state IN ('PERSISTED','UNKNOWN')),
        external_request_sent BOOLEAN NOT NULL DEFAULT false CHECK (NOT external_request_sent),
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, claim_proof_id),
        UNIQUE (tenant_id, intent_id),
        UNIQUE (tenant_id, operation_id, lease_epoch),
        UNIQUE (tenant_id, operation_id, claim_proof_id, intent_id, holder_id,
            lease_epoch, lease_expires_at, state, intent_state),
        FOREIGN KEY (tenant_id, operation_id) REFERENCES public.c_operation (tenant_id, operation_id),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)
    )""",
    """ALTER TABLE public.c_operation ADD CONSTRAINT c_approval_exact_binding
        FOREIGN KEY (tenant_id, operation_id, approval_id, target_ref, action, param_digest,
            quantity, revision, bound_digest, approval_state, approval_expires_at)
        REFERENCES public.c_approval (tenant_id, operation_id, approval_id, target_ref, action,
            param_digest, quantity, revision, bound_digest, state, expires_at)
        DEFERRABLE INITIALLY DEFERRED""",
    """ALTER TABLE public.c_operation ADD CONSTRAINT c_current_lease_fence
        FOREIGN KEY (tenant_id, operation_id, claim_proof_id, intent_id, holder_id,
            lease_epoch, lease_expires_at, claim_state, intent_state)
        REFERENCES public.c_claim (tenant_id, operation_id, claim_proof_id, intent_id,
            holder_id, lease_epoch, lease_expires_at, state, intent_state)
        DEFERRABLE INITIALLY DEFERRED""",
    """CREATE TABLE public.c_idempotency (
        tenant_id UUID NOT NULL, operation TEXT NOT NULL, idempotency_key UUID NOT NULL,
        payload_hash TEXT NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
        kind TEXT NOT NULL, output JSONB, error_code TEXT, error_reason TEXT,
        audit_ref UUID NOT NULL,
        PRIMARY KEY (tenant_id, operation, idempotency_key),
        CHECK ((kind = 'SUCCESS' AND output IS NOT NULL AND jsonb_typeof(output) = 'object'
                AND error_code IS NULL AND error_reason IS NULL)
            OR (kind = 'ERROR' AND output IS NULL AND error_code IS NOT NULL)),
        FOREIGN KEY (tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)
    )""",
    """CREATE TABLE public.l_instance_profile_revision (
        tenant_id TEXT NOT NULL CHECK (char_length(tenant_id) > 0),
        profile_id UUID NOT NULL, revision INTEGER NOT NULL CHECK (revision >= 1),
        deployment_class TEXT NOT NULL CHECK (deployment_class = 'SYNTHETIC_DEV'),
        data_origin TEXT NOT NULL CHECK (data_origin IN ('SYNTHETIC','PUBLIC_REFERENCE','ENTERPRISE_SUPPLIED_UNVERIFIED')),
        display_name TEXT NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 80),
        mode TEXT NOT NULL CHECK (mode IN ('AGENT_PLACEHOLDER','BOT_PLACEHOLDER')),
        module_a TEXT NOT NULL CHECK (module_a IN ('SELECTED','NOT_SELECTED')),
        module_b TEXT NOT NULL CHECK (module_b IN ('SELECTED','NOT_SELECTED')),
        module_c TEXT NOT NULL CHECK (module_c IN ('SELECTED','NOT_SELECTED')),
        module_d TEXT NOT NULL CHECK (module_d IN ('SELECTED','NOT_SELECTED')),
        module_e TEXT NOT NULL CHECK (module_e IN ('SELECTED','NOT_SELECTED')),
        module_f TEXT NOT NULL CHECK (module_f IN ('SELECTED','NOT_SELECTED')),
        module_g TEXT NOT NULL CHECK (module_g IN ('SELECTED','NOT_SELECTED')),
        module_h TEXT NOT NULL CHECK (module_h IN ('SELECTED','NOT_SELECTED')),
        module_i TEXT NOT NULL CHECK (module_i IN ('SELECTED','NOT_SELECTED')),
        module_j TEXT NOT NULL CHECK (module_j IN ('SELECTED','NOT_SELECTED')),
        module_k TEXT NOT NULL CHECK (module_k IN ('SELECTED','NOT_SELECTED')),
        module_l TEXT NOT NULL CHECK (module_l IN ('SELECTED','NOT_SELECTED')),
        effective_enablement TEXT NOT NULL CHECK (effective_enablement = 'NOT_EVALUATED'),
        payload_hash TEXT NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
        canonical_sha256 TEXT NOT NULL CHECK (canonical_sha256 ~ '^[0-9a-f]{64}$'),
        canonical_body JSONB NOT NULL CHECK (jsonb_typeof(canonical_body) = 'object'),
        committed_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (tenant_id, profile_id, revision),
        UNIQUE (tenant_id, revision),
        UNIQUE (tenant_id, profile_id, canonical_sha256),
        UNIQUE (tenant_id, profile_id, revision, canonical_sha256),
        CHECK (canonical_body ?& ARRAY['tenant_id','profile_id','revision','deployment_class','data_origin','display_name','mode','module_selection','responsibility_routes','term_examples']
            AND canonical_body - ARRAY['tenant_id','profile_id','revision','deployment_class','data_origin','display_name','mode','module_selection','responsibility_routes','term_examples'] = '{}'::jsonb),
        CHECK (canonical_body->'tenant_id' = to_jsonb(tenant_id)
            AND canonical_body->'profile_id' = to_jsonb(profile_id::text)
            AND canonical_body->'revision' = to_jsonb(revision)
            AND canonical_body->'deployment_class' = to_jsonb(deployment_class)
            AND canonical_body->'data_origin' = to_jsonb(data_origin)
            AND canonical_body->'display_name' = to_jsonb(display_name)
            AND canonical_body->'mode' = to_jsonb(mode)),
        CHECK (canonical_body->'module_selection' = jsonb_build_object(
            'A',module_a,'B',module_b,'C',module_c,'D',module_d,'E',module_e,'F',module_f,
            'G',module_g,'H',module_h,'I',module_i,'J',module_j,'K',module_k,'L',module_l)),
        CHECK (jsonb_typeof(canonical_body->'responsibility_routes') = 'array'
            AND jsonb_typeof(canonical_body->'term_examples') = 'array')
    )""",
    """CREATE TABLE public.l_instance_profile (
        tenant_id TEXT NOT NULL, profile_id UUID NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 1),
        canonical_sha256 TEXT NOT NULL CHECK (canonical_sha256 ~ '^[0-9a-f]{64}$'),
        PRIMARY KEY (tenant_id), UNIQUE (tenant_id, profile_id),
        FOREIGN KEY (tenant_id, profile_id, revision, canonical_sha256)
            REFERENCES public.l_instance_profile_revision (tenant_id, profile_id, revision, canonical_sha256)
            ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
    )""",
    """ALTER TABLE public.l_instance_profile_revision ADD CONSTRAINT l_one_profile_per_tenant
        FOREIGN KEY (tenant_id, profile_id) REFERENCES public.l_instance_profile (tenant_id, profile_id)
        DEFERRABLE INITIALLY DEFERRED""",
    """CREATE TABLE public.l_instance_route (
        tenant_id TEXT NOT NULL, profile_id UUID NOT NULL, revision INTEGER NOT NULL,
        route_id TEXT NOT NULL CHECK (route_id ~ '^[a-z0-9_]{1,64}$'),
        subject_kind TEXT NOT NULL CHECK (subject_kind ~ '^[a-z0-9_]{1,64}$'),
        principal_ref TEXT CHECK (principal_ref IS NULL OR char_length(principal_ref) BETWEEN 1 AND 128),
        post_ref TEXT CHECK (post_ref IS NULL OR char_length(post_ref) BETWEEN 1 AND 128),
        status TEXT NOT NULL CHECK (status IN ('ASSIGNED','PENDING_ASSIGNMENT','REFERENCE_UNCONFIRMED')),
        PRIMARY KEY (tenant_id, profile_id, revision, route_id),
        FOREIGN KEY (tenant_id, profile_id, revision)
            REFERENCES public.l_instance_profile_revision (tenant_id, profile_id, revision),
        CHECK ((status <> 'PENDING_ASSIGNMENT' OR principal_ref IS NULL)
            AND (status <> 'ASSIGNED' OR principal_ref IS NOT NULL))
    )""",
    """CREATE TABLE public.l_instance_term_example (
        tenant_id TEXT NOT NULL, profile_id UUID NOT NULL, revision INTEGER NOT NULL,
        term_id TEXT NOT NULL CHECK (term_id ~ '^[a-z0-9_]{1,64}$'),
        source_label TEXT NOT NULL CHECK (char_length(source_label) BETWEEN 1 AND 80),
        example_text TEXT NOT NULL CHECK (char_length(example_text) BETWEEN 1 AND 200),
        confirmation TEXT NOT NULL CHECK (confirmation = 'EXAMPLE_UNCONFIRMED'),
        data_origin TEXT NOT NULL CHECK (data_origin IN ('SYNTHETIC','PUBLIC_REFERENCE')),
        PRIMARY KEY (tenant_id, profile_id, revision, term_id),
        FOREIGN KEY (tenant_id, profile_id, revision)
            REFERENCES public.l_instance_profile_revision (tenant_id, profile_id, revision)
    )""",
    """CREATE TABLE public.l_publish_request (
        tenant_id TEXT NOT NULL, request_key TEXT NOT NULL,
        payload_hash TEXT NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
        state TEXT NOT NULL CHECK (state IN ('PENDING','UNKNOWN','COMMITTED')),
        profile_id UUID, revision INTEGER, canonical_sha256 TEXT,
        PRIMARY KEY (tenant_id, request_key),
        CHECK (char_length(btrim(request_key, chr(9) || chr(10) || chr(11) || chr(12) || chr(13) || chr(28) || chr(29) || chr(30) || chr(31) || chr(32) || chr(133) || chr(160) || chr(5760) || chr(8192) || chr(8193) || chr(8194) || chr(8195) || chr(8196) || chr(8197) || chr(8198) || chr(8199) || chr(8200) || chr(8201) || chr(8202) || chr(8232) || chr(8233) || chr(8239) || chr(8287) || chr(12288))) > 0),
        CHECK ((state = 'COMMITTED' AND profile_id IS NOT NULL AND revision IS NOT NULL AND revision >= 1
                AND canonical_sha256 IS NOT NULL)
            OR (state IN ('PENDING','UNKNOWN') AND profile_id IS NULL AND revision IS NULL
                AND canonical_sha256 IS NULL)),
        FOREIGN KEY (tenant_id, profile_id, revision, canonical_sha256)
            REFERENCES public.l_instance_profile_revision (tenant_id, profile_id, revision, canonical_sha256)
    )""",
)

# All identifiers are fixed module constants, never input/request interpolation.
RLS_SQL = tuple(
    statement
    for table in TABLE_PRIVILEGES
    for statement in (
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY {table}_tenant ON public.{table} FOR ALL TO ferx_business_runtime "
        "USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')"
        + ("" if table.startswith("l_") else "::uuid")
        + ") WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')"
        + ("" if table.startswith("l_") else "::uuid")
        + (
            " AND state IN ('PENDING','UNKNOWN')"
            if table == "l_publish_request"
            else ""
        )
        + ")",
    )
)
GRANTS_SQL = tuple(
    statement
    for table, privileges in TABLE_PRIVILEGES.items()
    for statement in (
        f"REVOKE ALL ON public.{table} FROM PUBLIC, ferx_business_runtime",
        f"GRANT {', '.join(privileges)} ON public.{table} TO ferx_business_runtime",
    )
) + tuple(
    f"GRANT UPDATE ({', '.join(columns)}) ON public.{table} TO ferx_business_runtime"
    for table, columns in COLUMN_UPDATES.items()
)

DROP_ORDER = (
    "l_publish_request",
    "l_instance_term_example",
    "l_instance_route",
    "l_instance_profile",
    "l_instance_profile_revision",
    "c_idempotency",
    "c_claim",
    "c_approval",
    "c_operation",
    "c_task",
    "b_idempotency",
    "b_run",
    "b_message",
    "b_session",
)


def upgrade() -> None:
    op.execute(MIGRATION_ROLE_GUARD_SQL)
    op.execute("SET LOCAL search_path TO pg_catalog, public, pg_temp")
    for statement in SCHEMA_SQL + RLS_SQL + GRANTS_SQL:
        op.execute(statement.replace(":", r"\:"))


def downgrade() -> None:
    config = op.get_context().config
    permit = None if config is None else config.attributes.get("execution_permit")
    if (
        not isinstance(permit, ExecutionPermit)
        or permit.purpose != "MIGRATION"
        or not permit.allow_downgrade
    ):
        raise RuntimeError(
            "destructive downgrade requires an approved disposable DEV action"
        )
    op.execute(MIGRATION_ROLE_GUARD_SQL)
    for statement in (
        "ALTER TABLE public.c_operation DROP CONSTRAINT c_current_lease_fence",
        "ALTER TABLE public.c_operation DROP CONSTRAINT c_approval_exact_binding",
        "ALTER TABLE public.l_instance_profile_revision DROP CONSTRAINT l_one_profile_per_tenant",
    ):
        op.execute(statement)
    for table in DROP_ORDER:
        op.execute("DROP TABLE public." + table)
