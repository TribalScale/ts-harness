# Implement work orders with OpenCode

End-to-end smoke for the governed path: prepare → implement WO → PR → merge resume → next WO. Deploy is out of scope.

## Prerequisites

1. Terraform applied so Secrets Manager has:
   - `ts-harness/coding-backend-api-key`
   - `ts-harness/coding-backend-provider` (e.g. `anthropic`, `openai`)
   - `ts-harness/coding-backend-model` (optional; e.g. `claude-sonnet-4` — empty uses OpenCode provider default)
   - `ts-harness/github-token` (clone / push / `gh pr create`)
2. Populate those secrets (non-placeholder values). Terraform seeds them as `" "` and **ignores later `secret_string` changes**, so `terraform apply` will not wipe values you set in Secrets Manager.
3. Set the target repo and OpenCode pin in `infra/aws/terraform.tfvars` (baked into user-data / `instance-env` on apply):
   - `implement_work_orders_repo_url` → `IMPLEMENT_WORK_ORDERS_REPO_URL`
   - `implement_work_orders_base_branch` → `IMPLEMENT_WORK_ORDERS_BASE_BRANCH` (default `main`)
   - `implement_work_orders_opencode_version` → `OPENCODE_VERSION` (phase `11h` install pin; prefer semver over `latest`)
4. `terraform apply`, then re-run bootstrap (or replace the instance) so compose rebuilds agent-runtime:
   - `10-fetch-secrets.sh` (writes `CODING_BACKEND_*` + `GITHUB_TOKEN` into `secrets.env`; **fails closed** if `coding-backend-api-key` / `coding-backend-provider` are empty or Terraform placeholders)
   - `11-agent-runtime-setup.sh` (renders `implementation.*` with `tools_root: /tools`)
   - `11b-agent-auth-init.sh`
   - `11h-coding-tools-install.sh` (installs OpenCode under host `$DATA_DIR/.ts-harness/tools` using `OPENCODE_VERSION`)
   - `12-compose-up.sh` / `14-channels-init.sh` (write runtime `.env` via `write_runtime_env_file`; bind-mounts host tools → container `/tools`; image includes `git` + `gh`)
   - After secret updates, use `scripts/ops/rotate-secrets.sh` (uses the same `.env` writer — do not hand-edit `.env` only)
5. Confirm **inside agent-runtime** (not only on the host):

```bash
docker compose exec agent-runtime sh -c \
  'test -x /tools/opencode/current/bin/opencode && git --version && gh --version && \
   test -n "$CODING_BACKEND_PROVIDER" && test -n "$CODING_BACKEND_API_KEY" && test -n "$GITHUB_TOKEN" && \
   /tools/opencode/current/bin/opencode --version'
```

Optional release gate `coding_backend_readiness` covers the same checks when those env vars are present.

## Smoke checklist

1. Complete a delivery program through `work_orders_from_prd` prepare (handoff fields + `work_orders_markdown` on program artifacts).
2. Program **auto-advances** to `implement` after prepare (`work_orders_from_prd.program.auto_advance=true`). Manual `advance_program` is only needed if auto-advance was skipped.
3. `deliver_work_order` runs on `dev-agent` with `verified-merge-governed` + `run_coding_backend`.
4. Expect a PR URL in task output with `work_order_id` set (e.g. `WO-001`). The tool clones, runs OpenCode, commits, pushes, and opens the PR (no sandbox `exec`). Retries reuse an existing PR URL if one already exists for the branch.
5. Merge the PR on GitHub.
6. Resume wait via outbound merge poller (default on Tailscale hosts), GitHub webhook, or manual tool:

- Default (no public ingress): system cron job `poll-github-merges` (written by phase 15 into `config/runtime-cron-jobs.json`) polls GitHub every 60s for blocked `github.merge` waits and calls `resume_external` when the PR is merged (`GITHUB_TOKEN` required).
- Optional public ingress: `POST /webhooks/github` with a `pull_request` `closed` + `merged=true` payload (set `GITHUB_WEBHOOK_SECRET` and configure the GitHub webhook).
- Fallback / smoke:

```text
resume_external_event(
  event_type="github.merge",
  payload={"pr_url": "<exact pr_url from deliver_work_order output>", "merge_sha": "<optional>"}
)
```

Or via memory API `POST /workflow/resume-external` with the same shape.

7. Confirm program artifacts: `completed_work_order_ids` includes `WO-001` and `merge_sha` when provided.
8. Confirm a new `implement_work_orders` workflow starts for the next dependency-ready WO (automatic re-entry).
9. When all WOs complete, program artifacts include `work_orders_delivery_complete=true` / `program_status=succeeded`. Deploy remains a **manual** advance.

## Watching OpenCode mid-run

While `deliver_work_order` is running, OpenCode streams to a workspace log and emits `opencode_progress` events on agent-runtime stdout:

```bash
# Live OpenCode stream (workspace is <WO>-<first 8 chars of the delivery workflow id>)
docker exec docker-agent-runtime-1 sh -c \
  'tail -f /workspace/dev-agent/coding-backend/WO-001-*/.ts-harness/opencode-WO-001.log'

# Structured progress heartbeats (~every 30s)
docker logs -f docker-agent-runtime-1 2>&1 | grep opencode_progress
```

Tool results also include `log_path` and `log_tail` after the run finishes.

If OpenCode prints nothing for `CODING_BACKEND_STALL_SECONDS` (default 900; `0` disables) and nothing else shows it working (files changing in the checkout, or OpenCode's own session data, which its sub-agents write while the main session is silent; checked every minute), the runtime kills it and its child processes, writes `opencode stalled: no output for Ns` to the log, emits an `opencode_stalled` event, and fails the step with `opencode stalled: no output within the stall window`. The runner's retry policy then decides whether to try again.

Each delivery workflow gets its own workspace and branch: `coding-backend/<WO>-<suffix>/` and `wo/<wo>-<suffix>`, where the suffix is the first 8 characters of the `deliver_work_order` workflow id. Two deliveries of the same work order (a retry after cancel, or a second program) never share a clone or push to each other's branch. A `.ts-harness-owner` marker in the workspace records which delivery owns it; a clone owned by another delivery is discarded before cloning.

`POST /workflow/dispatch` uses `TS_HARNESS_DISPATCH_REQUEST_TIMEOUT` (default **7200s**) so long OpenCode runs are not cut by the general 300s API timeout.

## File scope

OpenCode may edit any file in the repository. A work order's `## Files` list is not an edit fence: a fence parsed from the work order's wording kept OpenCode out of files the work needed (tests, module glue, importers, and once almost every file of a type migration), and each fix only widened it for the case that had just broken. Instead:

- files the change touches beyond the list (when the list is all paths) stay in the change, are recorded as `out_of_scope_files` on the result and listed in the PR under "Beyond the work order's files";
- the code review gate's precheck passes them to the reviewer as `minor` scope information, and the reviewer decides: a file the work needs is fine, work the order does not ask for or puts Out of Scope is a `major` `scope` finding;
- verification fails when a file the list says to create, change or delete is untouched (`work_order_files_untouched`);
- protected files (CI workflows, code owners) are still reverted unless the work order is about them.

## Coding jobs (OpenCode outside agent-runtime)

With `coding_jobs_enabled: true` (env `CODING_JOBS_ENABLED=true`), the deliver step of `deliver_work_order` (1.5.0 and later) and `implement_jira_ticket` (1.7.0 and later) runs no agent turn at all: the stage has `"execution": "coding_job"`, and dev-agent is not called. A run that fails waits for a person (`/revise WO-n <guidance>` or `/stop WO-n`).

1. The runner builds the job spec from the task input (repo, branch, PR, feedback, refresh) and queues a coding job.
2. The task parks as `blocked` with `awaiting_external:coding.finished`, and the runner thread is free. The console shows "OpenCode queued" until a worker starts, then "OpenCode implementing" with run time and the latest log line.
3. `coding-launcher` claims queued jobs and starts one `ts-harness-coding-worker` container per job with `docker run --rm` and CPU, memory and pids limits. The local launcher runs as many jobs at once as the host's memory fits, never more than `coding_max_running` (default 3): (host memory − `CODING_HOST_RESERVED_MEMORY`, default 2.5 GB) ÷ `CODING_WORKER_MEMORY` (default 2 GB). A t3.medium (4 GB) runs one, a t3.large (8 GB) two, a t3.xlarge (16 GB) three. The launcher logs the result as `coding_launcher_capacity` when it starts.
4. The worker fetches its spec with a job token that only opens that job's spec, heartbeat and complete endpoints. It heartbeats every 30 seconds with the last line of the OpenCode log, then posts the result and exits.
5. The worker reports OpenCode's token usage with its result, and memory-api writes it to `llm_usage` and `agent_token_usage` as `coding-backend` (unless the LLM proxy already metered it). Completing the job puts the task back to pending. The runner checks the result against the stage contract exactly as it checks an agent's output; a failed run blocks with `deliver_work_order cannot succeed when run_coding_backend failed: ...` and revision and retry policy apply as before.

**Worker size.** Each project picks a size in Projects > Coding workers: **Standard** (2 vCPU, 4 GB), **Large** (4 vCPU, 8 GB), **X-Large** (8 vCPU, 16 GB), or **Custom** (any Fargate CPU and memory pair; the API validates it). It is stored as the project's `worker_cpu` / `worker_memory_mb`, copied onto each job. **Install default** (both empty) uses the instance's default: `CODING_WORKER_SIZE=standard|large|xlarge` in the instance env (`$DATA_DIR/.setup/instance-env.sh`, then re-run phase 12, after no coding job is queued, starting or running). Precedence, highest first: the job's own size (the project's, or an out-of-memory retry's memory), `CODING_WORKER_CPUS` / `CODING_WORKER_MEMORY` (local launcher), `CODING_WORKER_SIZE`, then the built-in default (local: 2 CPUs and 2 GB; ECS: the task definition's `coding_worker_cpu` / `coding_worker_memory`). On ECS the size goes in as task-level RunTask overrides; the task definition sets no container-level CPU or memory, so a larger size than the definition's works without Terraform (the Fargate vCPU quota still applies, see [coding-workers-ecs.md](coding-workers-ecs.md)). A memory-only override (an out-of-memory retry) keeps the preset's CPU when Fargate allows the pair. On the local launcher a bigger worker also means fewer jobs at once: capacity is host memory ÷ worker memory. Each result records what the worker had (`worker`: `cpus`, `memory_mb`, `test_workers`), and the ticket's run card shows it ("4 vCPU · 8 GB · 3 test workers").

Restarting `agent-runtime` or `workflow-runner` mid-run does not interrupt a job; the worker keeps running and its result is picked up when the task is next dispatched.

Turn it on:

1. Deploy with `coding_jobs_enabled: false` and confirm a normal delivery.
2. Set `coding_jobs_enabled: true` (install config, or `CODING_JOBS_ENABLED=true` in the instance env) and re-run phase 12. It builds the worker image from the agent-runtime image plus OpenCode (`OPENCODE_VERSION`) and starts `coding-launcher`.
3. Run one work order end to end and watch it:

```bash
docker logs -f docker-coding-launcher-1 2>&1 | grep coding_job
docker ps --filter label=ts-harness.coding-job
docker logs -f <worker container>
```

Worker secrets pass by name from the runtime `.env`: `GITHUB_TOKEN`, `GH_TOKEN`, provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, `MODEL_*`), and every `CODING_BACKEND_*` and `OPENCODE_*` variable. Add others with `CODING_WORKER_ENV=NAME1,NAME2` on the launcher. Job tokens are signed with `CODING_JOB_SECRET` on memory-api, or a key derived from `MEMORY_API_TOKEN` when it is unset.

**Egress allowlist (local workers).** By default a worker shares agent-runtime's network namespace and can reach any host. With `CODING_EGRESS_ALLOWLIST=on` a worker reaches only the hosts it needs. Off by default, and nothing changes while it is off. It applies to the local launcher; ECS workers already go through the Terraform egress proxy ([coding-workers-ecs.md](coding-workers-ecs.md)).

- Phase 12 adds `docker/docker-compose.coding-egress.yml`. It creates the internal docker network `ts-harness-coding-egress` (`internal: true`, no route out; rename with `CODING_EGRESS_NETWORK`). It adds the `egress-proxy` service, a squid forward proxy (`public.ecr.aws/ubuntu/squid:6.6-24.04_edge`, override with `CODING_EGRESS_PROXY_IMAGE`) on both the default network and the worker network. It attaches `agent-runtime` to the worker network and sets `MEMORY_API_BIND=0.0.0.0` on memory-api, which still needs a token for every request.
- The launcher starts each worker on that network, not in agent-runtime's namespace. Workers reach memory-api, the runtime and the LLM proxy at `http://agent-runtime:18792`, `:18789` and `:18795/llm`, and everything else only through the proxy. Workers get `HTTP_PROXY`, `HTTPS_PROXY`, `http_proxy`, `https_proxy`, `npm_config_proxy` and `npm_config_https_proxy` set to `http://egress-proxy:3128`, plus `NODE_USE_ENV_PROXY=1`. `NO_PROXY` covers `localhost`, `127.0.0.1`, `::1`, `0.0.0.0` and `agent-runtime` (add more with `CODING_EGRESS_NO_PROXY`). git, curl, pip, npm, yarn, go and Node honour these. Postgres, Redis, MariaDB, MongoDB and app servers a job starts on 127.0.0.1 inside the worker keep working.
- The proxy allows CONNECT (port 443) and plain HTTP (port 80) only to the allowlist, which coding-launcher writes to the `ts-harness-egress-allowlist` volume:
  - Defaults: GitHub (`github.com`, `api.github.com`, `codeload.github.com`, `*.githubusercontent.com`), npm and yarn (`registry.npmjs.org`, `registry.yarnpkg.com`), Node toolchains (`nodejs.org`), PyPI (`pypi.org`, `files.pythonhosted.org`), Go modules (`proxy.golang.org`, `sum.golang.org`), OpenCode (`models.dev`, `*.opencode.ai`) and Playwright browser builds.
  - `CODING_EGRESS_ALLOW`: extra domains, comma separated. `*.example.com` or `.example.com` allows the domain and every subdomain.
  - The host of every project package registry (Projects > Registries).
  - Model providers (`api.openai.com`, `api.anthropic.com`, `openrouter.ai` and the `MODEL_BASE_URL`, `OPENAI_BASE_URL` and `ANTHROPIC_BASE_URL` hosts), but only when the LLM proxy is off. With the LLM proxy on, model calls stay on the internal network.

  The launcher rewrites the allowlist every 60 seconds (`CODING_EGRESS_SYNC_SECONDS`) when it changes, so a new registry is allowed within a minute. It then sends squid a SIGHUP, and squid reloads the list without dropping running workers. `python3 -m ts_harness.coding.egress render` prints the list for the current environment. While no proxy container is running, jobs wait (`waiting for the egress proxy`) instead of failing.

Turn it on (one setting):

1. Add `export CODING_EGRESS_ALLOWLIST=on` to the instance env (`$DATA_DIR/.setup/instance-env.sh`). Optionally add `export CODING_EGRESS_ALLOW=dl.example.com,*.example.org`.
2. Wait until no coding job is queued, starting or running, then re-run phase 12. It recreates agent-runtime, memory-api and coding-launcher and starts `egress-proxy`.
3. Verify from a throwaway worker on the egress network:

```bash
sudo -u "$ADMIN_USER" scripts/ops/coding-egress.sh check      # every line "ok": true; exits 1 otherwise
sudo -u "$ADMIN_USER" scripts/ops/coding-egress.sh allowlist  # domains the proxy allows now
```

`check` passes when `https://api.github.com/` and `https://registry.npmjs.org/` answer through the proxy, memory-api (`/health`) and the runtime (`/healthz`) answer directly, `https://example.com/` is refused, and a direct connection to `1.1.1.1:443` fails.

**When a job needs a host that is not allowed**, its install or fetch step fails with a proxy error (`403 Forbidden`, `Tunnel connection failed`, or npm `E403`). Squid logs every refused request as `TCP_DENIED/403`:

```bash
sudo -u "$ADMIN_USER" scripts/ops/coding-egress.sh denied 2h   # refused hosts, most frequent first
docker logs <egress-proxy container> 2>&1 | grep TCP_DENIED
```

Add the host to `CODING_EGRESS_ALLOW` (or as a project registry, which needs no deploy) and re-run phase 12. Tools that ignore proxy variables, or open raw TCP connections (a database on another host, SSH git remotes), cannot get out. Use HTTPS remotes. Turn it off with `CODING_EGRESS_ALLOWLIST=off` and phase 12. After a change to `docker/egress-proxy/squid.conf`, restart the proxy (`docker restart <egress-proxy container>`): compose does not recreate it for a mounted file.

**Workspace reuse.** The local launcher mounts one named volume per ticket at `/workspace` (`ts-coding-ws-<hash of tenant, delivery workflow, work order and repository>`, labelled `ts-harness.coding-workspace`). A revision of the same ticket finds the clone, installed dependencies and Node toolchain from the run before: the worker drops edits an interrupted run left uncommitted, fetches the PR head, and reinstalls only when a lockfile changed. The launcher removes ticket volumes older than `CODING_WORKSPACE_TTL_HOURS` (default 48) once an hour; a volume a worker still uses stays. A ticket revised after its volume was removed clones again. `CODING_WORKSPACE_REUSE=off` gives every job a fresh anonymous volume as before. Each coding result records seconds per phase (`timings`: setup, coding, verification, review, push).

**Generated files CI checks.** When the repository's CI regenerates a file and fails on a difference (a step that runs a generator, then `git diff --exit-code <files>` or `git diff --quiet`; for example `npm run openapi` and `openapi.json`), every verification runs that generator first, so the regenerated files are committed with the change. Only package-script commands (`npm run`, `yarn`, `pnpm run`, `bun run`) and `npx prisma generate` are run, never a script named like deploy, publish, release, push, upload or migrate. A failing generator fails verification (`generated_files_failed`). The regenerated files are not reverted as undeclared, and code review does not count them as out of scope.

**Pre-push review.** Once host verification passes and the change is committed, a stronger model reviews it inside the job, with the code review gate's checklist and blocking rule (`TS_HARNESS_PRE_PUSH_REVIEW_MODEL`, default the guided coding model; `off` disables it). Besides the gate's checklist it applies the deep checks the gate most often finds after tests pass: input coercion (null or empty turned into 0), storage precision (comparing before rounding to the stored scale), change detection and idempotency (repeat reads, related data reaching hooks), partial failure, concurrency, error paths, boundaries and permissions. It writes its findings to `.ts-harness/review/` outside the repository, and anything it changed in the repository is reset. Blocking findings go back to OpenCode on the run's own model for a fix pass, then verification runs again; up to `TS_HARNESS_PRE_PUSH_REVIEW_ROUNDS` rounds (default 2). A fix that breaks verification is dropped and the last verified commit is pushed. The review has a time budget (`TS_HARNESS_PRE_PUSH_REVIEW_BUDGET_SECONDS`, default 25 minutes; 0 = none): once it is spent, no new round starts and the last verified commit is pushed, so a long review never runs the job into its runtime limit (the result's `pre_push_review.status` is `out_of_time`). After a review fix, when the repository runs CI on pull requests into its base branch (read for every job, whether or not the review is on), the job runs a quick re-check instead of the whole verification again (without such CI, or when it cannot be read, the full verification runs again, so the pushed commit always has a full test run behind it): the tests related to the changed files (`vitest related` / `jest --findRelatedTests`, else the unit suite), the static checks on the changed files and the security scan; BDD runs only when a feature or step file changed, and the integration suite and coverage are left to the full run before it and to CI. The PR's evidence keeps the full run's checks with the re-check beside it (`recheck`; `review_recheck` when a targeted re-check after a verification fix pass already holds `recheck`). Every check records how long it took (`seconds`). Findings still open after the last round are pushed as is: the gate decides. The result records the rounds (`pre_push_review`: reviews, fixed, open blocking findings). The gate still reviews every PR; it is a different model and the final word.

**Backend spec for web jobs.** A web repository's job carries its backend's `openapi.json` (`api_contract` in the job spec), read by the workflow runner with the harness's GitHub access: the backend named in the web repository's `.ts-harness.yml` (`contract.openapi`), else the one API repository (role `api`/`backend`/`server`/`service`, or template `node-api`) in the program's project. The worker writes it to its state directory, sets `OPENAPI_CONTRACT` and `OPENAPI_SOURCE`, and the prompt says where it is; coding workers' own tokens cover only the repository they work on. Without it the worker still tries to fetch the spec itself.

**Sub-agents.** The implement prompt lets OpenCode run at most `CODING_MAX_SUBAGENTS` sub-agents at once (default 4). It is an instruction, not a setting OpenCode enforces.

**Blocked runs.** The implement prompt tells OpenCode to write `{"reason", "needs"}` to `.ts-harness/blocked-<work order>.json` in the workspace and stop when something outside its control prevents the whole work order. The run then ends as `blocked: <reason>` without pushing, and the step waits for a person.

**Pre-push review trial (gate rubric).** Measured over 25 tickets, the review above fixed 1 to 7 issues per ticket but the gate still blocked every first push (25 of 25) with about as many findings, at about 10 minutes per ticket. So the review now reviews with the gate's own instructions: the judging sections of `skills/review/governed-code-review/SKILL.md` (untrusted input, review depth, deep checks, checklist, severity, not in scope, reading beyond the diff), read by the workflow runner when it builds the job and passed in as `review_rubric`, with the gate's blocking rule. `TS_HARNESS_PRE_PUSH_REVIEW_VARIANT=legacy` restores the prompt above; the result records `pre_push_review.variant`. It runs on the coding provider's model, because coding workers hold only that provider's key; the gate may use another provider. Measure it with `scripts/ops/pre-push-review-trial.py` (inside agent-runtime): it compares the gate's first verdict for `gate_rubric` and `legacy` tickets. The agreed rule: after 10 trial tickets, fewer than 3 first-try gate passes means turning the review off.

**Switching the pre-push review off.** Set `TS_HARNESS_PRE_PUSH_REVIEW_MODEL=off` in the instance env (`$DATA_DIR/.setup/instance-env.sh`, an `export` line) and re-run phase 12 (`docs/runbooks/re-run-bootstrap-phase.md`); phase 12 carries it into the compose env and the workflow runner, which builds each coding job's request without a reviewer. Remove the line and re-run phase 12 to turn it back on. `TS_HARNESS_PRE_PUSH_REVIEW_ROUNDS=0` is not the off switch: the review still runs once, only without fix rounds. Trial result (49 tickets): the review made the difference on the gate's first verdict once; most first-try passes had nothing for it to fix, and on most gate blocks it had found nothing. It is off on the reference instance.

**Model routing.** Revisions run on the stronger coding model (`TS_HARNESS_REVISION_CODING_MODEL`, default the guided coding model; `off` keeps the usual model), since the first run already had verification and the pre-push review. `TS_HARNESS_STRONG_MODEL_FROM_REVISION` sets the first revision that does (default 1, every revision; 3 keeps revisions 1 and 2 on the usual model). Guided and triage revisions always use the stronger model. A work order the planner marked `Complexity: High` starts on the stronger model too (`TS_HARNESS_COMPLEX_CODING_MODEL`, same default and `off`).

The `sweep-coding-jobs` scheduler job runs every 60 seconds. A running job with no heartbeat for 5 minutes (`CODING_JOB_HEARTBEAT_TIMEOUT_SECONDS`, default 300; the worker beats every 30 seconds from a background thread, and a busy worker once missed 90 seconds of beats while still working), a job still `starting` after 5 minutes (`CODING_JOB_START_TIMEOUT_SECONDS`: the launcher may be pulling the image or starting the container), or a job running over 4 hours (`CODING_JOB_MAX_RUNTIME_SECONDS`, default 14400; install config `runtime.coding_job_max_runtime_minutes`) is marked `lost`; the launcher stops its container and the task blocks with `transport_error: coding job lost: ...`, which the retry policy retries. Cancelling a workflow or program cancels its jobs and the launcher stops their workers.

A first run (no PR yet) pushes a work-in-progress snapshot to its work branch every 15 minutes while OpenCode codes (`CODING_CHECKPOINT_SECONDS`, default 900; 0 = only at the phase boundaries), after coding and after each verification fix pass, built in a throwaway index so nothing in the checkout changes, and only after a clean secret scan. About 20 minutes before the limit it starts no new fix pass, pushes a snapshot and ends as `time_limit`. That stop, a model provider stopping OpenCode (`provider_interrupted`), a stall (`stalled`) and a run marked `lost` are retried, and the next run continues from the branch on GitHub instead of starting over.

Turn it off by setting the flag back to `false` and re-running phase 12. Jobs already queued still finish; new deliveries run in agent-runtime again.

## Projects with several repositories

Add the repositories under **System → Projects → (project) → Repositories**. With the GitHub App installed, only repositories an installation covers can be added.

- One repository: every work order goes there, ahead of `IMPLEMENT_WORK_ORDERS_REPO_URL`.
- Several: the planner writes `Repository: owner/name` under each `# WO-NNN` heading. The planner contract rejects a missing or unknown repository, and dependencies that run both ways between two repositories.
- Each work order's coding run clones its own repository and opens its PR there, using the repository's base branch when one is set.

A program reads the project's repositories when each phase starts, so a repository added mid-program applies from the next phase.

## Host verification test stacks

After OpenCode finishes, the host installs the repo's declared dependencies and runs its own test command (`runtime/ts_harness/implementation/test_env.py`). The first matching stack wins:

| Repo signal | Stack | Unit command | BDD |
|---|---|---|---|
| `package.json` with a `test` or `test:unit` script | node | `<pm> test` / `<pm> run test:unit`, where `<pm>` is npm, pnpm or yarn (see below) | `<pm> run test:bdd` / `cucumber` / `bdd` script |
| `go.mod` | go | `go test ./...` | `.feature` suites (godog) run inside the unit command |
| `Cargo.toml` | cargo | `cargo test` | inside the unit command |
| `mvnw` or `pom.xml` | maven | `./mvnw -B test`, else `mvn -B test` | inside the unit command (Cucumber JVM) |
| `gradlew`, `build.gradle`, `build.gradle.kts` | gradle | `./gradlew test`, else `gradle test` | inside the unit command |
| `pytest.ini`, `[tool.pytest` in `pyproject.toml`, `[tool:pytest]` in `setup.cfg`, `[pytest]` in `tox.ini`, `conftest.py`, or `.py` files under `tests/` | python | `<venv>/bin/python -m pytest` | `behave.ini`, `features/environment.py`, or `features/steps/*.py`: `python -m behave` |
| `Makefile` with a `test:` target | make | `make test` | n/a |

A bare `tests/` or `features/` directory does not select a stack. Multi-stack monorepos use the first match.

**Node package manager.** The `packageManager` field in `package.json` wins, then the lockfile: `pnpm-lock.yaml` is pnpm, `yarn.lock` is yarn, anything else npm. pnpm and yarn run through corepack (shipped with Node); the host puts `pnpm` and `yarn` shims on the work order's `PATH`, so OpenCode uses the same tool.

**Type check and lint (Node).** After the tests, verification runs the repo's type check: its `typecheck`, `type-check`, `check-types`, `types:check` or `tsc` script, else `node_modules/.bin/tsc --noEmit -p tsconfig.json` (skipped for a references-only tsconfig). With an ESLint config and `node_modules/.bin/eslint`, it lints the files the work order changed, not the whole repo, so existing lint debt does not block. Failures are `typecheck_failed` and `lint_failed` and go to the fix passes like test failures.

**Node version.** The repo's pin (`.nvmrc`, `.node-version`, `.tool-versions`, `volta.node`, then `engines.node`) decides which Node runs. When the image's Node does not satisfy it, the newest matching release is downloaded from nodejs.org (checked against its `SHASUMS256.txt`) into the shared cache and put first on `PATH`. An exact pin is met by the same major, so `.nvmrc` 24.14.1 keeps the image's 24.x.

**Databases and integration tests.** The coding worker image ships Postgres and Redis (`implementation/test_services.py`). A job starts the ones the repo uses on loopback: Postgres when it depends on `pg`, `postgres`, MikroORM's Postgres driver, Prisma with `provider = "postgresql"`, `psycopg`/`asyncpg`, or a compose file with a Postgres image; Redis for `ioredis`, `redis`, `bull`/`bullmq` or a Redis image. It creates the role and database the repo's env template names (`.env.test`, `.env.example`, `env-example*`, ...), writes `.env` from that template with compose host names pointed at `127.0.0.1` (only when `.env` is absent; it never reaches the PR), and exports `DATABASE_URL`, `PG*` and `REDIS_URL`. MySQL and MongoDB are not in the image; the prompt says so and those tests run only in CI.

The integration suite runs after the unit tests, type check and lint pass, with the databases dropped and recreated first. Declare it in `.ts-harness.yml` at the repo root:

```yaml
services: [postgres]                  # detected when omitted
env_file: env-example-relational      # detected when omitted
integration:
  setup: [npm run build, npm run migration:run, npm run seed:run:relational]
  background:                         # started in order, each waited for, stopped afterwards
    - run: npx --yes maildev@2.0.5 --smtp 1025 --web 1080 --ip 127.0.0.1
      wait_for: 127.0.0.1:1080        # host:port or an http(s) URL
    - run: npm run start:prod
      wait_for: 127.0.0.1:3001
  command: npm run test:e2e -- --runInBand
  timeout_seconds: 1200
```

A declared suite blocks: a failure is `integration_tests_failed` and goes to the fix passes. Without the block, a `test:integration`, `test:int` or `test:db` script runs when a database is up, and a failure is only a note in the evidence. OpenCode runs the same suite with `ts-harness-integration`.

**Coverage.** When the work order mentions coverage (or `TS_HARNESS_COVERAGE=always`), a passing verification also runs the tests with coverage (Jest, Vitest with `@vitest/coverage-v8` or `-istanbul`, pytest with pytest-cov), with the repo's thresholds off. The overall line percentage and each changed source file's go into `verify_summary`; QA compares them with the targets. Coverage never fails verification.

**Frontend (React) repos.** A repo with `react-dom`, `next`, or Vite with React is a web app:

- Verification also runs its `build` script after the type check and lint. Bundlers catch what `tsc` misses: unresolved imports, server/client boundaries, env access at build time.
- A repo that uses Vitest runs with `CI=true`, for OpenCode and the host alike. A bare `vitest` script otherwise watches and never exits.
- Every host command has a 30-minute limit (`TS_HARNESS_VERIFY_COMMAND_TIMEOUT`), so a hanging test fails the check instead of the job.
- The coding worker has Chromium's libraries and a preinstalled Playwright browser under `PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright` (version in `docker/Dockerfile.coding-worker`). After installing dependencies, the host runs the repo's own `playwright install chromium`, which downloads only when the repo pins a different Playwright.
- With a `playwright.config.*`, the Playwright suite runs as the integration suite (`--reporter=line`; the HTML report never opens a server). It's advisory unless `.ts-harness.yml` declares it. Declare it when the suite needs a mock API or other background process:

```yaml
env_file: .env.example-e2e        # written to .env even without databases
integration:
  background:
    - run: yarn run-mock-server
      wait_for: 127.0.0.1:8080
  command: yarn playwright test --reporter=line
```

- Before each verification, the worker stops every process OpenCode left running (a `yarn dev &`, a mock API), except the job's databases. Otherwise the suite's own web server finds its port taken. The local launcher starts workers with `docker run --init`, so finished processes are reaped.

**MySQL and MongoDB.** Besides Postgres and Redis, the worker ships MariaDB (MySQL-compatible) and MongoDB.

- **MariaDB** starts for `mysql2`, `mysql`, `mariadb`, MikroORM's MySQL drivers, Prisma `provider = "mysql"`, `pymysql`/`mysqlclient`, or a `mysql`/`mariadb` compose image. The role and database come from the template, including `MYSQL_*` keys and `MYSQL_ROOT_PASSWORD` for `root`. The job exports `MYSQL_URL` and `MYSQL_*`, and `DATABASE_URL` when there is no Postgres.
- **MongoDB** starts for `mongodb`, `mongoose`, Typegoose, Prisma `provider = "mongodb"`, `pymongo`/`motor`, or a `mongo` image. It runs as a one-node replica set `rs0`, which Prisma and transactions need, without auth. Local `mongodb://` URLs in the template are rewritten to it without credentials. `mongodb+srv` and remote URLs stay as they are. The job exports `MONGODB_URI`/`MONGO_URL`.
- Each integration run drops and recreates the databases. Elasticsearch, Kafka and RabbitMQ are reported as unavailable.

**Monorepos.** With npm, yarn or pnpm workspaces (and Turborepo or Nx on top), checks follow the changed packages:

- **Lint:** changed files are grouped by the nearest ESLint config and linted from that directory.
- **Type check:** a root type-check script runs once. Otherwise each changed package runs its own script, or `tsc --noEmit` on its tsconfig.
- **Build:** changed web-app packages build through `turbo run build --filter=<pkg>` (dependencies first), or the workspace tool.
- **Playwright:** a changed package's Playwright config is found and run from that package.
- **Unit tests:** the root `test` script (for example `turbo run test`) runs as before.

**Screenshots.** After the declared or detected Playwright suite passes, the host reruns only the specs the change added or edited, with traces and screenshots on. From each trace it keeps the page as it was right after an assertion passed (`step-N`, the frame painted before the next action). That's up to 4 frames per test, spread across its assertions, and they show what the test checked. A screenshot at the end of a test usually shows the state after cleanup. The end-of-test image is the fallback. It uses the repo's own config (web server, setup project, storage state) through a temporary wrapper. The images are published three ways:

- **Evidence branch:** up to 6 images go on `ts-harness-evidence/<work branch>`, one parentless commit built with git plumbing, so the work branch is untouched.
- **PR comment:** a single **Screenshots** comment, updated on revisions, links them by commit.
- **QA:** QA receives the same images as image input.

The evidence branch is deleted when the PR merges. A change without Playwright specs has no screenshots; QA treats UI criteria as `unverified` rather than failed.

**Large repos.** In a repo with more than 120 test files (`TS_HARNESS_RELATED_TESTS_THRESHOLD`), host verification runs only the tests related to the changed files: `vitest related --run <files>` or `jest --findRelatedTests <files>`, keeping the arguments of the repo's test script. CI still runs the full suite on the PR, and the evidence says which ran.

**Test workers.** Playwright and Vitest size their worker pools from the CPUs Node sees, which are the host's, not the container's quota. Verification reads the real allowance (cgroup v2 `cpu.max`, v1 `cpu.cfs_quota_us` / `cpu.cfs_period_us`, never more than the CPUs it can be scheduled on) and uses one worker less than that, at least 1 (2 CPUs: 1, 4: 3, 8: 7), leaving a CPU for the app server the browser tests talk to. `TS_HARNESS_TEST_WORKERS` overrides it: a number, or `off` to pass nothing. The count reaches:

- Playwright as `--workers=N`, when the BDD command runs it directly or its package script ends with `playwright test` (`bddgen && playwright test`: `npm run test:bdd -- --workers=N`; pnpm and yarn without `--`). A script that ends with anything else, or that already sets `--workers`, is left alone.
- Vitest (1.1 and later, read from `node_modules/vitest`) and Jest as `--maxWorkers=N`, on the same rule; an unknown or older Vitest gets nothing.
- `PLAYWRIGHT_WORKERS=N` in the test environment, which `templates/react-web/playwright.config.ts` reads, for repositories whose script cannot be told.

The evidence and the result record the count (`test_workers`).

**Re-check after a verification fix pass.** When the first verification fails, OpenCode gets a fix pass and verification runs again. When the repository runs CI on its pull requests (`repo_has_pr_ci`, read for every job), that run is a targeted re-check (`runtime/ts_harness/implementation/recheck.py`); without such CI, or when it cannot be read, every pass re-runs everything as before. The re-check runs:

- **Unit tests that failed:** the failed test files (read from Vitest/Jest output) plus the tests related to the files the fix changed (`vitest related --run` / `jest --findRelatedTests`). Unit tests that passed run again only for the files the fix changed. When the failed files cannot be read (a coverage threshold, unhandled errors, other output) or the runner is not Vitest or Jest, the whole unit suite runs.
- **BDD scenarios that failed:** Playwright `--last-failed` when the installed Playwright has it (1.44+) and its `.last-run.json` from that run lists the failures; else the failed spec files read from the output (playwright-bdd's generated `.feature.spec.js`); else the whole BDD suite. A fix that changes a feature file adds it to the run; one that changes a step definition, a support file under `features/` or the Playwright config runs the whole suite. BDD that passed and whose inputs the fix did not touch is not re-run. Narrowing needs the BDD script to end with `playwright test`; otherwise the whole suite runs.
- **Always:** generated files, the static checks on the changed files (type check, lint, format, build) and the security scan.
- **Integration suite:** only when it failed or did not run before; one that passed (or was covered by the passing BDD run) is kept.
- **Evidence:** a passing re-check captures screenshots, frame captures and coverage exactly as a passing full run does. Screenshots an earlier run of the job already produced are kept, not deleted and taken again.

Anything that cannot be narrowed (no test runner, a missing toolchain, out of memory) runs in full. Checks that were not re-run appear as "not re-run (passed before the fix)". The evidence keeps the full run's checks and puts the re-checks beside them under `recheck` (`targeted`: which fix pass, what ran; `checks`: each check's latest re-run across fix passes); the top-level `result` and `reasons` are the last re-check's, and `full_run` keeps the first run's. The PR body shows both tables, QA's summary both lists, and the run card's step reads "re-checking failed tests after fix pass N". CI on the pull request still runs the full suite.

**Formatting.** When CI runs a Prettier check (in a workflow, or through a package script a workflow calls), the host runs `prettier --check` on the changed files too. A repo whose CI does not enforce formatting is not held to it.

**Memory.** When the kernel kills OpenCode, or a verification command such as `next build`, for memory, the job fails as `out_of_memory`, not as a code failure. The runner then queues it again with twice the memory, up to `CODING_WORKER_MAX_MEMORY` (default 6g).

- **Remembered size:** new jobs for a repository start with the largest memory any recent successful job for it needed.
- **Launcher limit:** the local launcher only starts a job when its memory fits beside the running workers, within host memory minus `CODING_HOST_RESERVED_MEMORY`.
- **ECS:** size projects with a worker size (Projects > Coding workers), or the install with `CODING_WORKER_SIZE`. The retry doubles the memory the job ran with (its own, else `CODING_WORKER_MEMORY`, else the preset's), so with `large` or `xlarge` the default 6g cap leaves no retry; raise `CODING_WORKER_MAX_MEMORY` with it: an `export CODING_WORKER_MAX_MEMORY=12g` line in the instance env (`$DATA_DIR/.setup/instance-env.sh`), then phase 12, gives a Large worker (8 GB) one retry at 12 GB.

**BDD.** Gherkin feature files are required only in a repo that already uses them (feature files, a BDD script, or a Cucumber dependency) or has no test setup at all. A repo with its own runner and no Gherkin (a NestJS app with Jest, a Go service) covers a work order's Given/When/Then acceptance tests with its own tests; the agent is told not to add Cucumber there.

Dependencies installed before OpenCode runs and again before each verify (only when a manifest changed):

- Python: `requirements.txt`, `requirements-dev.txt`, `requirements-test.txt`, and `pip install -e .` for a `pyproject.toml` with `[project]`. Always into the work order's venv, never the runtime's site-packages.
- Node: `npm ci`, `pnpm install --frozen-lockfile`, or `yarn install --frozen-lockfile` (`--immutable` for yarn 2+) when the lockfile exists, else a plain install.
- Go: `go mod download`. Cargo, Maven and Gradle fetch during the test run.

Where things live, per delivery under `/workspace/dev-agent/coding-backend/<WO>-<suffix>/`:

- `.ts-harness/venv/`: virtualenv with pytest and behave installed offline from `/opt/ts-harness/wheels` (pins in `docker/test-runner-requirements.txt`).
- `.ts-harness/deps.json`: manifest hashes of the last successful installs.
- `../.cache/`: shared Go, npm, Cargo, Gradle and Maven caches, reused across work orders.
- `repo/.git/info/exclude`: `node_modules/`, the stack's build output (`target/`, `.gradle/`, `build/`), the harness's own `.opencode/` skills and config, and Python bytecode, so none of them reach the team's pull request. The repo's `.gitignore` is never edited.

OpenCode runs with the same `PATH` and venv, so its own test runs match host verification. The agent-runtime image ships Go, Node.js LTS, JDK 21 with Maven and Gradle, Rust (minimal profile), make and gcc; bump versions with their checksums in `docker/Dockerfile.agent-runtime`.

## Base-branch test baseline (known failures)

The check is lazy: it costs nothing while a run's checks pass (`implementation/baseline.py`). When host verification fails on a unit, BDD or integration check, and before a fix pass is spent on it, the coding worker runs **only the failing tests** again on the base commit:

1. **Base checkout.** `git worktree add --detach <workspace>/.ts-harness/base-<sha> origin/<base>`: inside the job's workspace, outside the repository directory, sharing the clone's objects (`implementation/base_checkout.py`). It is made once per run, reused by later fix passes, and removed when the run ends.
2. **Dependencies.** Node: for the root and each workspace package with a `node_modules`, when `package.json` and the lockfile are byte-identical on the base and in the ticket's tree, the base gets a symlink to the ticket's `node_modules` (no install). When they differ, the base runs the repo's own frozen install (`npm ci`, `pnpm install --frozen-lockfile`, `yarn install --frozen-lockfile`/`--immutable`) within the time cap; if that fails or times out the check is skipped with a note in the evidence. Python, Go, Rust and JVM use the job's virtualenv and shared caches as they are. The job's databases and services are shared; the ticket's leftover processes are stopped first.
3. **Narrowing.** The failing check's own command, moved to the base checkout, with only the failing tests: Playwright, playwright-bdd, Vitest and Jest by file, Cucumber.js and behave by feature file, pytest by node id. A runner it can't narrow is re-run whole only when the check took under 3 minutes; otherwise it is skipped.
4. **Re-run.** Each test that also fails on the base runs once more, unchanged. Failing twice: **known failure** (identifier, check, output excerpt, base SHA, date). Passing the second time: **flaky**. Passing on the base: the ticket's failure, as before.

When known failures were found and nothing else failed, verification runs again with them known (not counted as a fix pass): screenshots, frame captures, coverage and the integration suite only run on a clean pass. With CI on the repo that is the targeted re-check of the failed tests. Otherwise the fix pass starts with the known failures named in its prompt.

Cost: zero on a passing run (one `git rev-parse`). On a failing run: the worktree checkout (seconds; no clone, no install while the lockfile is unchanged), then the failing tests only, twice at most for those that fail on the base (for one Playwright feature, the app server start and the scenario: typically under a couple of minutes), and one more verification when it turns out only known failures failed. Each run on the base is capped at `TS_HARNESS_TEST_BASELINE_TIMEOUT` seconds (default 1200; a timeout records nothing).

Results are kept per repository, base SHA and date, a result per test (`fail`, `pass`, `flaky`). The runtime merges them into `runtime_kv` (`test-baseline` / `<repo>@<branch>`, newest 8 commit-and-date entries) and passes the entry for the job's base commit and today's date in the next job's spec. Another ticket or a revision on the same base that day reuses those results without running anything, and the first coding prompt names the known failures already found. A new date checks again, which is how a test that only fails on some dates is caught. Revisions and refreshes check against their own base (`origin/<base>` after the base merge), so results are never borrowed from an older base. Any error is logged (`coding_test_baseline_failed`) and the run carries on without the check. `TS_HARNESS_TEST_BASELINE=off` turns it off; set it (and the timeout) in the instance env: phase 12 passes both to the coding launcher, which passes them on to every worker (local Docker and ECS task overrides) and to the workflow runner.

How the known failures are used:

- **Agent prompt** (the first prompt, from results already cached for this base and date, and every fix prompt): the list, with "don't fix these unless the work order asks; if one blocks this work order's own checks, make the minimal fix and report it as a base-branch fix" (an entry in `.ts-harness/extra-files.json` whose reason starts `base-branch fix:`). Flaky tests are named too.
- **Host verification**: a unit, BDD or integration check that fails only on known-failing tests is marked `result: known_failure` and is not a verification failure; one new failing test (or output whose failing tests can't be read) fails it as before. The fix prompt names them, and the targeted re-check treats them as passed.
- **Pre-push review, code review, QA**: `verify_summary` and the PR body list them, and the PR body lists base-branch fixes. `review_precheck` adds `known_base_failures` and `base_branch_fixes` to each `input.prs` entry and rewrites the scope finding on a base-branch fix file. The skills (`governed-code-review` 1.14.0, `governed-qa-gate` 1.13.0) say a fix of a known failure is not out of scope and a known failure is not this ticket's defect.

Failing tests are read from each runner's default output (`implementation/test_report.py`): Playwright and playwright-bdd failure headers and its `N flaky` block, Cucumber.js `Failures:`, behave `Failing scenarios:`, Vitest `FAIL file > test`, Jest `●` after `FAIL file`, pytest `FAILED`/`ERROR` lines. Identifiers carry no line numbers or project prefixes, so the base and the ticket name a test the same way.

### Test health: bugs, flaky and date-dependent tests

After each coding job the runtime records the run in `runtime_kv` `test-health` / `<repo>` (`implementation/test_health.py`): the per-test results on the base, flaky tests (the re-run on the base, Playwright's own retry, or a test that passed after a fix pass that changed no file), and each test check's duration with its slowest tests.

- **Date-dependent**: on the same base commit the test failed on some dates and passed on others (a pass is a run on the base, or a full passing run of a change on that base that did not fix the test); "weekends only" when every failing date was a Saturday or Sunday and it passed on a weekday.
- **Bugs**: each known failure, date-dependent test, and test flaky in at least two runs gets one proposed bug, deduplicated by repository and test identifier, with the excerpt, base SHA, failing dates and whether it is flaky or date-dependent. It goes through the same path as nightly smoke failures: a `bug_to_jira_work_orders` program whose gates wait for a person before anything reaches Jira. At most 3 per run. Without Jira credentials, or with `TS_HARNESS_TEST_BASELINE_BUGS=off`, the bug is only recorded (`bug.status: recorded`).

### Weekly test suite digest

The `test-suite-digest` system job (checked daily, runs once a week) posts to the ops channel (as for ops alerts), per repository: the median full-pass duration per check per day and week over week (narrowed re-checks don't count), the slowest scenarios or test files the runner printed (Playwright `✓ ... (2.1s)`, Vitest and Jest per-file times, pytest `--durations`), and the flaky, date-dependent and known-failing tests with their bug state. When a check's full pass grew by more than `TS_HARNESS_SUITE_GROWTH_ALERT_PERCENT` (default 30; 0 turns the alert off) week over week, with at least two full passes each week, it also posts a `*TS Harness alerts*` line. `TS_HARNESS_TEST_HEALTH=off` turns off the store, the bugs and the digest. Re-run phase 15 to register the job.

## Review and QA after the base branch moves

A merge into the base branch sends every open PR on it through refresh, CI, code review and QA again. `review_precheck` records a `diff_fingerprint` (each PR file's name, status and head blob sha). When it matches the fingerprint of the last code review or QA run that passed, the runner reuses that verdict (`carried_forward` in the step output, `verdict_carried_forward` in the runner log) instead of running the agent again; the `harness/qa` status is posted on the new head. CI still runs on the merged head. A conflict resolution, any change to a PR file (including one the base branch touched), a failed or blocked last verdict, or a human change request runs the agent. Set `TS_HARNESS_CARRY_FORWARD_VERDICTS=0` on the workflow runner to always rerun.

## Failure modes

| Symptom | Likely cause |
|---|---|
| Phase 10: `CODING_BACKEND_* missing` | SM still has Terraform `" "` — set real values and re-run phase 10 (apply will not overwrite) |
| `CODING_BACKEND_*` missing from `.env` after rotation | Old `rotate-secrets` bug; pull fix and re-run `scripts/ops/rotate-secrets.sh` |
| `CODING_BACKEND_PROVIDER is required` | Secret missing from runtime `.env`; re-run 10 + 12 (or rotate-secrets) |
| `GITHUB_TOKEN is required` | Populate `github-token`; re-run 10 + 12 (or rotate-secrets) |
| `coding_backend_readiness` failed with detail | Read gate `detail` (missing binary / env / tools_root / OpenCode path) |
| `work_order_body is required` | Planner markdown not patched onto program; re-complete planning |
| OpenCode not found | Phase `11h` not run; compose missing tools mount; or absolute `opencode/current` symlink (must be relative `current -> latest` so `/tools` resolves in-container) |
| Compose: `TS_HARNESS_TOOLS_ROOT_HOST is missing` | Phase 12 used an incomplete `sudo env` list; pull fix and re-run 12 (clear phase marker if needed) |
| Sandbox / network errors | Agent used `exec` instead of `run_coding_backend` |
| `await_human_merge` stuck | Resume payload `pr_url` does not exactly match deliver output |
| "Request changes" or `/revise` did nothing | The reviewer lacks write access, the review is on an older commit, or the workflow started on a definition before `verified_merge` 1.6.0. See [human rejection](governed-delivery-flow.md#human-rejection) |
| `external_blocked:github.pr_closed by <login>` | The PR was closed without merging; the work order stopped by design. Start a new work order to retry |
| Stage blocked: missing `pr_url` | Tool failed before PR create; check `run_coding_backend` error / `log_tail` / `log_path` |
| `transport_error: {"error":"request timeout"}` after ~5m | Agent-runtime still on old image/env without `TS_HARNESS_DISPATCH_REQUEST_TIMEOUT`; recreate agent-runtime |
| `verification_failed: shadowed_test_runner:pytest.py` (or `behave/`, `_pytest/`) | The change added a repo-root module that stands in for the test framework; the suite is not run. The fix pass asks OpenCode to delete it |
| `verification_failed: missing_toolchain:<tool>` with `fix_passes_used=0` | The repo's stack needs a tool the image lacks (old image, or an unsupported stack). Rebuild agent-runtime from the current Dockerfile; no fix passes are spent |
| `no_test_runner` on a non-Python repo | No manifest or test script the table above recognizes; add the standard runner to the repo's manifest |
| `opencode stalled: no output within the stall window` | OpenCode went silent (hung model call or tool) for `CODING_BACKEND_STALL_SECONDS`; it was killed. Check the end of the OpenCode log for the last action |
| Inbox shows a **Stuck step** after `barrier_blocked: code_review_blocked` or a QA block | The revision budget ran out. Choose revise again (fresh budget of `max_revisions`), accept as is, or stop; see "Code review" in `governed-delivery-flow.md` |
| Stuck at "OpenCode queued" | `coding-launcher` is not running, the worker image is missing, or `coding_max_running` jobs are already running. Check `docker logs` of the launcher for `coding_job_launch_failed` |
| `coding job could not start: ...` | The launcher failed to start a worker three times (image missing, Docker socket not mounted) and the work order blocked. Fix the launcher, then start the work order again |
| `transport_error: coding job lost: no heartbeat ...` | The worker died or lost the memory API. The runner retries; check the worker's logs if it repeats |
| `test runner install failed` / `pip install ... failed` in `log_tail` | Wheels missing from the image or a broken requirement; the tests then fail with the import error |

## Related

- [onboard-a-repo.md](onboard-a-repo.md): `.ts-harness.yml` by work order, branch protection, first work orders.

- [governed-delivery-flow.md](governed-delivery-flow.md) section B2
- Runtime config: `implementation.coding_backend`, `implementation.repos.implement_work_orders`
