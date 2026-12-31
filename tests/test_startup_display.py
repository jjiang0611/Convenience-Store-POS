"""When the app opens, the customer display must not stay blank: the greeting appears within a few seconds."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(60, exit=True)
import importlib.util, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # these checks are about what the display shows, not threading
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
messagebox.showinfo = messagebox.showwarning = messagebox.showerror = lambda *a, **k: None
class Port:
    def __init__(s, *a, **k): s.log = []
    def write(s, b): s.log.append((time.time(), "CLEAR" if b == b"\x0c" else b.decode().strip()))
    def flush(s): pass
    def close(s): pass
ports = []
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: ports.append(Port()) or ports[-1])
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)
def pump(root, t):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)

print("== the app opens")
root = tk.Tk(); root.geometry("1366x768+0+0"); t0 = time.time(); app = pos.POSApp(root)
port = ports[-1]
check("the display is cleared when it is opened", port.log and port.log[0][1] == "CLEAR")
pump(root, 3.0)
texts = [(round(t - t0, 2), x) for t, x in port.log if x != "CLEAR"]
first = texts[0] if texts else None
check("something is on the display within 2 seconds of opening", first is not None and first[0] <= 2.0, texts[:3])
check("it is the date/time greeting", first and first[1].count("/") == 2, first)
blank = first[0] - (port.log[0][0] - t0)
print(f"    blank for {blank:.2f} s after it was cleared")
check("blank no longer than a few seconds (was 90 s)", blank <= 2.0)
pump(root, pos.IDLE_SCREEN_MS / 1000 + 0.5)
check("then the Welcome screen follows, the loop runs", any("Welcome" in x for _, x in port.log))
root.destroy()

print("== an item scanned before the greeting appears is not covered")
ports.clear(); root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root); port = ports[-1]
for ch in "249": app.button_press(ch)
app.add_product()                     # immediately, before the greeting (0.5 s)
pump(root, 3.0)
after_item = [x for _, x in port.log][-2:]
check("the item stays on the display, no greeting drawn over it", after_item == ["Item 1 x1", "$2.49"] and not any(x.count("/") == 2 for _, x in port.log), [x for _, x in port.log])
root.destroy()

print("== no display connected at start-up")
def fail(*a, **k): raise OSError("could not open port 'COM3'")
pos.serial = types.SimpleNamespace(Serial=fail)
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root); pump(root, 1.5)
check("the app starts and nothing breaks", app.display.ser is None)
root.destroy()
print(f"ALL {n} CHECKS PASSED")
