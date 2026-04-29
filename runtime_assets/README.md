# bulb_engine runtime assets

This directory is for direct engine runtime artifacts copied from the provisioning flow:

- `zigpy.db`
- `bulbs.json`
- optional `coordinator_backup.json`
- generated `config.engine.yaml`
- `simple_engine_defaults.json` is stored in `bulb_engine/` (not here)

To populate these files after provisioning, run:

```bash
python zigbee_sleep_study_kit/scripts/integrate_with_engine.py \
  --artifacts-dir /path/to/provisioned_artifacts
```

All example scripts in `bulb_engine/examples/` default to `runtime_assets/zigpy.db`.
Override with `BULB_ENGINE_DB_PATH=/custom/zigpy.db` when needed.

`config.engine.yaml` uses local relative paths (`./zigpy.db`, `./bulbs.json`, `./logs`) and `run_study.py` resolves them relative to the config file location, so it is portable across machines.
