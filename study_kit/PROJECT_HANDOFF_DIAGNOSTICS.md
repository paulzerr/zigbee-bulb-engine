# Zigbee Sleep Study Project Handoff (Diagnostics + Current State)

## 1) Purpose of This Project
This project provisions Zigbee hardware for a sleep study so kits are interchangeable:
- any study laptop
- any study CC2652P dongle
- any study bulb

Goal: participant should plug in dongle, power bulb, run app, and control bulb **without pairing at home**.

The architecture depends on cloning one "golden" Zigbee network to all dongles and shipping the same host-side Zigbee state (`zigpy.db` + `bulbs.json`) to all laptops.

---

## 2) Repository + Key Paths
Project root:
- `/home/rainfern/ALL_PROJECTS/2026_zigbee`

Main deployment plan doc:
- `/home/rainfern/ALL_PROJECTS/2026_zigbee/zigbee_sleep_study_deployment_plan.md`

Self-contained toolkit folder (created for this workflow):
- `/home/rainfern/ALL_PROJECTS/2026_zigbee/zigbee_sleep_study_kit`

Toolkit scripts:
- `/home/rainfern/ALL_PROJECTS/2026_zigbee/zigbee_sleep_study_kit/scripts`

Golden runtime artifacts path used in testing:
- `~/zigbee_sleep_study/golden/zigpy.db`
- `~/zigbee_sleep_study/golden/bulbs.json`

Dongle path in this session:
- `/dev/serial/by-id/usb-ITead_Sonoff_Zigbee_3.0_USB_Dongle_Plus_28c72d0b568bef11a2a527ccef8776e9-if00-port0`

---

## 3) What the Toolkit Does
The toolkit in `zigbee_sleep_study_kit` is intended to cover all deployment phases:

- `bootstrap_network.py`
  - Opens/creates golden network DB on coordinator.
- `pair_bulb.py`
  - Opens permit-join and records bulb label->IEEE in `bulbs.json`.
- `export_coordinator_backup.py`
  - Exports coordinator backup from golden dongle (tool version aware).
- `restore_coordinator_backup.py`
  - Restores backup to other dongles.
- `validate_clone.py`
  - Quick one-bulb control validation.
- `run_study.py`
  - Participant runtime logic: find dongle, load DB+inventory, choose reachable bulb, run schedule.
- `blink_test.py`
  - Operator test script to blink chosen bulb (top-of-script parameters).
- `diag_bulb_link.py`
  - Deep diagnostics for one bulb’s live link state.

---

## 4) Important Script Changes Made During This Session

### 4.1 DB directory auto-create
Problem observed:
- `sqlite3.OperationalError: unable to open database file`
Cause:
- parent directory for `~/zigbee_sleep_study/golden/zigpy.db` did not exist.

Fix:
- `_common.py::build_zigpy_config()` now creates DB parent directory automatically.

### 4.2 Pairing script shutdown noise reduction
Problem observed:
- Post-success `CancelledError` tracebacks from OTA query handling during shutdown.

Fix:
- `pair_bulb.py` now performs a more graceful shutdown sequence with short grace wait and temporary log suppression during shutdown.

### 4.3 Known rejoin visibility
Problem observed:
- Script appeared to “hang” after reset/rejoin because known IEEE rejoins were ignored while waiting for a brand-new IEEE.

Fix:
- `pair_bulb.py` adds `--accept-known-rejoin`.
- Also logs when a known bulb rejoins but is being skipped (or accepted).

### 4.4 Blink test script model changed
User requested no CLI parameter style.

Fix:
- `blink_test.py` now uses top-of-file constants (no required CLI).
- Added route-recovery retries for `NWK_NO_ROUTE` behavior.

### 4.5 New deep diagnostic script
Created:
- `diag_bulb_link.py`

Purpose:
- Collect hard evidence (join/leave/message events, last_seen, read/write outcomes, status codes) for one target bulb.

---

## 5) What Was Observed in Real Runs

## 5.1 Pairing success observed
At least one pairing command succeeded and updated inventory with a valid IEEE.

Example result seen:
- Paired bulb IEEE recorded.
- `bulbs.json` updated.

## 5.2 Intermittent control failures observed afterward
Even with same dongle + same bulb + close physical distance, command failures occurred:
- `MAC_NO_ACK`
- sometimes later `NWK_NO_ROUTE`

These occurred in `blink_test.py` runs.

## 5.3 Deep diagnostic run output (critical)
`diag_bulb_link.py` for target IEEE `f0:d1:b8:be:24:0c:6c:b2` showed:

- `last_seen` very old (~3200s) and not updating.
- `join_events=[]`
- `leave_events=[]`
- `message_events_count=0`
- `lqi=None`, `rssi=None`
- Repeated ON/OFF command failures with `MAC_NO_ACK`, then `NWK_NO_ROUTE`.

Interpretation:
- Coordinator did not receive any live traffic from that IEEE during observation.
- DB contains a logical device record, but link was not live/reachable on-air.

---

## 6) Technical Interpretation (for New Agent)
Based on evidence, this is not a simple scripting bug at this stage.

Most defensible interpretation:
1. Host state (`zigpy.db`) has a known device entry (IEEE + NWK etc.).
2. During diagnostic window, coordinator received no fresh packets from that bulb.
3. Consequently unicast commands fail at MAC/routing layers.

The repeated `raw_device_initialized` / `device_initialized` events during attempts are local zigpy re-init behavior and do **not** prove successful live communication with bulb.

---

## 7) Current Known-Working vs Known-Failing

Known working:
- Toolkit script execution.
- Pairing flow can succeed and update inventory.
- Blink test works in some runs.

Known failing/intermittent:
- Subsequent control may fail with `MAC_NO_ACK`/`NWK_NO_ROUTE` for same bulb.
- Diagnostic evidence can show no live inbound traffic from target IEEE despite DB presence.

---

## 8) How to Reproduce Key Diagnostics

### 8.1 Run blink test (top-of-file params)
File:
- `/home/rainfern/ALL_PROJECTS/2026_zigbee/zigbee_sleep_study_kit/scripts/blink_test.py`

Run:
```bash
python /home/rainfern/ALL_PROJECTS/2026_zigbee/zigbee_sleep_study_kit/scripts/blink_test.py
```

### 8.2 Run deep link diagnostics
File:
- `/home/rainfern/ALL_PROJECTS/2026_zigbee/zigbee_sleep_study_kit/scripts/diag_bulb_link.py`

Run:
```bash
python /home/rainfern/ALL_PROJECTS/2026_zigbee/zigbee_sleep_study_kit/scripts/diag_bulb_link.py
```

---

## 9) Open Questions (Unresolved)
1. Why does bulb sometimes appear controllable and later become unreachable without explicit re-pairing?
2. Is the bulb rejoining silently without coordinator receiving announce in this stack/setup?
3. Is host-side NWK mapping becoming stale and not corrected without an explicit rejoin event?
4. Is there a firmware/stack-specific behavior with this LEDVANCE model and current zigpy/zigpy-znp versions?

---

## 10) Suggested Next Investigations for New Agent
1. Verify exact installed versions (`zigpy`, `zigpy-znp`, firmware build on dongle).
2. Add a passive event sniffer script to log all joins/announces from any IEEE during repeated bulb power cycles.
3. Add explicit ZDO address-discovery / refresh flow before command attempts.
4. Compare behavior against a second bulb model to isolate device-specific behavior.
5. Validate dongle firmware consistency with expected CC2652P coordinator firmware baseline.

---

## 11) Operational Notes
- During lab tests, keep only one cloned coordinator powered in RF range.
- Avoid participant runtime auto-form and join-permit behaviors.
- Treat `coordinator_backup.json`, `zigpy.db`, and inventory as controlled artifacts.

---

## 12) Bottom Line
This session produced reproducible evidence that:
- A bulb can exist in `zigpy.db` and still be practically unreachable (`MAC_NO_ACK`/`NWK_NO_ROUTE`) at runtime.
- The issue is observable and diagnosable with the included scripts.
- Further work should focus on live rejoin/address refresh behavior and stack/firmware-level consistency, not only app-layer command logic.
