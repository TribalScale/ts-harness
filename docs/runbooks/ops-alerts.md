# Production alerts (ops Slack channel)

The harness checks itself every five minutes and posts to the ops Slack channel
when something needs a person. Before this, problems were only found when someone
noticed them.

The check is the `check-alerts` system cron job (handler `check_alerts`, every 300 s,
defined in `scripts/phases/15-automation-cron.sh` and `config/runtime-cron-jobs.json`).
It runs in agent-runtime, on the replica that holds the scheduler lease. Deploy results
come from `scripts/ops/redeploy.sh` instead (see [Deploy results](#deploy-results)).

## What it checks

| Alert | Fires when | Key | Default |
| --- | --- | --- | --- |
| Waiting for a decision | A step has waited for a person (revise, accept, retry or stop) longer than the threshold. Time counts from when the step was parked for a decision, or from its last update. Steps of a paused ticket, queue or program are left out while it is paused. Example: "PROJ-7 has waited 5 h for a decision at `finalize_code_review` (the automatic revisions ran out)." | `stuck:<task id>` | 4 h |
| Lost coding jobs | At least this many coding jobs were marked lost in the last hour (the worker stopped heartbeating or overran). | `lost_jobs:last_hour` | 2 |
| Not converging | A running work order's coding step (`deliver_work_order` or `implement`) has run at least this many times, the first run included. Each revision re-runs the step. | `revisions:<workflow id>` | 5 runs |
| Hourly spend | LLM spend recorded in `llm_usage` over the last 60 minutes is above the threshold. | `spend:hour` | $20 |
| Daily spend | LLM spend since 00:00 UTC is above the threshold. | `spend:day` | $150 |
| Disk | The filesystem at `TS_HARNESS_ALERT_DISK_PATH` is fuller than the threshold. In the container `/` is Docker's overlay root, so this is the host disk that holds Docker images and build cache. | `disk:<path>` | 85% |
| Memory API down | The memory API does not answer `GET /health`. | `health:memory_api` | on |
| LLM proxy down | `LLM_PROXY_URL` is set and the proxy does not answer `GET /health` within 5 s. | `health:llm_proxy` | on |

All alerts from one run go in a single Slack message.

## Repeats and resolved lines

- A new alert is posted once.
- While it keeps firing it is not posted again until `TS_HARNESS_ALERT_REPEAT_HOURS`
  (default 6) have passed. Then it is posted again, prefixed "Still firing:".
- When the condition clears, one "Resolved: ..." line is posted. Set
  `TS_HARNESS_ALERT_RESOLVED=false` to turn these off.
- If a check itself fails (for example the memory API is down, so the stuck-step and
  spend checks cannot run), its earlier alerts are kept as they were. They are not
  reported as resolved.
- If the Slack post fails, the alerts are not marked as posted, so the next run tries again.

What was posted when is stored in `runtime_kv`, namespace `ops-alerts`, key `state`, so a
restart or a new leader replica does not post everything again. While the memory API is
unreachable the job keeps the state in memory instead, so a memory API outage is posted
once, not every five minutes.

To see the current state:

```bash
curl -s -H "Authorization: Bearer $MEMORY_API_TOKEN" http://127.0.0.1:18792/runtime-kv/ops-alerts/state | jq .
```

## Where it posts

1. The ops channel through the Slack bot, when `SLACK_BOT_TOKEN` is set and a channel is
   configured: `budgets.notify_channel` in `ts-harness-runtime.yaml`, else `SLACK_OPS_CHANNEL`
   (the `slack_ops_channel` install setting). This is the same channel the
   [team budget](team-budgets.md) alerts use.
2. Otherwise the Slack incoming webhook in `SLACK_OPS_WEBHOOK_URL`.
3. With neither, the job does nothing and returns `{"status": "skipped"}`.

Make sure the Slack app is a member of the ops channel; otherwise Slack answers
`not_in_channel` and the job logs `ops alert post failed`.

## Thresholds

Every setting has a default. Set a threshold to `0` to turn that check off.

| Variable | Default | Meaning |
| --- | --- | --- |
| `TS_HARNESS_ALERT_REPEAT_HOURS` | `6` | Hours before a still-firing alert is posted again |
| `TS_HARNESS_ALERT_RESOLVED` | `true` | Post a line when an alert clears |
| `TS_HARNESS_ALERT_STUCK_HOURS` | `4` | Hours a step may wait for a decision |
| `TS_HARNESS_ALERT_LOST_JOBS` | `2` | Lost coding jobs in one hour |
| `TS_HARNESS_ALERT_REVISION_RUNS` | `5` | Coding step runs on one running work order |
| `TS_HARNESS_ALERT_HOURLY_USD` | `20` | LLM spend in the last hour, USD |
| `TS_HARNESS_ALERT_DAILY_USD` | `150` | LLM spend since 00:00 UTC, USD |
| `TS_HARNESS_ALERT_DISK_PERCENT` | `85` | Disk use, percent |
| `TS_HARNESS_ALERT_DISK_PATH` | `/` | Filesystem to measure |

These reach agent-runtime through its `.env` file (written by phases 12 and 14), from the
host's `instance-env.sh`. To change one on a host:

```bash
echo "export TS_HARNESS_ALERT_DAILY_USD=300" | sudo tee -a /vol/ts-harness-data/.setup/instance-env.sh
sudo ADMIN_USER=<admin-user> bash scripts/ops/redeploy.sh
```

Phase 10a keeps values added to `instance-env.sh` by hand when the runtime-config store
does not set them. You can also add the same keys to the runtime-config store payload
(see [runtime config](runtime-config.md)). There is no Terraform variable for them yet.

## The ops webhook

`SLACK_OPS_WEBHOOK_URL` is optional. It is read from the secret `<prefix>/slack-ops-webhook-url`
by phase 10 and written to `secrets.env` and the runtime `.env`. A missing secret is
treated as unset.

1. In Slack, create an incoming webhook for the ops channel (Slack app settings,
   Incoming Webhooks).
2. Store it:

   ```bash
   aws secretsmanager create-secret --name "$PREFIX/slack-ops-webhook-url" --secret-string 'https://hooks.slack.com/services/…'
   # or, if it exists:
   aws secretsmanager put-secret-value --secret-id "$PREFIX/slack-ops-webhook-url" --secret-string 'https://hooks.slack.com/services/…'
   ```

3. Redeploy (phase 10 picks it up). Treat the URL as a secret: anyone with it can post to the channel.

## Deploy results

`scripts/ops/redeploy.sh` calls `scripts/ops/notify-ops.sh`, which posts through the webhook:

- On failure: `[host] redeploy FAILED (exit 1) at phase 12-compose-up on dev 1a2b3c4; see the redeploy log on the host`.
  The step is the one that was running (drain, a phase, migrations, image build, container
  start, phase 15, coding launcher start, prune).
- On success, as the last line: `[host] redeploy done 1a2b3c4 (dev)`.

`notify-ops.sh` reads `SLACK_OPS_WEBHOOK_URL` from the environment or from `secrets.env`,
does nothing without it, never fails the deploy and never prints the URL. Deploy results
use only the webhook, not the Slack bot, so they still arrive when agent-runtime is down.

To test it on a host:

```bash
sudo bash scripts/ops/notify-ops.sh "test message from $(hostname -s)"
```

## Self-checks

Some problems are not "something is slow or failing" but "something the harness assumes is
no longer true": every system cron job ran twice in a third of all minutes because two
schedulers both held the lease, running steps kept a stale "waiting for a person" flag and
showed in the Inbox, and nothing confirmed that coding workers matched running jobs. The
`harness-self-checks` system job (handler `harness_self_checks`, every 600 s, in
`scripts/phases/15-automation-cron.sh` and `config/runtime-cron-jobs.json`) checks these
invariants on the replica that holds the scheduler lease.

Every check only reads. The job writes nothing but its results and its alert state. A check
that raises is reported as `error` and the others still run; the scheduler never sees an
exception.

| Check id | Holds when | Alert key | Threshold (env) |
| --- | --- | --- | --- |
| `cron_once` | No system job ran more often than its schedule allows in the window (from `runtime_audit_events`, `action_type = 'system_cron_job'`, schedules from the scheduler's own job list). Flagged when a job ran more than `window / interval + 1 + extra` times, or, for a job with its own handler, when 2 or more runs came less than half an interval after the previous one. "Run now" from the console is marked `forced` and not counted. | `cron_once:<handler>` | `TS_HARNESS_SELF_CHECK_WINDOW_MINUTES` (30), `_CRON_GAP_FRACTION` (0.5), `_CRON_CLOSE_PAIRS` (2), `_CRON_EXTRA_RUNS` (1) |
| `scheduler_lease` | `service_leases` has a live holder for `runtime-scheduler` that renews, and no two processes ran system jobs at the same time. Each system run records the process that dispatched it (`payload.process`, the lease holder id `host:pid:token`); two processes whose first-to-last runs overlap in the window both ran the scheduler. A clean handover (restart, new leader) does not overlap. Without a session database there is one process and no lease (`skipped`). | `scheduler_lease:lease`, `scheduler_lease:processes` | `_LEASE_STALE_SECONDS` (60): how long past expiry counts as not renewed |
| `waiting_flag` | No step that is running, or blocked on `awaiting_external:*` (its coding job, CI), still has `_awaiting_human_decision` in its input. | `waiting_flag:<task id>` | none |
| `workers_match` | Every starting or running coding job with a worker reference has a live worker (`describe` through the launcher: ECS `DescribeTasks`, local `docker inspect`), and no worker is still running for a job that was cancelled or lost (after the grace) or succeeded or failed (after the 10-minute exit grace plus the grace), so the leftover-worker sweep had its chance. A running job with no worker reference is flagged too. A dead worker counts once the job has been silent for the grace. | `workers_match:<job id>` | `_WORKER_GRACE_SECONDS` (180), `_MAX_DESCRIBES` (40 lookups per run) |
| `stuck_heartbeats` | No running coding job's last heartbeat is older than the lost threshold plus a grace, i.e. the `sweep-coding-jobs` job is marking silent jobs lost. | `stuck_heartbeats:<job id>` | `CODING_JOB_HEARTBEAT_TIMEOUT_SECONDS` (300, the sweep's own) + `_HEARTBEAT_GRACE_SECONDS` (180) |
| `no_way_forward` | No step in a running workflow has been blocked longer than the threshold with nothing to move it and no Inbox item: no decision flag, no wait token, no merge or pause marker, and either no reason at all, a coding wait with no coding job left to run or be picked up, or a wait for child workflows none of which is running. Waits on outside events (GitHub, channels) are left to the wait-deadline escalation. | `no_way_forward:<task id>` | `_STRANDED_HOURS` (2) |

(`_X` means `TS_HARNESS_SELF_CHECK_X`.) At most 10 alerts per check per run; the stored
results keep up to 20 evidence rows per check. These variables reach agent-runtime the same
way as the alert thresholds (add them to `instance-env.sh` and redeploy; see
[Thresholds](#thresholds)).

Statuses: `ok`, `violation`, `skipped` (the check cannot tell from here, for example no
system cron runs recorded because audit events are kept in local files, or workers cannot be
looked up), `error` (the check failed, usually the memory API), `disabled`.

**Turning checks off.** `TS_HARNESS_SELF_CHECKS_DISABLE=workers_match,cron_once` skips those
checks (unknown ids are logged and ignored). A disabled check's open alerts resolve.

**Alerts** go through the same mechanism as the alerts above: the same ops channel or
webhook, one message per run titled "TS Harness self-checks", posted once, repeated after
`TS_HARNESS_ALERT_REPEAT_HOURS`, one "Resolved:" line when the condition clears
(`TS_HARNESS_ALERT_RESOLVED`), and retried after a failed post. Their state is kept apart
from the other alerts, in `runtime_kv` `ops-alerts/self-checks`. A check that is `error` or
`skipped` keeps its earlier alerts rather than reporting them resolved. Without Slack the
checks still run and their results are still recorded; only nothing is posted.

**Results** are stored in `runtime_kv` namespace `self-checks`, key `latest` (each check's
status, summary, evidence and last violation), and shown on **System → Health** in the
console under **Self-checks**, from `GET /admin/self-checks` (needs `view`). The console
shows status, summary and the last violation only; evidence (ticket keys, workflow and job
ids) stays in the stored results:

```bash
curl -s -H "Authorization: Bearer $MEMORY_API_TOKEN" http://127.0.0.1:18792/runtime-kv/self-checks/latest | jq .
```

**Worker lookups from agent-runtime.** The checks run in agent-runtime, not in the coding
launcher. On ECS they need `CODING_ECS_CLUSTER` (and `CLOUD_REGION`) in agent-runtime's
`.env`, which phases 12 and 14 write, and the instance role's `ecs:DescribeTasks`, which the
coding launcher's policy already grants. With the local Docker launcher they need a `docker`
CLI and socket in agent-runtime; the standard compose file gives the socket only to the
coding launcher, so there `workers_match` reports `skipped` and the other checks still run.

**What to do when one fires.**

- `cron_once` / `scheduler_lease:processes`: two processes are running the scheduler. Find
  them from the process ids in the stored evidence (`docker ps`, one per replica) and check
  that each runtime process gets its own holder id (`ts_harness/gateway/service_lease.py`).
  Stop the extra one or set `TS_HARNESS_SCHEDULER_DISABLED=1` on processes that must not
  schedule.
- `scheduler_lease:lease`: nobody renews the lease; check agent-runtime is up and can reach
  the session database.
- `waiting_flag`: the step's flag was not cleared when it moved on. Remove
  `_awaiting_human_decision` from the task input (memory API `PATCH`) and file a bug with
  the step name.
- `workers_match`: a dead worker for a running job ends when the sweep marks it lost; a
  leftover worker means the coding launcher is not running its sweep (is it up and holding
  the `coding-launcher` lease?). Stop the worker by hand (`aws ecs stop-task`, `docker stop`)
  if it persists.
- `stuck_heartbeats`: the `sweep-coding-jobs` system job is not running or failing; see its
  runs on System → Cron and agent-runtime's logs (`coding job sweep failed`).
- `no_way_forward`: open the ticket; retry or cancel the step from the console, then find why
  it was left without a reason or a wait.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No alerts at all | `docker logs <agent-runtime> 2>&1 \| grep -i "ops alert"`. A result of `skipped` means no channel and bot token and no webhook. Check `SLACK_OPS_CHANNEL` and `SLACK_BOT_TOKEN` in agent-runtime's environment. |
| `ops alert post failed: not_in_channel` | Invite the Slack app to the ops channel. |
| `ops alert check <name> failed` | That check could not run (usually the memory API). Its alerts stay as they were until it runs again. |
| An alert never repeats | It repeats only after `TS_HARNESS_ALERT_REPEAT_HOURS`. Clear its entry by writing `{"active": {}}` to the state key to post everything that is firing again. |
| `self-check <id> failed` | That self-check could not run; it shows as **Check failed** on System → Health and its alerts stay as they were. |
| No deploy messages | `SLACK_OPS_WEBHOOK_URL` is missing from `secrets.env`; store the secret and re-run phase 10. |

## Related

- [Team LLM budgets](team-budgets.md): monthly budget warnings to the same channel
- [Scale-out monitoring](scale-out-monitoring.md): the CloudWatch metrics and alarms
- [Redeploy](redeploy.md)
