# Scheduled public evidence refresh (private pilot)

The first unattended refresh is intentionally narrow. It checks one exact, public GLEIF legal-entity query for an international logistics operator. The schedule and query are committed in `data/public_refresh_plan.json`; arbitrary URLs, broad discovery queries, company files, and conversation text are not accepted. A result is snapshotted and **staged for human review**, never added to the reviewed graph automatically. The normal MCP review tools remain the approval boundary.

## Why GLEIF first

GLEIF's LEI reference data is [available without charge under CC0](https://www.gleif.org/en/meta/lei-data-terms-of-use), and its [official API](https://www.gleif.org/en/lei-data/gleif-api) supports legal-entity searches. A real exact-name query was checked against the live API on 2026-09-23 and returned one match; the committed plan uses a placeholder name. This tests source freshness, identity matching, snapshots and review without claiming that a registry entry qualifies a supplier or proves a logistics service.

UN Comtrade's [public preview API](https://uncomtrade.org/docs/un-comtrade-api/) is free to query but rate/record limited. Its [re-dissemination guidance](https://uncomtrade.org/docs/faqs-on-use-and-re-dissemination/) draws distinctions for for-profit applications and subscriptions. Therefore it remains a manual, explicitly invoked adapter in this release, **not** an unattended source or a promise that any future commercial redistribution is free. Before scheduling or distributing Comtrade-derived data, review its current terms for the exact intended use.

## Execution and boundaries

Run `python -m operations_brain.public_refresh` for a no-network dry run. Run with `--apply --max-queries 1` inside the trusted core only after the release gate; production also requires `OPERATIONS_BRAIN_EVIDENCE_MUTATION_ENABLED=true`. The plan is capped at ten entries and currently permits only GLEIF. Each run executes at most one scheduled query from the Windows task, with a 30-day per-query freshness interval, a 24-hour failure backoff, a ten-minute cross-process lease, a five-record query cap and the existing bounded transport/snapshot limits. Redirects from official-source URLs are rejected before they are followed.

The daily Windows task invokes the **released Docker container directly**; it does not execute a mutable repository script. If the computer, logged-in user or Docker Desktop is unavailable, Task Scheduler records a nonzero result and the next available run tries again. It cannot make a permanently offline personal computer highly available. Query attempts are audited in the evidence store. The optional manual wrapper `scripts/run_public_refresh.ps1` appends only status metadata to ignored `work/public-refresh-audit.jsonl`; it does not log raw source records, customer data or secrets.

This scheduled adapter refresh is separate from Claude's built-in Web Search. Claude may explicitly submit public citations and short supporting excerpts through the MCP research tool; this stores the supplied material for review but performs no web search or URL fetch on the server. Such candidates are marked `weak_signal` and do not enter the reviewed graph until a person promotes them. A model's statement that a source was public is not independent verification by the core.

1. Verify the released core passes its security and unit tests. Keep a pre-migration backup.
2. Inspect without changing the computer: `pwsh -NoProfile -File scripts/install_public_refresh_task.ps1 -WhatIf`.
3. Install once: `pwsh -NoProfile -File scripts/install_public_refresh_task.ps1`.
4. Inspect `Get-ScheduledTask -TaskName OperationsIntelligencePublicRefresh` and `Get-ScheduledTaskInfo -TaskName OperationsIntelligencePublicRefresh`. Use the manual wrapper when a local status log is wanted.
5. Review staged candidates through `list_staged_public_evidence`; compare the exact legal name, LEI, status, jurisdiction, source URL, snapshot and date. Promote only with an explanatory reviewer note, or reject. No scheduled process calls `promote`.

For a one-time verification, run `pwsh -NoProfile -File scripts/run_public_refresh.ps1` after the release; repeated calls within the 30-day window should report `fresh` and make no new source request. Avoid repeatedly testing the official API. To change the monitored entity, edit the plan, run tests/CI, release the new image and inspect the task; do not pass a chat-supplied URL or company dataset into the schedule.

This is **source-data refresh**, not automatic deployment of GitHub code changes, not a general web crawler, and not self-improving AI. Code releases still require the gated backup/build/smoke workflow. The reviewed graph changes only after a person makes a documented promotion decision.
