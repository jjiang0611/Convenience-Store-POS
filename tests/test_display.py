"""Repro/regression test: does TOTAL survive the Welcome/date-time idle loop?
Run:  xvfb-run -a python3.12 test_display.py
"""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import importlib.util, sys, time, tkinter as tk
from tkinter import messagebox

SRC = APP
spec = importlib.util.spec_from_file_location("pos", SRC)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # checks what the display shows, not threading

messagebox.showinfo = lambda *a, **k: None          # modal boxes would block the test
pos.save_transactions = lambda t: True              # don't touch real files
pos.load_transactions = lambda: []
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)

class FakeSerial:
    def __init__(self): self.screens, self.cur = [], []
    def write(self, b):
        if b == b'\x0c': self.cur = []; self.screens.append(self.cur)
        else: self.cur.append(b.decode().strip())
    def close(self): pass

def pump(root, seconds):
    end = time.time() + seconds
    while time.time() < end:
        root.update(); time.sleep(0.02)

def last_screen(ser):
    return [l for l in ser.screens[-1]]

root = tk.Tk()
app = pos.POSApp(root)
ser = FakeSerial(); app.display.ser = ser

# 1) idle loop is running and showing date/time (Welcome is now queued 2s away)
app.display.start_idle()
pump(root, 0.3)
print("idle screen    :", last_screen(ser))

# 2) cashier rings an item and presses Total while the loop is mid-cycle
for ch in "249": app.button_press(ch)
app.add_product()
app.finish_sale()
print("after Total    :", last_screen(ser))

# 3) wait long enough for any stray Welcome / next idle cycle to fire
pump(root, 3.0)
final = last_screen(ser)
print("3s after Total :", final)
ok = any("TOTAL" in l for l in final) and any("$2.49" in l for l in final)
print("PASS: total still on display" if ok else "FAIL: total was overwritten")
sys.exit(0 if ok else 1)
