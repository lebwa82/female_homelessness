# DDS metric calculation and LLM evaluation checks

> **For agentic workers:** Use superpowers:executing-plans for the calculation checks; the independent evaluation data author owns only evaluation_questions.json and EVALUATION.md.

**Goal:** Add reproducible calculation tests and held-out Russian evaluation questions for the existing DDS definitions.

**Architecture:** Execute the checked-in, named examples.sql statements against synthetic rows in a disposable local PostgreSQL database. Derive expected numbers by hand. Keep evaluation questions and their semantic rubric separate from model prompts; do not add a Text-to-SQL service or call an LLM.

**Tech Stack:** Existing Python 3.14, pytest, pytest-asyncio, asyncpg and local PostgreSQL.

**Spec:** User request in this chat: add the metric calculation tests and LLM question set described in the DDS review.

## Global Constraints

- No production/database/bot behavior changes, customer data, credentials or paid model calls.
- Preserve existing metric definitions, unknown actual_help/certificate_stock, NULL semantics and account separation.
- Test actual PostgreSQL statements, including Moscow dates, filtering and join multiplicity; do not port calculations to Python or SQLite.
- Existing database fixture confines mutations to random databases on explicit loopback PostgreSQL.

## Review Focus

- A UTC timestamp just before/after 21:00 belongs to different Moscow dates.
- Deleted and unknown-date rows must not inflate dated metrics; coverage must retain unknown dates.
- is_test NULL must be excluded along with TRUE; unknown certificate kinds/statuses remain groups.
- Multiple messages/requests/tags must not inflate counts or blend accounts.
- Evaluation-only questions must describe clarification/unavailability and cannot imply an executed LLM benchmark.

## Task 1: Calculation regression tests

- [x] Add a synthetic fixture and tests of all existing example results, plus empty-input behavior and session-timezone independence.
- [x] Observe missing named-query failure, add stable comment identifiers to examples.sql, then run tests on real local PostgreSQL.
- [x] Demonstrate that removing a critical filter or changing time grouping makes a calculation test fail; restore source immediately.

## Task 2: Held-out questions and documentation

- [x] Add 23 Russian question cases with query/clarify/unavailable/refuse expectations and review criteria.
- [x] Validate referenced metrics/query IDs and disabled-metric decisions against the checked-in contracts.
- [x] Document commands, local PostgreSQL prerequisites, skips and the distinction between fixture tests and actual model accuracy.

## Task 3: Verification and delivery

- [x] Run DDS checks with real local PostgreSQL, relevant lint, then the full project suite; report any unrelated failures/skips.
- [x] Review the final change independently, address material findings, commit and publish within project Git authorization.
- [x] Stop and remove the disposable PostgreSQL cluster after verification.

## Verification results — 2026-12-10

- DDS: 115 passed on disposable PostgreSQL 14; 30 new checks.
- Nine deliberate SQL/formula mutations rejected, original files restored.
- Changed Python files: Ruff passed; diff whitespace check passed.
- Full suite: 2933 passed, 70 skipped, 20 failed. The same 20 failure names reproduced on unchanged main 2fd8dfd (20 failed, 41 passed in the affected modules).
- Eighteen failures use a Compose flag unsupported by the installed version (`--no-env-resolution`); two concern existing deployment-volume and telemetry assertions. No DDS failures remain.
- No LLM inference or production changes. Temporary local PostgreSQL stopped and its data directory removed.

### Review fixes

- Added nonempty diagnostic references for all five ad-hoc SQL questions, including exact seven-day and negative-duration controls.
- Aligned ordinary certificate/queue category values with the loader enums; NULL and invalid-rating rows remain deliberate negative controls.
- Made both created_at and updated_at relative for all messages in the existing incremental-test fixture.

### Existing full-suite failures

- `tests/test_chatwoot_deploy_files.py::test_agent_bot_uses_chatwoot_database_without_a_persistent_volume`
- `tests/test_chatwoot_ingress_timing.py::test_sender_telemetry_has_honest_boundaries_and_never_logs_content_or_errors`
- `tests/test_chatwoot_managed_compose.py::test_default_compose_keeps_local_postgres`
- `tests/test_chatwoot_managed_compose.py::test_managed_compose_removes_local_postgres_and_shares_database`
- `tests/test_chatwoot_managed_compose.py::test_managed_compose_fails_closed_when_database_host_is_missing`
- `tests/test_chatwoot_managed_compose.py::test_prompt_storage_is_shared_persistent_and_backend_read_only`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_ip_https_publishes_only_tls_proxy_and_preserves_internal_services`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_ip_https_requires_current_ip_and_automates_public_certificates`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_domain_https_exposes_only_chatwoot`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_vk_callback_only_shares_caddy_network[vk.example.test-sites]`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_vk_callback_only_shares_caddy_network[chatwoot.example.test-routes]`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_mounts_ca_and_does_not_enable_telegram`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_telegram_is_explicit_and_uses_minimal_credentials`
- `tests/test_chatwoot_managed_compose.py::test_http_local_publishes_only_loopback_and_keeps_database_tls`
- `tests/test_chatwoot_managed_compose.py::test_timeweb_certificate_admin_reuses_existing_telegram_proxy`
- `tests/test_internal_tls.py::test_compose_tls_is_explicit_verified_and_does_not_publish_internal_ports[False-False-False-False]`
- `tests/test_internal_tls.py::test_compose_tls_is_explicit_verified_and_does_not_publish_internal_ports[True-False-False-False]`
- `tests/test_internal_tls.py::test_compose_tls_is_explicit_verified_and_does_not_publish_internal_ports[True-True-False-False]`
- `tests/test_internal_tls.py::test_compose_tls_is_explicit_verified_and_does_not_publish_internal_ports[True-True-True-False]`
- `tests/test_internal_tls.py::test_compose_tls_is_explicit_verified_and_does_not_publish_internal_ports[True-True-False-True]`
