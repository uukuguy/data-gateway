# Live Session Checkpoint

- Updated: 2026-12-17 18:52 CST
- Git state: `main` at HEAD (commit `[84a50f8]` + release/status docs update) synced with `origin/main`, clean working tree
- Dual deployments active:
  - 66 sanqu-trial (`192.168.72.66:18007` MCP / `18793` workbench): `1.1.0-20261217-sanqu-trial-r4` (`source_sha256=86cc402cd403ebda74ce599390dc90d81228341c0f0ee556ce799be869b5bece`, `source_revision=475e6ce909b1`, image `sha256:c0e236d8f624e14dd90c211542302da33af2724ef8b2096d44aa3f6173c8dd0d`, **40 tools**, `metric_defaults` v7 / 34 entries, `readOnlyHint=True` & `idempotentHint=True` on `analyze_national_measurement_series` / `prepare_national_measurement_query` / `sample_national_measurement_windows`, conflict hint cleaned + `same_table_alternatives`)
  - Local integration (`127.0.0.1:18001` MCP / `18787` workbench): `20261217-national-align-opt` (`source_sha256=7d0b66a369b102f4ca4dfe6e8e605c8500f77a946b2b897ecc8a06f3e5436029`, `source_revision=475e6ce909b1`, 91 tools, `national.national_measurement_data` single-tool revision migrated to `81d54fb61e30e4dda744157bb4e3c1ecbf17678968cbd191a1698ca6845a7a1`, `18021` & `18023` healthy)
- Verification summary:
  - Offline gates on 2.3/2.4: `make test-fast` (`671` + `137` + `11` + `47` + `95`), `make test-bus-access` (`13`), `make test-wheel` (`3` dists), `make offline-check` (`224` tests, `remote_network_attempts=0`) all passed
  - Live `66:18007` & local `18001`/`18787`/`18021`/`18023` HTTP + authenticated MCP checks all passed (40 tools, `search_national_directory` & `discover_national_measurements` `51032001` no wide-table hint + `same_table_alternatives`, `analyze_national_measurement_series` 27.1ms / 0 source calls)
- Next step: None open in `data-gateway`; ready for Capstone re-test against `192.168.72.66:18007` (`1.1.0-20261217-sanqu-trial-r4`).
