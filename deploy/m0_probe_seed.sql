-- Public M0 disposable environment probe, not FERX business data or a product migration.
DO $$ BEGIN
  IF current_database() <> 'ferx_m0_probe' THEN
    RAISE EXCEPTION 'Refuse seed outside the explicitly named M0 probe database';
  END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS ferx_m0_probe;
CREATE TABLE IF NOT EXISTS ferx_m0_probe.synthetic_fixtures (
  tenant_id uuid PRIMARY KEY,
  label text NOT NULL,
  synthetic boolean NOT NULL CHECK (synthetic = TRUE)
);
INSERT INTO ferx_m0_probe.synthetic_fixtures (tenant_id, label, synthetic) VALUES
('00000000-0000-0000-0000-000000000001', 'SYNTHETIC-DEMO-A', TRUE),
('00000000-0000-0000-0000-000000000002', 'SYNTHETIC-DEMO-B', TRUE)
ON CONFLICT (tenant_id) DO NOTHING;
SELECT current_database(), count(*) AS synthetic_fixture_count FROM ferx_m0_probe.synthetic_fixtures;
