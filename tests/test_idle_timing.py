import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import importlib.util, sys, time, tkinter as tk
SRC = APP
spec = importlib.util.spec_from_file_location("pos", SRC)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
from tkinter import messagebox; messagebox.showinfo = lambda *a, **k: None
pos.save_transactions = lambda t: True; pos.load_transactions = lambda: []
class Ser:
    def __init__(s): s.log = []; s.cur = []
    def write(s, b):
        if b == b'\x0c': s.cur = []; s.log.append((time.time(), s.cur))
        else: s.cur.append(b.decode().strip())
    def close(s): pass
def pump(r, t):
    e = time.time() + t
    while time.time() < e: r.update(); time.sleep(0.02)
root = tk.Tk(); app = pos.POSApp(root); ser = Ser(); app.display.ser = ser

# 1) idle cycle timing, untouched
app.display.start_idle(); pump(root, 16.6)
t0 = ser.log[0][0]
rows = [(round(t - t0, 1), "WELCOME" if "Welcome" in s[0] else "date/time") for t, s in ser.log]
print("1. idle cycle (seconds since start):", rows)
assert [k for _, k in rows] == ["date/time", "WELCOME", "date/time"], rows
assert abs(rows[1][0] - 8.0) < 0.3 and abs(rows[2][0] - 16.0) < 0.3, rows
assert abs((rows[1][0] - rows[0][0]) - (rows[2][0] - rows[1][0])) < 0.2, "date/time and Welcome must be shown equally long"

# 2) Total pressed mid-cycle must survive a full cycle (stray Welcome would fire <=5s later)
ser.log.clear(); app.display.start_idle(); pump(root, 0.3)
for ch in "249": app.button_press(ch)
app.add_product()
app.finish_sale(); pump(root, 11.0)
final = ser.log[-1][1]
print("2. 11s after Total:", final)
assert final == ["TOTAL", "$2.49"], final
print("PASS")
