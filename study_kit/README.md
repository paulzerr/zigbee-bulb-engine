# Zigbee Sleep Study Kit (Self-Contained)

This folder contains a standalone provisioning + runtime toolkit for the deployment workflow in `zigbee_sleep_study_deployment_plan.md`.

## Glossary
This glossary explains the main concepts used in this README in plain language. If a step feels unclear, check the terms here first.

- **Zigbee network**: The private “group” that Zigbee devices belong to so they can trust and talk to each other. In this project, bulbs must join one shared study network so any approved study laptop/dongle can control them.
- **Coordinator**: The main Zigbee controller device for a network. In this study, the USB dongle acts as the coordinator; if its identity changes, bulbs may stop accepting commands.
- **Dongle (CC2652P / ZBDongle-P)**: The USB hardware plugged into the laptop that provides Zigbee radio communication. The laptop software sends commands through this dongle to reach the bulb.
- **Golden coordinator**: The one “master” dongle used in the lab to create the official study network and pair all bulbs. We later copy this master state to all other dongles.
- **Cloned dongles**: Additional dongles restored from the golden backup so they behave like the same coordinator identity. This is what makes laptop+dongle+bulb combinations interchangeable without re-pairing.
- **Pairing / joining**: The process of adding a bulb to the Zigbee network so it becomes trusted. Pairing is a lab-only setup activity; participants should not do this at home.
- **Permit-join window**: A short time period when the coordinator allows new devices to join. We intentionally open this only during provisioning, not normal participant runtime.
- **Factory reset (bulb)**: A manufacturer-specific reset sequence that erases bulb network membership. This is usually done only when initially pairing in the lab or recovering a failed bulb.
- **`zigpy`**: The Python Zigbee stack used by this toolkit to manage devices and send commands.
- **`zigpy-znp`**: The radio driver layer used by `zigpy` for TI/CC2652-based dongles. Backup/restore tools in this package are used to clone coordinator state.
- **`zigpy.db`**: A local SQLite database file holding Zigbee-side state known by the app (devices, metadata, learned details). This file must be consistent across study laptops for reliable behavior.
- **`bulbs.json`**: The inventory file mapping physical labels (like `BULB-001`) to each bulb’s permanent Zigbee IEEE address. Runtime uses this to decide which known study bulb is reachable.
- **IEEE address**: A bulb’s long, globally unique Zigbee identity (similar to a hardware serial identity). Unlike short network addresses, IEEE is stable and is used for durable inventory tracking.
- **NWK address**: A short network address used internally for current communication. It can change over time, so we do not use it as the permanent identity in inventory files.
- **PAN ID**: Short identifier for a Zigbee network. Devices use it as part of deciding which network they belong to.
- **Extended PAN ID**: Long-form network identifier that further defines network identity. Together with other parameters, it helps ensure devices recognize the same network.
- **Network key**: The shared secret key Zigbee devices use to encrypt and trust network traffic. This is sensitive data and is why coordinator backups must be handled carefully.
- **Coordinator backup (`coordinator_backup.json`)**: Export of the golden coordinator’s critical Zigbee network/security state. Restoring this onto other dongles makes them equivalent from bulbs’ point of view.
- **Auto-form / allow auto-form**: Behavior where software silently creates a brand-new Zigbee network if none is found. We disable this during normal operation because it can accidentally fork the study into a different network.
- **Reachable bulb**: A known bulb that currently responds to live Zigbee probes. Participant runtime expects exactly one reachable study bulb; zero or multiple reachable bulbs are treated as operational errors.
- **Serial path (`/dev/serial/by-id/...`)**: Stable Linux device path for a plugged-in USB dongle. We prefer this over changing names like `/dev/ttyUSB0` to avoid selecting the wrong device after reboot/replug.
- **Interchangeability goal**: The study requirement that any study laptop + any study dongle + any study bulb should work together without re-pairing. The entire provisioning process exists to guarantee this behavior.
- **Why only one cloned coordinator active in lab tests**: Cloned dongles share one coordinator identity; running many at once nearby can cause conflicts and confusing behavior. During validation, keep only one active setup in range unless explicitly testing collisions.

## Folder Layout
This section is a map of the kit. If you are unsure where to look, use this first: `scripts/` contains the commands you run, `templates/` contains starter config files you copy and edit, and `requirements.txt` installs required software.

```text
zigbee_sleep_study_kit/
  requirements.txt
  templates/
    config.yaml.template
    bulbs.json.template
  scripts/
    _common.py
    _znp_tools.py
    list_serial_ports.py
    bootstrap_network.py
    pair_bulb.py
    list_paired_bulbs.py
    export_coordinator_backup.py
    restore_coordinator_backup.py
    validate_clone.py
    run_study.py
    build_deployment_package.py
    integrate_with_engine.py
```

## Setup
This prepares Python so the commands in this guide actually run. If setup is correct, later commands should run without “module not found” errors and produce the expected files.

```bash
cd zigbee_sleep_study_kit
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## Phase-by-Phase Usage
Treat this like a checklist that must be done in order. Each phase creates an artifact (for example `zigpy.db`, `bulbs.json`, or `coordinator_backup.json`) that the next phase depends on.

### 1) Identify dongle serial paths
Here you plug in a dongle and confirm the exact device path Linux assigned to it (usually under `/dev/serial/by-id/`). This avoids writing backup/restore data to the wrong USB device, which is a common source of provisioning mistakes.

```bash
python scripts/list_serial_ports.py
ls -l /dev/serial/by-id/
```

### 2) Bootstrap the golden coordinator database/network once
This creates the “golden” Zigbee network one time and stores its state in `golden/zigpy.db`. Think of this as the master network identity that every study dongle and laptop must copy so kits stay interchangeable.

```bash
python scripts/bootstrap_network.py \
  --serial-port auto \
  --database-path ~/zigbee_sleep_study/golden/zigpy.db \
  --allow-auto-form
```

After first setup, do **not** use `--allow-auto-form` in normal runtime.

### 3) Pair bulbs and build `bulbs.json`
In this step you join each physical bulb to the golden network and save its permanent radio ID (IEEE) with a human label like `BULB-001`. The result is `bulbs.json`, which the runtime uses to decide which bulb it is allowed to control.

```bash
python scripts/pair_bulb.py \
  --serial-port auto \
  --database-path ~/zigbee_sleep_study/golden/zigpy.db \
  --inventory-path ~/zigbee_sleep_study/golden/bulbs.json \
  --label BULB-001 \
  --permit-seconds 90
```

Repeat with `BULB-002` ... `BULB-020`.

List paired devices:

```bash
python scripts/list_paired_bulbs.py \
  --serial-port auto \
  --database-path ~/zigbee_sleep_study/golden/zigpy.db
```

### 4) Export coordinator backup
This exports the golden dongle’s network/security state into a file (`coordinator_backup.json`). That file is the “clone source” for all other dongles, so they behave like the same coordinator from the bulbs’ perspective.

Print available tool modules (version-specific):

```bash
python scripts/export_coordinator_backup.py --print-tools-only
```

Create backup:

```bash
python scripts/export_coordinator_backup.py \
  --serial-port auto \
  --backup-path ~/zigbee_sleep_study/golden/coordinator_backup.json
```

### 5) Restore backup onto each dongle
This writes the golden backup onto each study dongle, one at a time, to make all dongles equivalent. The quick validation command after each restore confirms the dongle can actually control a known bulb before you ship it.

```bash
python scripts/restore_coordinator_backup.py \
  --serial-port auto \
  --backup-path ~/zigbee_sleep_study/golden/coordinator_backup.json \
  --snapshot-dir ~/zigbee_sleep_study/restore_logs
```

Validate each restored dongle with one powered bulb:

```bash
python scripts/validate_clone.py \
  --serial-port auto \
  --database-path ~/zigbee_sleep_study/golden/zigpy.db \
  --inventory-path ~/zigbee_sleep_study/golden/bulbs.json
```

Optional visual test (blink the selected bulb 3 times):

```bash
# Edit parameters at the top of scripts/blink_test.py first, then run:
python scripts/blink_test.py
```

### 6) Runtime app on participant laptops
This is the command participants run at home after plugging in the dongle and powering the bulb. It loads `zigpy.db` and `bulbs.json`, checks which study bulbs are reachable, and only proceeds when exactly one bulb is detected to prevent controlling the wrong device.

Copy `templates/config.yaml.template` to `config.yaml` and update paths.

Run:

```bash
python scripts/run_study.py --config /home/participant/study_app/config.yaml
```

The runtime behavior is:
- resolve dongle serial path
- open `zigpy.db`
- load `bulbs.json`
- probe all known bulbs
- require exactly one reachable bulb
- run configured `study.schedule`
- log to `study.log_dir`

### 7) Build deployment package directory
This bundles the required files into one deployable folder for laptop imaging or manual copy. It reduces “missing file” issues by ensuring `run_study.py`, config, database, inventory, and requirements are shipped together.

```bash
python scripts/build_deployment_package.py \
  --source-dir ~/zigbee_sleep_study/deployment_artifacts \
  --output-dir ~/zigbee_sleep_study/deployment_package \
  --run-script ./scripts/run_study.py
```

### 8) Integrate provisioned artifacts into `bulb_engine` (re-path for direct use)
After provisioning is complete, copy the runtime artifacts into engine-local paths so normal engine examples and scripts can use them directly, while also preserving a copy of the study kit under the engine for future re-provisioning.

```bash
python scripts/integrate_with_engine.py \
  --artifacts-dir ~/zigbee_sleep_study/golden
```

This command writes/copies:
- `bulb_engine/runtime_assets/zigpy.db`
- `bulb_engine/runtime_assets/bulbs.json`
- optional `bulb_engine/runtime_assets/coordinator_backup.json`
- `bulb_engine/runtime_assets/config.engine.yaml` (paths re-pointed to `runtime_assets`)
- `bulb_engine/study_kit/` (copy of this toolkit for future repeats)

If you only want artifact copy + re-pathing and do not want to copy the toolkit snapshot:

```bash
python scripts/integrate_with_engine.py \
  --artifacts-dir ~/zigbee_sleep_study/golden \
  --skip-study-kit-copy
```

## Notes
These are practical safety rules that keep the study stable after provisioning. Most field failures come from breaking one of these rules (for example accidentally allowing auto-form, or powering multiple cloned coordinators together during lab tests).

- For normal participant operation: keep `allow_auto_form: false` and `permit_join_on_startup: false`.
- Do not run multiple cloned coordinators in the same RF area during lab tests.
- Backup/restore wrappers auto-detect `zigpy_znp.tools` modules, but support explicit override with `--tool-module`.
