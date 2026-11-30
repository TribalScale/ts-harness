# Program LLM budgets

Each delivery program can have an LLM budget for its whole life. It is not
monthly. A program's spend is the sum of `llm_usage.cost_usd` for that program:
proxy calls, agent calls made directly, and the token usage coding jobs report
(`result.usage[].cost_usd`), plus the coding workers' estimated compute cost
unless it is excluded (see [Compute cost](#compute-cost)). Team budgets ([team-budgets.md](team-budgets.md))
still apply on top: the team's monthly limit holds all of the team's work, and
the program budget controls one program.

A delivery run now costs about 5-15 USD per ticket, because revisions,
complex first runs and the pre-push review use the stronger model. A program
with 20 tickets can use a few hundred dollars.

| Program spend | What happens |
| --- | --- |
| No budget (the default) | Nothing. Spend still shows on the program page. |
| Below `warn_at_percent` (80% by default) | Nothing. |
| At `warn_at_percent` | One message in the program's Slack thread and one in the ops channel. Work goes on. |
| At 100%, `program_action: downgrade` (the default) | One message in the thread and the ops channel saying the action taken. Every new coding run of the program uses the default coding model: revisions and work orders marked `Complexity: High` do not switch to the stronger model, and the pre-push review runs on the default model. When a run was downgraded, its ticket's thread is told once. |
| At 100%, `program_action: stop` | One message in the thread and the ops channel saying the action taken. New coding jobs of the program stay queued with `held_reason = 'program budget reached'`, and each held ticket's thread gets one message saying it is on hold and how to release it. Jobs already running finish. |
| After a raise | Held jobs start on the next claim (within seconds), downgraded runs go back to the stronger model on their next run, and the warning is sent again if spend climbs back past it. |

Only programs that are `running` or `blocked` get messages. Agent steps that
are not coding jobs (planning, review gates, chat) are never held or
downgraded by a program budget; the team budget covers them.

## Configure

In `ts-harness-runtime.yaml`:

```yaml
budgets:
  warn_at_percent: 80          # shared with team budgets
  program_default_usd: 300     # every program without its own amount; 0 = no budget
  program_action: downgrade    # or stop
  notify_channel: C0123OPS     # defaults to SLACK_OPS_CHANNEL
```

The `budget_alerts` system job (every 5 minutes, see
`config/runtime-cron-jobs.json`) copies these values into `budget_settings`
(migration 051) and then sends team alerts, program alerts and ticket notes.
After a config change, restart the runtime; the job applies it within
5 minutes.

## Set a program's budget

Open the program in the admin UI. The **LLM budget** box shows the spend so
far, this month's spend, the budget and where it comes from (this program or
the default), and what happens at 100%. **Set budget** (or **Change budget**)
asks for:

- an amount for the whole program; leave it empty to go back to
  `program_default_usd`,
- a reason.

Admins can set any amount. Managers of the team that owns the program's
project can set up to `budgets.manager_max_monthly`. Everyone else sees the
box read-only. Every change writes a `program_budget_set` row to
`session_audit_log`.

The same works over the API:

```
GET /admin/budgets/programs/{program_id}   -> {"team": {...}, "program": {...}}
PUT /admin/budgets/programs/{program_id}   {"amount_usd": 500, "reason": "two more epics"}
PUT /admin/budgets/programs/{program_id}   {"amount_usd": null, "reason": "back to default"}
```

`program` has `budget_usd` (0 means none), `source` (`program`, `default` or
`none`), `spent_usd`, `spent_month_usd`, `percent`, `status` (`none`, `ok`,
`warning`, `reached`), `action`, `held_jobs`, `set_by`, `can_set` and
`set_limit`.

## Check it

```sql
SELECT p.id, COALESCE(p.display_name, p.summary) AS name,
       program_budget(p.id) AS budget, program_spend(p.id) AS spent
  FROM delivery_programs p
 WHERE p.status IN ('running', 'blocked')
 ORDER BY spent DESC;

SELECT id, work_order_id, held_reason, budget_note, budget_noted_at
  FROM coding_jobs WHERE held_reason IS NOT NULL OR budget_note IS NOT NULL
 ORDER BY created_at DESC LIMIT 20;

SELECT * FROM program_budget_alerts ORDER BY sent_at DESC LIMIT 20;
```

The coding launcher's claim response has `held_by_program_budget`, the number
of queued jobs it skipped for a program budget.

## Compute cost

Spend also counts what the coding workers cost to run (migration 060), next to
the model cost. When a coding job ends (finished, failed, lost or cancelled)
the memory API records on the job:

```
compute_cost_usd = billed seconds / 3600 x (vCPUs x vcpu_hour + memory GB x gb_hour)
```

- **Size**: what the worker reported (`result.worker`: CPUs and memory from
  its cgroup), else the job's own size (the project's worker size, or an
  out-of-memory retry's memory), else the install default
  (`CODING_WORKER_CPUS` / `CODING_WORKER_MEMORY` / `CODING_WORKER_SIZE` if set
  for the memory API, else the launcher's default: 2 vCPU / 4 GB on ECS, the
  Terraform task default; 2 CPUs / 2 GB locally).
- **Time**: `started_at` to `finished_at`. Queued time costs nothing. Cloud
  workers are billed at least 60 seconds (Fargate's minimum). Image pull and
  task start-up are not counted, so the figure is slightly low.
- **Price**: ECS (any launcher other than `local`) uses `vcpu_hour` and
  `gb_hour`; a local Docker worker uses `local_vcpu_hour` and
  `local_gb_hour`, 0 by default because the host is a fixed cost.

The defaults are AWS Fargate Linux/x86 on-demand us-east-1 **list prices**:
0.04048 USD per vCPU-hour and 0.004445 USD per GB-hour. They are estimates,
not your bill; set your region's or discounted prices. The numbers behind each
job are stored in `coding_jobs.compute` (size, where it came from, seconds,
billed seconds, launcher, prices), with the team and program it counts toward
(`compute_team_id`, `compute_program_id`, resolved like its usage rows).

Configure in `ts-harness-runtime.yaml` (or with the environment variables in
the comments, which win):

```yaml
compute_pricing:
  vcpu_hour: 0.04048        # TS_HARNESS_PRICE_VCPU_HOUR
  gb_hour: 0.004445         # TS_HARNESS_PRICE_GB_HOUR
  local_vcpu_hour: 0        # TS_HARNESS_LOCAL_PRICE_VCPU_HOUR
  local_gb_hour: 0          # TS_HARNESS_LOCAL_PRICE_GB_HOUR
  include_in_budgets: true  # TS_HARNESS_COMPUTE_IN_BUDGETS
```

The `budget_alerts` job copies these into `budget_settings` with the other
budget settings; jobs that end afterwards use the new prices. Earlier jobs
keep the cost they were recorded with.

**Budgets include compute by default.** `program_spend` and
`team_month_spend` add the compute cost, so program and team budgets, their
warnings and the `stop` / `downgrade` actions see model plus compute. Set
`include_in_budgets: false` to go back to model cost only; compute is still
recorded and shown. With local workers and the default local price of 0,
nothing changes.

Where it shows:

- **Run card** (ticket story on Live and the program board): each coding run
  shows `model $x · compute $y · total $z`; hovering shows the size, the
  worker time, the prices and where the size came from. The ticket's totals
  line shows model, compute and total for the ticket and the worker minutes
  behind the compute. Runs from before this release show the model cost only.
- **Program page**: the budget box adds `Model $x · compute $y` and whether
  compute counts toward the budget.
- **Budgets page**: each team's spend shows its compute part.
- **API**: `program` in `GET /admin/budgets/programs/{id}` adds
  `model_spent_usd`, `compute_spent_usd` and `compute_in_budgets`; team rows
  add `model_spent_usd` and `compute_spent_usd`; the ticket story adds
  `model_cost_usd`, `compute_cost_usd`, `total_cost_usd`, `compute_minutes`
  per ticket and the same three costs plus `compute` per run (`cost_usd`
  stays the model cost); coding jobs carry `compute_cost_usd` and `compute`.

CI minutes are not included: the harness learns CI results from webhook
events and check summaries that do not keep run durations, so an estimate
would need extra GitHub API calls per run.

```sql
SELECT id, launcher, compute_cost_usd, compute->>'cpus' AS cpus,
       compute->>'memory_mb' AS memory_mb, compute->>'seconds' AS seconds
  FROM coding_jobs WHERE compute_cost_usd IS NOT NULL
 ORDER BY finished_at DESC LIMIT 20;
```

## Spend attribution

Coding usage is recorded against the job's program; when the job has none (the
runner could not look the program up), it is recorded against the program of
the job's workflow or its parent workflow (`workflow_program_id`). Migration
051 fills in the program on older usage rows that have a workflow but no
program.

## Failure behaviour

- Memory API down when a coding job is built: the run keeps its normal models
  (no downgrade).
- Slack down: alerts and ticket notes are marked as sent before posting, so a
  failed post is not retried. The program page still shows the status.
- Proxy on: the worker reports no usage itself and the proxy records it with
  the program from the job token or the workflow, so it is counted once.

## Not the same as `policy.budget_warn_usd`

`policy.budget_warn_usd` and `policy.budget_hard_stop_usd` (System Settings →
Controls) do not limit spend. `PolicyEngine.evaluate_budget` adds the cost it
is given to a per-tenant counter, and every caller passes `cost_usd=0.0`, so
the counter never grows and neither threshold is reached. Only the release
gate test exercises them. Use team and program budgets to limit spend.
