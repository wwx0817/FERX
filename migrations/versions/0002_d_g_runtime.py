"""D seven/G five tables; one explicit PostgreSQL revision, no model imports."""

from alembic import op

from ferx.bootstrap.p1_runtime import ExecutionPermit

revision = "0002_d_g_runtime"
down_revision = "0001_public_baseline"
branch_labels = None
depends_on = None

ROLE_GUARD = "DO $ferx$\nBEGIN\n IF current_database() <> 'ferx_business_dev'\n    OR current_user <> 'ferx_business_owner'\n    OR session_user <> 'ferx_business_owner'\n    OR current_setting('server_version_num')::int / 10000 <> 17\n    OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = current_user\n                   AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole)\n    OR NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'ferx_business_runtime'\n                   AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole\n                   AND NOT rolinherit)\n    OR pg_catalog.pg_has_role('ferx_business_runtime', 'ferx_business_owner', 'MEMBER')\n THEN RAISE EXCEPTION 'FERX migration role/database/version not admitted';\n END IF;\nEND;\n$ferx$;"
SCHEMA_SQL = (
    "CREATE TABLE public.d_principals (\n\ttenant_id UUID NOT NULL, \n\tprincipal_id UUID NOT NULL, \n\tcreate_ref VARCHAR(128) NOT NULL, \n\tkind VARCHAR(16) NOT NULL, \n\tissuer VARCHAR(256), \n\tsubject VARCHAR(128), \n\tdepartment_scope JSONB NOT NULL, \n\trevision INTEGER NOT NULL, \n\tidentity_revision INTEGER NOT NULL, \n\tpolicy_revision INTEGER NOT NULL, \n\trevoked BOOLEAN NOT NULL, \n\tPRIMARY KEY (tenant_id, principal_id), \n\tUNIQUE (tenant_id, create_ref), \n\tCHECK ((issuer IS NULL) = (subject IS NULL)), \n\tUNIQUE (tenant_id, issuer, subject), \n\tCHECK (revision > 0 AND identity_revision > 0 AND policy_revision > 0), \n\tCHECK (kind IN ('USER','SERVICE'))\n);",
    "CREATE TABLE public.d_roles (\n\ttenant_id UUID NOT NULL, \n\trole_id UUID NOT NULL, \n\tcreate_ref VARCHAR(128) NOT NULL, \n\trevision INTEGER NOT NULL, \n\trevoked BOOLEAN NOT NULL, \n\tPRIMARY KEY (tenant_id, role_id), \n\tCHECK (revision > 0), \n\tUNIQUE (tenant_id, create_ref)\n);",
    "CREATE TABLE public.d_audit_events (\n\ttenant_id UUID NOT NULL, \n\tevent_id UUID NOT NULL, \n\taudit_ref UUID NOT NULL, \n\taction VARCHAR(128) NOT NULL, \n\toccurred_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tpayload_digest VARCHAR(64) NOT NULL, \n\tpayload JSONB NOT NULL, \n\tPRIMARY KEY (tenant_id, event_id), \n\tUNIQUE (tenant_id, audit_ref)\n);",
    "CREATE TABLE public.g_configurations (\n\ttenant_id UUID NOT NULL, \n\tconfig_id UUID NOT NULL, \n\tmodule_id VARCHAR(1) NOT NULL, \n\tconfig_key VARCHAR(128) NOT NULL, \n\trevision INTEGER NOT NULL, \n\tnext_version_no INTEGER NOT NULL, \n\teffective_version_id UUID, \n\tPRIMARY KEY (tenant_id, config_id), \n\tCHECK (revision > 0 AND next_version_no > 1), \n\tUNIQUE (tenant_id, module_id, config_key)\n);",
    "CREATE TABLE public.g_module_states (\n\ttenant_id UUID NOT NULL, \n\tmodule_id VARCHAR(1) NOT NULL, \n\tstate VARCHAR(16) NOT NULL, \n\trevision INTEGER NOT NULL, \n\tmanifest_version VARCHAR(128) NOT NULL, \n\tPRIMARY KEY (tenant_id, module_id), \n\tCHECK (revision > 0), \n\tCHECK (state IN ('ENABLED','DISABLED'))\n);",
    "CREATE TABLE public.d_principal_roles (\n\ttenant_id UUID NOT NULL, \n\tprincipal_id UUID NOT NULL, \n\trole_id UUID NOT NULL, \n\tPRIMARY KEY (tenant_id, principal_id, role_id), \n\tFOREIGN KEY(tenant_id, role_id) REFERENCES public.d_roles (tenant_id, role_id), \n\tFOREIGN KEY(tenant_id, principal_id) REFERENCES public.d_principals (tenant_id, principal_id)\n);",
    "CREATE TABLE public.d_grants (\n\ttenant_id UUID NOT NULL, \n\tgrant_id UUID NOT NULL, \n\trole_id UUID NOT NULL, \n\tprincipal_id UUID NOT NULL, \n\tpayload JSONB NOT NULL, \n\tPRIMARY KEY (tenant_id, grant_id), \n\tFOREIGN KEY(tenant_id, role_id) REFERENCES public.d_roles (tenant_id, role_id), \n\tFOREIGN KEY(tenant_id, principal_id) REFERENCES public.d_principals (tenant_id, principal_id)\n);",
    "CREATE TABLE public.d_security_requests (\n\ttenant_id UUID NOT NULL, \n\toperation VARCHAR(128) NOT NULL, \n\tidempotency_key UUID NOT NULL, \n\tcanonical_target VARCHAR(256) NOT NULL, \n\tpayload_digest VARCHAR(64) NOT NULL, \n\tstate VARCHAR(16) NOT NULL, \n\treceipt JSONB NOT NULL, \n\taudit_ref UUID, \n\tPRIMARY KEY (tenant_id, operation, idempotency_key), \n\tFOREIGN KEY(tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref), \n\tCHECK (state IN ('COMPLETED','UNKNOWN')), \n\tCHECK ((state = 'COMPLETED') = (audit_ref IS NOT NULL))\n);",
    "CREATE INDEX d_request_target_state ON public.d_security_requests (tenant_id, operation, canonical_target, state);",
    "CREATE TABLE public.d_change_records (\n\ttenant_id UUID NOT NULL, \n\tchange_id UUID NOT NULL, \n\trecord_ref UUID NOT NULL, \n\taudit_ref UUID NOT NULL, \n\tpayload JSONB NOT NULL, \n\tPRIMARY KEY (tenant_id, change_id), \n\tFOREIGN KEY(tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref), \n\tUNIQUE (tenant_id, record_ref)\n);",
    "CREATE TABLE public.g_versions (\n\ttenant_id UUID NOT NULL, \n\tconfig_id UUID NOT NULL, \n\tversion_id UUID NOT NULL, \n\tversion_no INTEGER NOT NULL, \n\tschema_version VARCHAR(128) NOT NULL, \n\tvalidator_version VARCHAR(128) NOT NULL, \n\treference JSONB NOT NULL, \n\tvalues_ref UUID NOT NULL, \n\tvalues_revision INTEGER NOT NULL, \n\tpayload_digest VARCHAR(64) NOT NULL, \n\tparent_version_id UUID, \n\trollback_from UUID, \n\tPRIMARY KEY (tenant_id, config_id, version_id), \n\tFOREIGN KEY(tenant_id, config_id) REFERENCES public.g_configurations (tenant_id, config_id), \n\tUNIQUE (tenant_id, config_id, version_no), \n\tFOREIGN KEY(tenant_id, config_id, parent_version_id) REFERENCES public.g_versions (tenant_id, config_id, version_id), \n\tCHECK (version_no > 0 AND values_revision > 0), \n\tFOREIGN KEY(tenant_id, config_id, rollback_from) REFERENCES public.g_versions (tenant_id, config_id, version_id)\n);",
    "CREATE UNIQUE INDEX g_unique_candidate_values ON public.g_versions (tenant_id, config_id, schema_version, values_ref, values_revision, payload_digest) WHERE rollback_from IS NULL;",
    "CREATE TABLE public.g_requests (\n\ttenant_id UUID NOT NULL, \n\toperation VARCHAR(128) NOT NULL, \n\trequest_key UUID NOT NULL, \n\ttarget VARCHAR(256) NOT NULL, \n\tpayload_digest VARCHAR(64) NOT NULL, \n\tstate VARCHAR(16) NOT NULL, \n\treceipt JSONB, \n\terror_code VARCHAR(128), \n\terror_status INTEGER, \n\taudit_ref UUID, \n\tPRIMARY KEY (tenant_id, operation, request_key), \n\tCHECK ((state = 'COMMITTED' AND receipt IS NOT NULL AND audit_ref IS NOT NULL) OR (state <> 'COMMITTED' AND receipt IS NULL AND audit_ref IS NULL)), \n\tCHECK (state IN ('PENDING','COMMITTED','REJECTED','UNKNOWN')), \n\tCHECK ((state = 'REJECTED' AND error_code IS NOT NULL AND error_status IS NOT NULL AND error_status BETWEEN 400 AND 599) OR (state <> 'REJECTED' AND error_code IS NULL AND error_status IS NULL)), \n\tCONSTRAINT g_requests_d_audit_same_tenant FOREIGN KEY(tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)\n);",
    "CREATE INDEX g_unknown_target ON public.g_requests (tenant_id, target, state);",
    "CREATE TABLE public.g_activation_history (\n\ttenant_id UUID NOT NULL, \n\tconfig_id UUID NOT NULL, \n\tversion_id UUID NOT NULL, \n\taudit_ref UUID NOT NULL, \n\tPRIMARY KEY (tenant_id, config_id, version_id), \n\tFOREIGN KEY(tenant_id, config_id, version_id) REFERENCES public.g_versions (tenant_id, config_id, version_id), \n\tCONSTRAINT g_activation_history_d_audit_same_tenant FOREIGN KEY(tenant_id, audit_ref) REFERENCES public.d_audit_events (tenant_id, audit_ref)\n);",
    "ALTER TABLE public.g_configurations ADD CONSTRAINT g_effective_same_config FOREIGN KEY(tenant_id, config_id, effective_version_id) REFERENCES public.g_versions (tenant_id, config_id, version_id) DEFERRABLE INITIALLY DEFERRED;",
)
RLS_SQL = (
    "ALTER TABLE public.d_audit_events ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.d_audit_events FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY d_audit_events_tenant ON public.d_audit_events FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.d_change_records ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.d_change_records FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY d_change_records_tenant ON public.d_change_records FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.d_grants ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.d_grants FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY d_grants_tenant ON public.d_grants FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.d_principal_roles ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.d_principal_roles FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY d_principal_roles_tenant ON public.d_principal_roles FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.d_principals ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.d_principals FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY d_principals_tenant ON public.d_principals FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.d_roles ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.d_roles FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY d_roles_tenant ON public.d_roles FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.d_security_requests ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.d_security_requests FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY d_security_requests_tenant ON public.d_security_requests FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.g_activation_history ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.g_activation_history FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY g_activation_history_tenant ON public.g_activation_history FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.g_configurations ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.g_configurations FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY g_configurations_tenant ON public.g_configurations FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.g_module_states ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.g_module_states FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY g_module_states_tenant ON public.g_module_states FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.g_requests ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.g_requests FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY g_requests_tenant ON public.g_requests FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
    "ALTER TABLE public.g_versions ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.g_versions FORCE ROW LEVEL SECURITY;",
    "CREATE POLICY g_versions_tenant ON public.g_versions FOR ALL TO ferx_business_runtime USING (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(pg_catalog.current_setting('ferx.tenant_id', true), '')::uuid);",
)
GRANTS_SQL = (
    "GRANT USAGE ON SCHEMA public TO ferx_business_runtime;",
    "REVOKE ALL ON public.d_audit_events FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT ON public.d_audit_events TO ferx_business_runtime;",
    "REVOKE ALL ON public.d_change_records FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT ON public.d_change_records TO ferx_business_runtime;",
    "REVOKE ALL ON public.d_grants FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON public.d_grants TO ferx_business_runtime;",
    "REVOKE ALL ON public.d_principal_roles FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON public.d_principal_roles TO ferx_business_runtime;",
    "REVOKE ALL ON public.d_principals FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT, UPDATE ON public.d_principals TO ferx_business_runtime;",
    "REVOKE ALL ON public.d_roles FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT, UPDATE ON public.d_roles TO ferx_business_runtime;",
    "REVOKE ALL ON public.d_security_requests FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT ON public.d_security_requests TO ferx_business_runtime;",
    "REVOKE ALL ON public.g_activation_history FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT ON public.g_activation_history TO ferx_business_runtime;",
    "REVOKE ALL ON public.g_configurations FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT, UPDATE ON public.g_configurations TO ferx_business_runtime;",
    "REVOKE ALL ON public.g_module_states FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT, UPDATE ON public.g_module_states TO ferx_business_runtime;",
    "REVOKE ALL ON public.g_requests FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT ON public.g_requests TO ferx_business_runtime;",
    "REVOKE ALL ON public.g_versions FROM PUBLIC, ferx_business_runtime;",
    "GRANT SELECT, INSERT ON public.g_versions TO ferx_business_runtime;",
)


def upgrade() -> None:
    op.execute(ROLE_GUARD)
    op.execute("SET LOCAL search_path TO pg_catalog, public, pg_temp")
    for statement in SCHEMA_SQL + RLS_SQL + GRANTS_SQL:
        op.execute(statement)


def downgrade() -> None:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("downgrade configuration is missing")
    permit = config.attributes.get("execution_permit")
    if (
        not isinstance(permit, ExecutionPermit)
        or permit.purpose != "MIGRATION"
        or not permit.allow_downgrade
    ):
        raise RuntimeError(
            "destructive downgrade requires an approved disposable DEV action"
        )
    op.execute(ROLE_GUARD)
    op.execute(
        "ALTER TABLE public.g_configurations DROP CONSTRAINT g_effective_same_config"
    )
    for table in (
        "g_activation_history",
        "g_requests",
        "g_versions",
        "g_module_states",
        "g_configurations",
        "d_change_records",
        "d_security_requests",
        "d_grants",
        "d_principal_roles",
        "d_audit_events",
        "d_roles",
        "d_principals",
    ):
        op.execute("DROP TABLE public." + table)
