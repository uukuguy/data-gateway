# Live Session Checkpoint

- Updated: 2026-12-17 18:10 CST
- Git state: `main` at HEAD (commit `[6ceeaa7]` + release/status docs update) synced with `origin/main`, clean working tree
- Dual deployments active:
  - 66 sanqu-trial (`192.168.72.66:18007` MCP / `18793` workbench): `1.1.0-20261217-sanqu-trial-r3` (`source_sha256=70a968c5662b11442b9fd7818e82f6d915cff96b60fdf7125f8e75d9c07dc677`, `source_revision=fa875581dac6`, image `sha256:ae0f4534305e20558f725db9267ea68f7b324578ddb64b49ac2d3e0e5da93d79`, 39 tools, `metric_defaults` v7 / 34 entries, `readOnlyHint=True` on `prepare_national_measurement_query` & `sample_national_measurement_windows`, `points_limit=0`, `include_hourly_summary=False` default)
  - Local integration (`127.0.0.1:18001` MCP / `18787` workbench): `20261217-national-trim-opt` (`source_sha256=5fab6c5a602139c6833a09d91725034c9f423b372bea96b333116e010ba4b212`, `source_revision=fa875581dac6`, 91 tools, `national.national_measurement_data` single-tool revision migrated to `8127bf73bcd2af3c9442c6d6058fa0860c3596c362fb361ed775a140fdcf7d1c`, `18021` & `18023` healthy)
- Verification summary:
  - Offline gates on `6ceeaa7`: `make test-fast`, `make test-bus-access`, `make test-wheel`, `make offline-check` (224 tests, `remote_network_attempts=0`) all passed
  - Live `66:18007` & local `18001`/`18787`/`18021`/`18023` HTTP + authenticated MCP checks all passed
- Next step: None open in `data-gateway`; wait for Capstone-side re-test against `192.168.72.66:18007` (`1.1.0-20261217-sanqu-trial-r3`).
