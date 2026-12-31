"""The fast date reader must give exactly what strptime gives, for every kind of input."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import importlib.util, random, sys
from datetime import datetime

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)

def reference(v):
    try:
        return datetime.strptime(v, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None

cases = ["2026-12-09 15:30:00", "2024-02-29 10:00:00", "2026-02-29 10:00:00", "2026-13-01 10:00:00", "2026-00-10 10:00:00",
         "2026-12-32 10:00:00", "2026-12-09 24:00:00", "2026-12-09 23:60:00", "2026-12-09 23:59:60", "2026-12-09 23:59:61",
         "2026-1-9 9:5:7", "2026-12-09T15:30:00", "", "garbled", None, 123, "2026-12-09 15:30", "2026-12-09 15:30:00 ",
         "2026-12-0９ 15:30:00", "0000-01-01 00:00:00", "0001-01-01 00:00:00", "9999-12-31 23:59:59",
         "2026-12-09 +5:30:00", "2026-12-09 15:30:-0", "2026-12-09 15:30:00\n", "2026-12-09\t15:30:00", "2026-²2-09 15:30:00"]
random.seed(3)
for _ in range(50000):
    cases.append("".join(random.choice("0123456789-: T") for _ in range(19)))
for _ in range(50000):
    cases.append(f"{random.randint(0, 9999):04d}-{random.randint(0, 13):02d}-{random.randint(0, 32):02d} "
                 f"{random.randint(0, 25):02d}:{random.randint(0, 61):02d}:{random.randint(0, 61):02d}")
bad = [c for c in cases if pos.parse_tx_datetime(c) != reference(c)]
print(f"{len(cases)} inputs compared, {len(bad)} different")
if bad:
    print("FAIL", bad[:10]); sys.exit(1)
print("ALL OK")
