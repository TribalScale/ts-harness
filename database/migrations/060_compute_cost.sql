-- 060_compute_cost.sql
-- Compute cost of coding workers next to model cost. When a coding job ends the memory
-- API records its estimated worker cost (run time x size x price) on the job:
-- compute_cost_usd, the numbers behind it in compute, and the team and program it
-- counts toward (resolved the same way as its llm_usage rows). Prices live in
-- budget_settings (copied from the runtime's compute_pricing block); the defaults are
-- AWS Fargate Linux/x86 on-demand us-east-1 list prices, and 0 for local Docker workers.
-- compute_in_budgets (default true) adds compute to team and program spend, so budgets,
-- alerts and the stop/downgrade actions see it.

BEGIN;

ALTER TABLE coding_jobs
    ADD COLUMN IF NOT EXISTS compute_cost_usd   NUMERIC(12,4),
    ADD COLUMN IF NOT EXISTS compute            JSONB,
    ADD COLUMN IF NOT EXISTS compute_team_id    TEXT,
    ADD COLUMN IF NOT EXISTS compute_program_id TEXT;

CREATE INDEX IF NOT EXISTS idx_coding_jobs_compute_program
    ON coding_jobs (compute_program_id) WHERE compute_cost_usd IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_coding_jobs_compute_team
    ON coding_jobs (tenant_id, compute_team_id, finished_at) WHERE compute_cost_usd IS NOT NULL;

ALTER TABLE budget_settings
    ADD COLUMN IF NOT EXISTS compute_price_vcpu_hour       NUMERIC(12,6) NOT NULL DEFAULT 0.04048
        CHECK (compute_price_vcpu_hour >= 0),
    ADD COLUMN IF NOT EXISTS compute_price_gb_hour         NUMERIC(12,6) NOT NULL DEFAULT 0.004445
        CHECK (compute_price_gb_hour >= 0),
    ADD COLUMN IF NOT EXISTS compute_local_price_vcpu_hour NUMERIC(12,6) NOT NULL DEFAULT 0
        CHECK (compute_local_price_vcpu_hour >= 0),
    ADD COLUMN IF NOT EXISTS compute_local_price_gb_hour   NUMERIC(12,6) NOT NULL DEFAULT 0
        CHECK (compute_local_price_gb_hour >= 0),
    ADD COLUMN IF NOT EXISTS compute_in_budgets            BOOLEAN       NOT NULL DEFAULT true;

CREATE OR REPLACE FUNCTION compute_in_budgets(p_tenant TEXT)
RETURNS BOOLEAN AS $$
    SELECT COALESCE((SELECT s.compute_in_budgets FROM budget_settings s WHERE s.tenant_id = p_tenant), true);
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION program_compute_spend(p_program UUID)
RETURNS NUMERIC AS $$
    SELECT COALESCE(sum(j.compute_cost_usd), 0) FROM coding_jobs j WHERE j.compute_program_id = p_program::text;
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION team_month_compute_spend(p_tenant TEXT, p_team TEXT, p_month DATE)
RETURNS NUMERIC AS $$
    SELECT COALESCE(sum(j.compute_cost_usd), 0)
      FROM coding_jobs j
     WHERE j.tenant_id = p_tenant
       AND j.compute_team_id = p_team
       AND j.finished_at >= p_month
       AND j.finished_at < (p_month + interval '1 month');
$$ LANGUAGE sql STABLE;

-- Spend that budgets compare against: model usage, plus compute unless the tenant excludes it.
CREATE OR REPLACE FUNCTION program_spend(p_program UUID)
RETURNS NUMERIC AS $$
    SELECT COALESCE((SELECT sum(u.cost_usd) FROM llm_usage u WHERE u.program_id = p_program::text), 0)
         + CASE WHEN compute_in_budgets((SELECT p.tenant_id FROM delivery_programs p WHERE p.id = p_program))
                THEN program_compute_spend(p_program) ELSE 0 END;
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION team_month_spend(p_tenant TEXT, p_team TEXT, p_month DATE)
RETURNS NUMERIC AS $$
    SELECT COALESCE((SELECT sum(u.cost_usd)
                       FROM llm_usage u
                      WHERE u.tenant_id = p_tenant
                        AND u.team_id = p_team
                        AND u.ts >= p_month
                        AND u.ts < (p_month + interval '1 month')), 0)
         + CASE WHEN compute_in_budgets(p_tenant)
                THEN team_month_compute_spend(p_tenant, p_team, p_month) ELSE 0 END;
$$ LANGUAGE sql STABLE;

COMMIT;
