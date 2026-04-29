import time

from bulb_engine import bulb_engine

bulb = bulb_engine()
bulb.on(brightness=100, color="#ffffff", retries=5)
time.sleep(2)
bulb.off()
bulb.blink(brightness=30, color="#ff0000", repeats=3, ontime=2, offtime=2)
bulb.close()
