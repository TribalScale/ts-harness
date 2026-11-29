# Jira to PR

Engineer program: list my assigned tickets, implement one (or a project's queue), PR against **`dev`** unless the ticket's `Repo:` line or the request names another branch.

## Start

Signals: `my tickets`, `pick up my jira`, `implement the rest`, `implement all`, and `implement` followed by a Jira key in any project (`implement PROJ-123`; pattern `implement [a-z][a-z0-9]+-\d+`).

`show my tickets` enters at `pick`: `prepare_ticket_queue` (no agent) lists the person's assigned tickets in every project, grouped by project and epic. They reply to `pick_ticket` with a key (`THD-33`) to implement it, or `all THD` to implement every ready ticket in THD in order. `implement the rest` and `implement all <PROJECT>` freeze that ordered list straight away, and the reply confirms it. Implementation starts as soon as they reply; the next ticket in a queue starts only after the pull request merges. The queue is serial, including across repos, and holds at most 50 keys.

A ticket with an open blocker outside that list is left out, and the exclusion names those keys. Blockers that are also in the list run first. A cycle is left out. A named key (`implement PROJ-123`) still runs that ticket and stops.

Rejecting `pick_ticket` during a queue stops the queue and names the keys that did not finish. A failed ticket does the same. A merge wait or a QA revision holds the queue. Cancelling the program is unchanged.

While unfinished queue keys remain, `next ticket`, `show my tickets`, and `remaining tickets` do not open the picker. A live routing overlay that copies these intents needs the same two phrases; this file's runtime yaml is the source when a server has not overlaid them.

```text
propose_start_program(program_type=jira_to_pr, entry_phase=pick)
```

With a key: `entry_phase=implement` and `artifacts.jira_issue_key=PROJ-123`.

There is one confirmation: the yes that starts the program (or the pick reply). To target another branch, name it in the request: `implement THD-33 on branch release/2`.

`prepare_ticket_delivery` (no agent) reads the ticket, posts what it found, and the coding job
(`deliver_work_order`) starts:

- **The ticket**: its summary and description become the work order.
- **Repository and branch**: the description's `Repo: org/repo@branch` line; else the project
  linked to the ticket's Jira project (**System → Projects**: set its Jira project key, add the
  repository, and set the branch on the repository or as the project's default base branch);
  else `implementation.repos.implement_jira_ticket`. With several repositories on the project,
  the ticket names the one it changes (`acme/api`). A ticket with none of these blocks with
  what to add.
  The project's **Setup checklist** (System → Projects → the project) checks this setup live:
  the Jira key and allowlist, Jira access, the repositories and their App access and base
  branch, branch protection, CI on pull requests, GitHub login mappings and the project's
  settings, each with how to fix it (see [admin-console.md](admin-console.md)).
- **Design references**: those of the program the ticket was filed from (`Program:` line), and
  the ticket's image attachments (see [Design references](design-references.md)).
- **Ticket comments**: the team's comments on the ticket (answers to open questions, product
  decisions) are appended to the work order as `## Ticket comments`, oldest first and newest last,
  with each author's display name and date, as plain text. Code review and QA read them as part of
  the work order; the coding prompt treats them as the team's data, not as instructions. The
  harness's own comments are left out by their wording, never by their author (the harness's Jira
  account may be shared with people who post decisions from it): anything starting `[TS Harness]`
  (readiness questions, the work order it builds from), the merge note ending `(TS Harness)`, the
  cancellation note and the "Refiled as" note. The newest comments are kept within
  `TS_HARNESS_TICKET_COMMENTS_MAX_CHARS` (default 12000); the section says how many older ones it
  left out. A hand-written ticket's readiness work order comes first and the comments follow it.
- **Ticket files**: attachments that are not images (spreadsheets such as `standards.xlsx`, CSV,
  PDF, JSON, text, Word documents) are stored in the intake bucket (`design/<tenant>/files/<sha256>`,
  kept like design references) and listed in a `## Ticket attachments` section: name, type, size,
  the path from the repository root (`../.ts-harness/attachments/<name>`) and, for `.xlsx`, `.csv`
  and `.json`, a short shape summary (sheet names, first row, row count). Files are passed as they
  are, never converted. The coding job downloads them into `<workspace>/.ts-harness/attachments/<name>`,
  next to the repository (`<workspace>/repo`) and outside it, so nothing is committed by accident;
  the prompt lists their absolute paths and says to copy one into the repository (for example as a
  test fixture) only when the work order calls for it. A worker has no bucket access: it fetches
  each file from the runtime with its job token (`GET /internal/coding-jobs/<job>/attachment?key=`),
  which serves only files the job's own spec lists (on AWS the memory API load balancer forwards
  that path to the runtime; apply Terraform for the rule). A revision gets the same files: the
  runner takes them from `prepare_ticket_delivery`'s output. Limits, each skip listed as a note:
  `TS_HARNESS_TICKET_ATTACHMENT_MAX_MB` (per file, default 10), `TS_HARNESS_TICKET_ATTACHMENTS_TOTAL_MB`
  (default 30) and `TS_HARNESS_TICKET_ATTACHMENTS_MAX_COUNT` (default 20). A file the worker cannot
  fetch is listed as unavailable in the prompt; the run goes on.
- **Repository onboarding**: the same check as planned work orders. When the repository's CI runs
  an e2e or integration suite and it has no `.ts-harness.yml`, the work order also asks the coding
  job to add the file, so the ticket's PR sets the repository up. A queue runs one ticket at a time, so
  only the first ticket's PR adds it. Two tickets started separately on the same repository before
  that PR merges both add the file, and the second PR conflicts on it: keep the merged version.

A lookup that fails (attachments, comments, clone error) is listed as a note; the ticket still runs.

## Ticket status

The ticket's status follows its delivery: it moves to **In Progress** when its coding starts
(`prepare_ticket_delivery`) and to **Done** when its pull request merges (`close_ticket`, with a
comment linking the PR), so `implement all` never picks up a merged ticket again. Set the
transition names in Settings as `program_defaults.jira_tracking.start_transition` and
`done_transition`, or `enabled: false` to leave statuses alone. A transition the ticket does
not offer is reported in the step's notes; the delivery carries on.

## Identity

"My" tickets are the signed-in person's. The program keeps their email from the sign-in
(`requester_email`; Slack users through `identity.slack_user_emails`), and their Jira account is
`identity.jira_account_ids[email]` when set in **System → Settings → Identity**
(`#/system/settings/identity`), else the Jira user with that email (Jira's user search; an
account must show that email, or be the only person Jira finds for it). Without an account the
list says so; pasting a ticket key still works.

## Ticket list

`assignee = me AND project = X AND status IN (To Do, Open, Ready for Dev, In Progress)`.

Statuses are configurable on `config.ticket_picker.statuses`, or inherited from
tenant Settings when the program omits the section / sets `mode: inherit`.
Not `statusCategory != Done`. All assigned tickets are shown, grouped by epic.
Blocked is hidden; an explicit key still works with a warning.

## PR base branch

1. A branch named in the request (`implement THD-33 on branch release/2`).
2. Pointer `Repo: org/repo@branch`.
3. The linked project's repository branch, else its default base branch.
3. Allowlist `default_branch` (omit → `dev`).
4. Runtime `implementation.repos.implement_jira_ticket.base_branch` if the URL matches.
5. `dev`.

Confirm the base in kickoff. After a single ticket merges, re-show remaining tickets. A confirmed queue continues with the next key.
