"""Picks the simulator to test in, from `xcrun simctl list devices available --json`."""

import json
import re
import sys

found = []
for runtime, devices in json.load(sys.stdin)["devices"].items():
    version = re.search(r"\.iOS-(\d+)-(\d+)", runtime)
    for device in devices if version else []:
        if device["name"].startswith("iPhone"):
            # A normal iPhone rather than a foldable one, then the newest.
            normal = bool(re.match(r"iPhone \d+", device["name"]))
            found.append((normal, int(version[1]), int(version[2]), device["name"], device["udid"]))
if not found:
    sys.exit("no iPhone simulator")
_, major, minor, name, udid = max(found)
print(f"{udid} {name}, iOS {major}.{minor}")
