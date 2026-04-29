import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from bulb_engine import BulbEngineUserError, bulb_engine

try:
    bulb = bulb_engine()
    # bulb.on(brightness=100, color="#ffffff", retries=5)
    # time.sleep(2)
    # bulb.off()
    bulb.blink(brightness=30, color="#ff0000", repeats=2, ontime=1, offtime=1)
    # bulb.close()
except BulbEngineUserError as exc:
    print(f"Bulb engine error: {exc}", file=sys.stderr)
    sys.exit(2)
