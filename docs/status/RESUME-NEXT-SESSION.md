# Next-Session Handoff

> Updated: 2026-12-20 17:50 end of session.

## TL;DR

- Completed Stages 1–4 across `192.168.72.66:18007/18793` (`r32` online upgrade + Stage 3 blind verification on 12 original National Dispatch Atlas cases) and local `127.0.0.1:18001/18787` (`r33` offline replay expansion + 14-workflow verification).
- Local `main` has 5 committed, unpushed commits (`7643e1a`..`5eaeabe`); 1 untracked file remains in the working tree (`docs/design/2026-12-20-capstone-data-gateway-formal-verification-design.docx`, 2.6M).
- Immediate next action: address the Stage 3 client-side stop-budget gaps exposed by Cases `19` and `22` (missing-data / ambiguous-scope retry loops) in `capstone`, and decide whether to commit or archive the untracked formal-verification `.docx`.

## Where things stand

- **Remote intranet (`192.168.72.66`)**:
  - `data-gateway-sanqu-trial-18007` (`18007/18793`): runs `data-gateway:1.1.0-20261220-atlas-progressive-r32-incremental-amd64` (`healthy`); `validate_national_atlas --live-feedback` passed `17/17`, `0 unit_unknown`, `/health` 200.
  - `capstone-dky3-dev-5176` (`5176`): all 4 containers run `333316b6c` (`healthy`), `selected_id='dky3-trial'`, `dossier_items=202`.
  - Stage 3 blind test (12 isolated `personal-admin` runs against `66:18007` `r32`): `10/12` completed in Chinese with `0 unit_unknown` across all 12 runs (`24` warm: `5` main reqs / `5` gw calls / `47.8s`; `18`: `276→27` main / `1770→34` gw / `159.9s`; `16`: `91→14` main / `59→21` gw; `25`: `22→8`; `26`: `25→6`; `20`: `10→8`; `01`: `21/12`; `07`: `4/3`; `09`: `33/60`; `12`: `19/17`). Cases `19` and `22` hit the `240s` cap and were cancelled due to retry loops on missing wind / ambiguous renewable scope. Cases `11` (attachment-bound), `15` (prior-turn context), and `13` (digest absent in `store` `send_auto`) remain explicitly excluded from standalone runs.
  - Disk on `66`: `/data` has `28G` free (`97%`); `/data/bak` has `439G` free (`59%`). Existing `18001/18787`, `18005`, `national-bus-sdk-bridge`, `stable`, and `canary` remain untouched and healthy.
- **Local offline integration (`127.0.0.1:18001/18787`)**:
  - Runs `runtime/integration/releases/20261220-atlas-offline-r33` (`43` pure-national-bus tools, `/health` 200).
  - `runtime/atlas-replay/` expanded from live `66:18007` to `1,356` window rows (`1,186` tasks, `1,071` dedup windows), `8` measurement methods, `124` objects, `42` metrics, `1,353,751` samples, `1,371,809` directory records, and `1,380` structured queries / `250,214` facts. Previous 2026-12-19 snapshot is backed up in `runtime/atlas-replay/backup-20261219/`; `2026-12-01.json` and `.sha256` remain untouched.
  - All offline gates passed: `387 passed, 19 subtests passed` (`pytest`), `check_private_national_atlas --local-integration`, `ask_private_national_grid --local-integration` (`aligned=1440`, `MW`), `replay_national_grid_day --check`, and `14/14` workflows in `scripts/check_local_offline_atlas_instructions.py` (`source_requests=0`).
- **Git & managed-project state**:
  - Branch `main` is 5 commits ahead of `origin/main` (not pushed).
  - Working tree: clean for tracked files; 1 untracked file `docs/design/2026-12-20-capstone-data-gateway-formal-verification-design.docx`.
  - Managed route (`docs/WORKLIST.md`): `P07` and `P10` remain `active` (not closed).

## What this session delivered

- `7643e1a`: Progressive instance cognition contracts (P0–P2: `instance-profile/v1`, `directory-facts/v1`, `provenance.semantic_notes`, `slice_proposals`) and national-bus industry default units (`grid_industry_default`), `445 passed, 22 subtests passed`.
- `644c270`: `66:18007/18793` upgrade to `r32` and full online acceptance (`docs/releases/2026-12-05-sanqu-trial-18007.md`, `docs/status/CURRENT-STATE.md`).
- `c689fb1`: Live-sourced local offline SQLite snapshot expansion and `r32` offline verification (`docs/validation/2026-12-19-grid-replay.md`).
- `84916c5`: Offline replay fixes (`DirectoryCatalog.allow_empty_index` in `directory_catalog.py`, internal cache delegation in `private_replay.py`), unit tests (`tests/test_private_national_atlas.py`), 14-workflow verifier (`scripts/check_local_offline_atlas_instructions.py`), and local `18001` switch to `20261220-atlas-offline-r33`.
- `5eaeabe`: Stage 3 blind verification of 12 original Atlas cases on `66:18007` `r32` + `capstone-dky3-dev-5176` (`docs/validation/2026-12-18-atlas-instruction-review.md`).

## Next steps (immediate, action-level)

1. Decide on untracked `docs/design/2026-12-20-capstone-data-gateway-formal-verification-design.docx` (commit to `main` or move outside workspace) and push `main` when ready.
2. In `capstone`, add early-stop guardrails for missing measurement coverage and ambiguous metric scopes (Cases `19` and `22`), reduce `read_national_result` pagination loops (Case `09`), and tighten model filter/schema validation hints (Cases `12`, `16`, `18`).
3. Keep using local `127.0.0.1:18001` (`r33`) for offline formal-verification design and regression; run `.venv/bin/python -m scripts.check_local_offline_atlas_instructions` after any provider or snapshot change.
4. Optional: run `CURRENT-STATE.md` structural update (`/project-state update`) to refresh local `18001` release label from `r32` to `r33`.

## Don't go down these paths again (ruled out)

- Do not mix SQLite (`grid-default` / `epri-catalog` / `epri-query`) and `epri-national-dispatch-bus` in the same gateway instance or client session.
- Do not emit `unit_unknown` / `unit=None` on national-bus metrics or fall back to SQLite for national-bus unit metadata.
- After replacing `runtime/atlas-replay/*.sqlite3`, do not rely on `instance_config.reload_config` when config JSON is unchanged (`status="unchanged"`): restart `127.0.0.1:18001` cleanly so the running process drops the unlinked SQLite inode.
- When calling `capstone-dky3-dev-5176` API, do not use v1 thread commands (`expected_event_seq` / `send_auto`); use `Capstone-Thread-Version: 2` with `capstone-command/2` (`send_message` / `cancel_work`).
- Do not write backups to `/data` on `66` (97% full); store backups under `/data/bak/data-gateway/sanqu-trial-18007/`.

## Ready-to-paste commands / configs

```bash
# 1. Local 18001 (r33) 14-workflow offline Atlas instruction check
.venv/bin/python -m scripts.check_local_offline_atlas_instructions

# 2. Local 18001 standard offline Atlas checks
.venv/bin/python -m scripts.check_private_national_atlas --local-integration
.venv/bin/python -m scripts.ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt

# 3. Remote 66:18007 online 17/17 + live feedback check (when intranet is up)
.venv/bin/python -m scripts.validate_national_atlas --connection runtime/connections/sanqu-trial-18007.json --live-feedback
```
