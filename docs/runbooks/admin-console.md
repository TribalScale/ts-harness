# Admin Console Runbook

Operator console for Inbox, Chat, Programs, and System. The browser talks **same-origin** to nginx (prod) or Vite (dev); APIs are proxied to agent-runtime.

## Cloud installs (AWS and GCP)

Bootstrap starts the console for you. Phase 12 adds `docker/docker-compose.admin-ui.yml` to the compose stack, and phase 6 points `tailscale serve` at the console on port 8080. Open `https://<tailscale-fqdn>` from a device on your tailnet. The cloud firewall only opens SSH, so port 8080 is not reachable from the internet.

Because the tailnet root now serves the console, nginx proxies every agent-runtime route, not only the console APIs. OAuth callbacks, SCIM, `/webhooks/github`, and `/channels/*` keep working on the tailnet URL.

On a host bootstrapped before this change, re-run phase 12 (its fingerprint changes, so it builds and starts `admin-ui`), then delete `/vol/ts-harness-data/.setup/phase-06-tailscale.done` and re-run phase 6 so the tailnet root moves from port 18789 to 8080. See [re-run-bootstrap-phase.md](re-run-bootstrap-phase.md).

## Production deploy (manual compose)

```bash
export ENTERPRISE_ASSETS_DIR=/path/to/ts_harness
export TS_HARNESS_CONFIG_DIR=/path/to/config-dir
export TS_HARNESS_TOOLS_ROOT_HOST=/path/to/tools
export ADMIN_UI_PORT=8080

docker compose \
  -f docker/docker-compose.agent-runtime.yml \
  -f docker/docker-compose.admin-ui.yml \
  up -d --build
```

Open `http://<host>:8080`. nginx serves `admin-ui/dist` and proxies `/admin`, `/healthz`, `/session`, `/cron`, `/workflow`, `/metrics`, and the remaining gateway routes (`/oauth`, `/scim`, `/webhooks`, `/channels`, `/skills`, `/mcp`, `/connectors`, `/memory`, `/sandbox`) to `agent-runtime:18789`. nginx re-resolves `agent-runtime` through Docker DNS, so recreating that container does not leave the console pointing at a stale IP.

The console session is an HttpOnly cookie named `ec_session`. `Secure` is set when `X-Forwarded-Proto` is `https`, or when `TS_HARNESS_SESSION_COOKIE_SECURE` is `true`. Leave it unset for the plain HTTP console on port 8080. A bearer pasted into curl still authenticates; the cookie origin check applies only when the cookie is the credential.

The console is a light-only UI built for the team and its clients, so its wording avoids internal names. Wider than 768px it has a left sidebar with every page (Inbox with the number of things that need you, Live, Chat, Programs, Workflows, Memory, System) and the account area. **Collapse menu** at the bottom shrinks it to a 72px icon rail (names stay as tooltips and accessible labels, the Inbox count becomes a dot, the current page stays highlighted); **Expand menu** brings it back, and the choice is remembered per browser (`localStorage` key `ts-harness.nav-collapsed`; without storage it lasts for the page). At 768px and narrower the sidebar is replaced by a top bar whose **Open menu** button opens the same entries in a slide-out drawer: focus moves into it, Tab stays inside, and Escape, the dimmed backdrop or picking a page closes it and returns focus to the button. Most list pages open details as slide-overs below 1024px; the Inbox opens an item as its own screen on a phone. Colours and type come from the `--ts-*` design tokens in `admin-ui/src/styles.css` (Inter, falling back to the system font). Durations read "40 s", "5 m 50 s", "2 h 10 m" (`admin-ui/src/format/duration.ts`), and raw run output loses terminal colour codes before it is shown (`admin-ui/src/format/ansi.ts`).

### Artemis compose caveat

On Artemis, `memory-api` shares the `agent-runtime` network namespace. Any deployment that recreates `agent-runtime` must also recreate `memory-api`; otherwise the memory service can remain attached to the old runtime namespace and appear unavailable from `/healthz`.

### Production auth (OIDC)

1. Set runtime identity (see `config/ts-harness-runtime.yaml.tmpl` `identity:` block):

```yaml
identity:
  provider: oidc
  issuer: https://your-idp.example
  audience: ts-harness
  jwks_url: https://your-idp.example/.well-known/jwks.json
  client_id: <public-spa-client-id>
  authorization_endpoint: https://your-idp.example/authorize
  token_endpoint: https://your-idp.example/oauth/token
```

2. Env (container / host):

| Variable | Purpose |
|----------|---------|
| `OIDC_CLIENT_ID` | Optional override of `identity.client_id` |
| `OIDC_AUTHORIZATION_ENDPOINT` / `OIDC_TOKEN_ENDPOINT` | Optional endpoint overrides |
| `OIDC_SCOPES` | Default `openid profile email` |
| `TS_HARNESS_ALLOW_STATIC_TOKEN` | Set `false` in production |
| `TS_HARNESS_OIDC_STATIC_FALLBACK` | Keep `false` in production |
| `TS_HARNESS_REQUIRE_ADMIN_ORIGIN` | Set `true` so mutating `/admin` calls require `Origin` |
| `ADMIN_RATE_LIMIT_MAX` / `ADMIN_RATE_LIMIT_WINDOW_SECONDS` | Default 120 / 60s |

In OIDC mode the gateway still accepts `GATEWAY_TOKEN` from internal services (workflow runner, release gates, hooks) as `auth_provider: service`. It is never accepted when unset or left at the `dev-token` default, so set a strong `GATEWAY_TOKEN` and keep it out of browsers.

3. Put the console URL in `gateway.allowed_origins` (e.g. `https://claw.example.com` or `http://host:8080`).

### Cron CRUD note

With local state, `runtime-cron-jobs.json` is mounted **read-write** so the console can persist jobs, and all replicas on the host share the file.

With `TS_HARNESS_STATE_BACKEND=postgres` the cron file lives in Postgres (shared files, namespace `cron`) and each replica keeps a mirror of it ([shared-state.md](shared-state.md)). Edits take a lock in Postgres, so any replica can save; two saves at once give the second admin a conflict to reload. The scheduler lease holder picks up the change on its next tick. Phase 15 merges system jobs through the memory API, so admin-added jobs are kept.

## Local development

```bash
export GATEWAY_TOKEN=dev-token
ts-harness

cd admin-ui
# optional: VITE_GATEWAY_PROXY_TARGET=http://127.0.0.1:18789
npm install && npm run dev
```

Open `http://127.0.0.1:5173`. Static bearer login is the default when `identity.provider=static`.

## Smoke test

```bash
export GATEWAY_TOKEN=dev-token
export GATEWAY_URL=http://127.0.0.1:18789
export ADMIN_UI_ORIGIN=http://127.0.0.1:8080
chmod +x scripts/smoke/admin-console-smoke.sh
./scripts/smoke/admin-console-smoke.sh
```

Manual path: login → Inbox → Chat round-trip → Programs → System → Cron create/trigger.

## Tabs

- **Inbox** — skill drafts (`admin`/`owner`), tool approvals, workflow gates, stuck steps, knowledge notes and **chat proposals** (an offer such as "I can start the jira_to_pr program … reply yes" still waiting in a conversation; **Cancel proposal** drops it so a later yes there cannot start it, `POST /admin/proposals/cancel`; `/cancel` in the conversation does the same). Approving a gate is safe to repeat: the item leaves the list at once, and a second approval of the same gate returns `already_decided` instead of starting the next phase again.
  - **Filters:** All plus a chip for each type that has items (Stuck, Approvals, Gates, Paused, Notes, Skills, Proposals, Improvements); the empty types sit under **More (n)**, and an empty filter says "Nothing here right now". The round button refreshes the list.
  - **List:** "Needs you now" (stuck steps, readiness questions, gates, tool approvals, then paused work) above "Suggestions · no rush" (lessons, skill drafts, improvement proposals, chat offers); within each, the longest waiting first. A card shows the ticket key (or the program, or what kind of suggestion it is), a coloured badge (Decision, Questions, Approval, Paused, Suggested), the ticket's title (`meta.ticket_title`, else the step in words), why it waits in one plain line ("The coding run failed", "Used all automatic revisions", "Reached the limit of coding runs", "The reviewer and the tests (or QA) disagree", "Waiting for answers") and how long it has waited.
  - **A stuck step:** key, badge and wait time; the title; what happened in plain words. **Our recommendation** (when the automatic review of the stop gave one) or **What would you like to do?** holds the three main choices: the recommended (or usual) decision, the other choice, and **Stop this ticket**, with an optional note sent as the guidance for a revise or retry. **Other actions** has the remaining decisions (for example **Retry as is**), **Amend work order** and **Pause this ticket**; links go to the pull request, the ticket in Jira (`meta.ticket_url`, when a Jira site is configured) and the program. **Work on this locally** (you need access to the repository) opens the take-over panel. **Details** (open for decisions, folded for suggestions) holds the evidence: why it is stuck, the last attempt, what the automatic review found and tried, and the technical ids (work order, step, workflow, task) and raw metadata.
  - **A suggested lesson:** **Use this lesson** (approve), **Edit first** (opens it in Memory) and **Dismiss** (reject) at the top, the lesson text, the note it replaces if any, and where it came from (pull requests, program, tickets). Rows with no value ("Not provided") are left out for every type.
  - **On a phone:** one column; tapping a card opens it as its own screen with **Back to Inbox** and the decision buttons pinned at the bottom.
- **Live** (`#/live`, `GET /admin/live`) — every ticket or work order being built across the running programs you can read, refreshed every 10 seconds.
  - **Now tab, summary:** how many tickets are being built, waiting for you, going in circles and merged today, then coding jobs running (of `CODING_MAX_RUNNING`), queued, tickets in progress and paused.
  - **Filters:** All · Needs attention (waiting for you, going in circles, paused) · On track · Queued, each with its count.
  - **One row per ticket:** the ticket key, a health badge, the ticket's own title (its Jira summary or work order heading, `title` from `GET /admin/live`; never the program's request), one plain status line (for example "Running tests · re-checking 2 fixed tests" or "Code review and QA ask for opposite changes; needs your decision"), a five-step progress bar (Building → Testing → Code review → QA → Merge) with the current step coloured by health and named for screen readers, time in this step and in total, and a primary action: **Decide** opens the Inbox item (or the pull request when it is ready to merge), **See why** opens a looping ticket. Waiting-for-you rows come first; a wait of an hour or more shows in red. No raw coding output or terminal codes on the row.
  - **Health** (computed by the runtime, `runtime/ts_harness/workflows/live_view.py`):
    - **Waiting for you:** a step waits for a person (a decision, an approval, the merge, a stuck or failed step).
    - **Paused:** a pause covers the ticket.
    - **Going in circles:** the same gate (code review or QA) gave its last 3 blocking verdicts in a row on the same point (a finding of the latest verdict matches one in each of the two before, the way guided revisions match findings), or the ticket is on attempt 6 or later and the latest verdict blocked it.
    - **Queued:** waiting for a free coding slot.
    - **On track:** anything else.
  - **Expanded row** (the chevron, or tap on a phone): the current attempt's steps with their times in plain words (while coding: Setting up, Writing code, Running tests, Checking its own work, Pushing the changes, with the worker's timed steps inside each, from `coding_jobs.progress`, migration 050), why it is going in circles, the numbers behind the attempt (attempt number, revisions for review and QA findings against the automatic limit of 8, revisions for failed checks, runs a person approved, stronger model), the program, the latest output line (terminal codes removed); **Where the time went** (setting up, writing code, testing, review, waiting; `time_split` on the ticket story); the cost line (model, model and compute cost, worker size); the live **File changes** feed; and every action: Pull request, Program, Details (the full story below), Retry, Decide in Inbox, Pause/Resume, Amend work order. On a phone the cards stack compactly and the secondary actions sit behind **More actions**.
  - **Finished today:** tickets merged or closed today in your time zone with the time (`finished` on `GET /admin/live`, the last 24 hours). With nothing being built the page says so and lists the next tickets in line and what finished recently (`up_next`).
  - **Details:** each card (and each ticket on a program board) opens the ticket's story (`GET /admin/programs/<id>/tickets/<workflow_id>/story`), refreshed every 10 seconds, in your local time:
    - **where the time went:** coding, queued for a coding slot, CI, code review, QA and waiting for you, plus the coding cost;
    - **what happened, in order:** each coding run with its trigger (first run, code review findings, CI failure, guided, after triage, after `/revise` by a person), model, duration, cost, phases, the pre-push review result and the outcome (PR opened or updated, lost, failed); CI results; each code review or QA verdict with its blocking findings (severity, file and line, message; the first two shown, the rest on "Show more"); each wait for you with its length, and who decided with their guidance; merge and Jira close.
    - Revise decisions made in the Inbox record the person's email, so the story names them.
  - **Files** tab (`#/live/files`, `GET /admin/live/files?active=1&after=`): file changes in running tickets, polled every 5 seconds and grouped by ticket (key and the ticket's own title, `ticket_title` on each event), each with its change type (added, edited, deleted, renamed, restored, many files), line counts, step, how long ago, and a live dot while its run is still going. A file opens its change (`#/live/files/<id>`): the diff, where it happened, the file's other changes in the run and checks that failed on it. With nothing changing it says what will appear.
  - **History** tab (`#/live/history`, `GET /admin/history?days=&project=&repo=&outcome=&q=`): finished tickets and work orders across programs, newest first.
    - **Each run (one compact row, a stacked card on a phone):** ticket key and the ticket's own title (as on Now, never the program's request), outcome (Merged, Accepted, Stopped, Cancelled, Failed, Replaced), when it finished (relative), how long it took, attempts and cost (`cost_usd`, the coding jobs' model cost; "–" when no job recorded usage). **Timeline** opens the timeline with the program, repository, project, exact finish time and who decided (the merger, the person or the harness that accepted or stopped it); PR and program links sit on the row.
    - **Filters:** by period (7 to 90 days), project, repository and outcome; search by ticket key, title, program or repository.
  - **Metrics** tab (`#/live/metrics`, `GET /admin/metrics?days=&project=&repo=&running=`): delivery quality over the tickets and work orders that finished in the period (default 14 days; `running=1` adds the ones still running), across the programs you can read (the same access check as History), to see whether a change to the harness helps.
    - **Layout:** headline numbers first (Merged without help, Passed first time, Time to merge, Cost per ticket, Problems after merge, Rework per ticket), each with one plain line and, where two weeks of data exist, the change on the week before; then **By week** and the tickets. The harness's own numbers (who stepped in, post-merge signals, revisions by trigger, waiting share, stronger-model share, lost jobs, the improvement budget, the pre-push review numbers, harness issues, **Group by** and **Improvements**) sit in a collapsed **How the harness is doing** section. The pre-push review catch rate and gate disagreement show only when a pre-push review ran in the period (it is off by default). Harness issues say "Not set up" when `TS_HARNESS_SELF_REPO` is unset; setting it up is in `docs/runbooks/self-improvement.md`.
    - **First-try pass:** the share of finished runs (replaced runs left out) that merged with zero revisions of their coding step.
    - **Revisions per ticket:** median, mean and max, split by what triggered each revision (code review, QA, CI, guided, triage, `/revise` by a person, re-run after a failed run), using the same trigger rules as the ticket story.
    - **Time to merge:** first coding start to merge, over merged tickets; and the share of time waiting for a person against agent time (coding, code review and QA), from the story totals.
    - **Pre-push review catch rate:** the share of coding runs with a pre-push review (not `no_review`) whose review fixed at least one blocking issue, and how many it fixed.
    - **Gate disagreement:** of the successful coding runs whose pre-push review passed (its last round found nothing blocking) and that reached a code review verdict, the share the code review gate then blocked.
    - **Cost per ticket:** the sum of the coding jobs' usage `cost_usd`, median and total, and the share spent on the stronger model (runs whose coding step was explicitly sent to a model, a revision or guided attempt, and any run on that same model).
    - **Lost coding jobs:** how many coding jobs were lost (no heartbeat), of all coding runs.
    - **By week:** first-try pass rate and mean revisions per ticket for each week a ticket finished in, when the period spans more than one week.
    - **Tickets:** costliest first (then most revisions), with the ticket key and its own title (`title`), repository, outcome, rework rounds by trigger, cost, time to merge, time waiting for you and whether a person stepped in; **Story** opens the ticket's story. On a phone each ticket is a card.
    - Each ticket is read once (its workflow and one coding-jobs query), so a long period over many programs takes a few seconds.
- **Chat** — web channel (`web:` binding keys); Slack remains available. Tool and system transcript events render as annotations rather than assistant bubbles, and an empty transcript response never clears messages that have not been persisted yet.
- **Programs** — an always-visible detail header carries the program status pill, the waiting indicator, and the Advance/Cancel actions above the Overview, Tasks, and Artifacts tabs, so actions stay reachable from every tab. A failed advance or cancel keeps the Program selected and shows the error. A ticket program's Overview also shows its **board** (`GET /admin/programs/{id}/board`): columns for waiting on blockers, ready, coding, in review, waiting for you, done (and stopped), each ticket's open Jira blockers as chips, the ticket's timeline when opened (with **All attempts** listing earlier runs of the same ticket, their outcome and timeline), and "where the time went" across coding, CI, code review, QA, waiting for merge and waiting for a decision.
- **Memory** (`#/memory`, `#/memory/<note id>`; `GET /admin/knowledge/notes?q=&scope=&project_id=&status=&kind=`, `GET /admin/knowledge/notes/<id>`) — every knowledge note you can read, org and project, in one list. There is no graph view.
  - **Search:** the box uses hybrid search (full-text and embeddings, fused with reciprocal rank fusion). When embeddings are unavailable the page says results are full-text only. With no search text the list is newest first.
  - **Filters:** scope (org or project), project, status (proposed, active, retired, rejected) and kind (avoid, howto).
  - **Each row:** title, the start of the body, kind, scope and project, status, a **Drafted from a run** tag for notes the failure drafter wrote, how many runs used it and when it changed.
  - **Detail:** the full text, why, applies_to, evidence (with **Drafted from** the run, PR and tasks it came from), who proposed and approved it, and its version history.
  - **Actions** follow the rules in [knowledge-notes.md](knowledge-notes.md): approve or reject a proposal, edit or archive (retire) an active note. Org notes and exceptions need an admin; project notes an admin or a manager of the owning team. Everyone with the console's view permission reads active and retired notes; a proposal is listed only for people who could approve it (as in the Inbox). Edits are compare-and-set; a 409 reloads the note.
- **System** — Health, Cron, Skills, MCP, and Settings tabs; Health starts with the **Coding** card (pause or resume all coding, and every paused program and ticket; see "Pausing and resuming" below), then maps backend `ok`, `degraded`, and `unavailable` statuses directly and refreshes every 30 seconds. Skills (`#/system/skills`) is a read catalog plus attach handoff; see [skills-catalog.md](skills-catalog.md). MCP (`#/system/mcp`) overlays HTTP or catalog servers onto YAML bootstrap; see [mcp-settings.md](mcp-settings.md). Settings (`#/system/settings`) edits tenant Jira defaults, identity maps, and Slack routing overlays; see [system-settings.md](system-settings.md).
  - **Projects** (`#/system/projects/<id>`): each project's page starts with a **Setup checklist** (`GET /admin/projects/<id>/checklist`, read access like the project itself) that checks, live, what a new project needs. Each item is **Ready**, **Warning** or **Failing** with a one-line explanation and, when not ready, how to fix it and an **Open** link to the console page where it is fixed. The header shows "N of 8 ready"; **Re-check** runs it again. The items:
    1. **Jira project allowed:** the project has a Jira project key and it is in System Settings → Jira defaults → Allowed projects (`program_defaults.jira_filing.allowed_projects`; no allowlist allows every project).
    2. **Jira reachable:** the Jira service account can read the project (`GET /rest/api/3/project/<KEY>`).
    3. **Repositories linked and reachable:** at least one repository is linked; for each, the GitHub App is installed and can read it, and its base branch exists. A repository the App is not installed on but the fallback token reads is a warning.
    4. **Repositories allowed:** each repository is inside the tenant GitHub org when one is set (linked repositories already pass the repo allowlist).
    5. **Branch protection requires harness checks:** each base branch is protected and requires `harness/code-review` and `harness/security-scan`, plus `harness/independent-review` while independent review is on (the same check the delivery flow warns with; see [github-branch-protection.md](github-branch-protection.md)).
    6. **CI on pull requests:** a GitHub Actions workflow runs on pull requests into each base branch (a warning: without it planning adds an "add CI" work order first).
    7. **Approvers mapped to GitHub and Jira:** System Settings → Identity has GitHub logins, including one for you (the person viewing); a missing Jira account mapping is a warning when the project has a Jira key.
    8. **Project settings:** revisions (`revision_autonomy`), parallel delivery (`max_parallel_tickets`, 1 to 8) and BDD mode (`bdd_mode`) hold valid values.

    Checks run side by side with a 10 second limit in all; a check that errors or runs out of time shows "Could not check: …" as a warning and the others still report.

## Pausing and resuming

Pause holds the next coding run of a ticket, a ticket queue, a program or everything; steps already running finish. The full behaviour is in "Pausing and resuming" in [governed-delivery-flow.md](governed-delivery-flow.md).

- **Ticket:** **Pause** (with the ticket key, e.g. **Pause PROJ-7**) on its Live card or on the ticket opened on a program board, with an optional reason. A paused card shows who paused it and when and the reason, and **Resume PROJ-7**. A held step reads **Paused (revision waiting)** (or first coding run, branch refresh, retry waiting). A ticket covered by its program's pause shows that pause; resume it on the program.
- **Program:** **Pause this program** on its board (program page, Overview). The board shows the pause and **Resume this program**; held tickets sit in the **Paused** column.
- **Everything:** System → Health starts with a **Coding** card: **Pause all coding** / **Resume all coding** for admins, and a list of every paused program and ticket with who paused it, when, what it holds and a Resume link. Non-admins see the state but not the button. Live shows a banner while everything is paused.
- **Inbox:** a **Paused** filter lists each pause you can resume (global for admins; programs and tickets you can approve), who paused it, when, the reason, the held steps, and **Resume**.
- **API:** `GET /admin/pause` (view; the pauses and held steps of programs you can read), `POST /admin/pause` and `POST /admin/resume` with `{"scope": "ticket" | "program" | "global", "workflow_id" | "program_id", "reason"}`. Ticket and program need `approve_gate` and approve access to the program; global needs `edit_config`. Each call is audited (`coding_paused`, `coding_resumed`) and returns `status` (`paused`, `already_paused`, `resumed`, `not_paused`) and a one-line `message`.
- **Chat:** `/pause <ticket> [reason]`, `/resume <ticket>`, `/pause program`, `/resume program`, and for admins `/pause all` and `/resume all`, in a program's conversation. The reply confirms what changed.

### Accessibility notes

- Tabs expose stable ids with `aria-controls`, matching `role="tabpanel"` regions use `aria-labelledby`, and ArrowLeft/ArrowRight move both selection and DOM focus.
- Focus rings come from the Astryx neutral theme, and every button, link, and field still shows a visible `:focus-visible` outline on light surfaces.
- Long list rows still rely on the native `title` attribute for their truncated full text. Native tooltips are not keyboard- or touch-accessible and cannot be styled; the full value is always reachable through the detail pane, so this is accepted rather than replaced with a custom tooltip component.

## Session transcript tenancy

`GET /admin/sessions/{id}/messages` is scoped to the authenticated `tenant_id` in both the ASGI and stdlib gateway paths. A session belonging to another tenant returns `404 not found` — the same response as an unknown session — so the endpoint cannot be used to probe for session existence across tenants.

## Chat contract

The web console posts authenticated Chat messages to `POST /session/message` with:

```json
{
  "channel": "web",
  "source": "web",
  "text": "Report system status",
  "thread_id": "web:<binding>",
  "binding_key": "web:<binding>"
}
```

The response must include `session_id` and either displayable `output.summary` content or an explicit `error`. The persisted transcript is read from `GET /admin/sessions/{session_id}/messages`, where the user turn is expected as `content` or `text`. The smoke script validates this round trip without printing the bearer token or full model response.

## Local verification

```bash
cd admin-ui
npm test
npm run lint
npm run build
cd ..
PYTHONPATH=runtime .venv311/bin/pytest \
  tests/runtime/test_contract.py \
  tests/runtime/test_admin_inbox_bff.py \
  tests/runtime/test_cron_store.py \
  tests/runtime/test_auth_origin.py \
  tests/runtime/test_rate_limit.py -q
```

Smoke against a running gateway:

```bash
export GATEWAY_TOKEN=dev-token
export GATEWAY_URL=http://127.0.0.1:18789
export ADMIN_UI_ORIGIN=http://127.0.0.1:8080
./scripts/smoke/admin-console-smoke.sh
```
