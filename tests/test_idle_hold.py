"""The idle loop (date/time, Welcome) must never cover an item or a total the customer is looking at."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(80, exit=True)
import importlib.util, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # these checks are about what the display shows, not threading
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
messagebox.showinfo = messagebox.showwarning = messagebox.showerror = lambda *a, **k: None
messagebox.askyesno = lambda *a, **k: True
pos.IDLE_START_MS, pos.IDLE_SCREEN_MS, pos.TOTAL_HOLD_MS = 800, 300, 2000
pos.DISPLAY_OFF_AFTER_MS = 600000      # off-timer is tested separately in E
pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 0, 24     # any time of day (the real window is tested in test_display_window.py)
class Ser:
    def __init__(s): s.screens, s.cur = [], []
    def write(s, b):
        if b == b"\x0c": s.cur = []; s.screens.append(s.cur)
        else: s.cur.append(b.decode().strip())
    def flush(s): pass
    def close(s): pass
ser = Ser(); pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: ser)
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
def pump(t):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)
def last(): return list(ser.screens[-1]) if ser.screens else None
def is_idle(scr): return scr is not None and (scr[0].count("/") == 2 or "Welcome" in scr[0])
def ring(price_digits):
    for ch in price_digits: app.button_press(ch)
    app.add_product()

print("A. items in the cart stay on the display, however long it takes")
pump(0.3); ser.screens.clear()
ring("249"); shown = last(); n = len(ser.screens)
check("an item is on the display", shown and shown[0].startswith("Item 1"), shown)
pump(4.0)                                     # 5x IDLE_START: several loop cycles would fit
check("4 s later (5x the idle delay): same item, nothing drawn over it", last() == shown and len(ser.screens) == n, (last(), len(ser.screens) - n))
ring("100"); shown2 = last(); n2 = len(ser.screens); pump(3.0)
check("second item: still no loop", last() == shown2 and len(ser.screens) == n2 and not any(is_idle(s) for s in ser.screens))

print("B. Total stays up for TOTAL_HOLD_MS, then the loop may start")
app.finish_sale(); pump(0.1)
tot = last(); n3 = len(ser.screens); t0 = time.time()
check("TOTAL shown", tot and tot[0] == "TOTAL" and tot[1] == "$3.49", tot)
pump(1.5)                                      # past IDLE_START (0.8) but inside TOTAL_HOLD (2.0)
check("1.6 s after Total (cart already cleared): TOTAL still there", last() == tot and len(ser.screens) == n3, last())
pump(1.2)                                      # now past the hold
check("after the hold the idle loop takes over (date/time)", is_idle(last()), last())
check("idle ran only after the hold", time.time() - t0 > 2.0)
pump(0.5)
check("...and Welcome follows", any("Welcome" in (s[0] if s else "") for s in ser.screens[n3:]))

print("C. a new item during the loop wins at once and stays")
ring("599"); item = last()
check("item replaced the loop", item and item[0].startswith("Item 1"), item)
n4 = len(ser.screens); pump(3.0)
check("and nothing covers it afterwards", last() == item and len(ser.screens) == n4)

print("D. cart cancelled -> loop returns after the normal delay")
app.cancel_sale(); pump(0.2)
check("SALE CANCELLED shown", last() and last()[0].startswith("SALE"), last())
pump(0.4); check("still there before the delay", last()[0].startswith("SALE"))
pump(1.0); check("loop back after IDLE_START", is_idle(last()), last())

print("E. display switches itself off while items sit in the cart; a key press brings the item back")
pos.DISPLAY_OFF_AFTER_MS = 1500; ring("350"); item = last(); pump(2.2)
check("blank after the off delay", ser.screens[-1] == [] and app.display.is_off)
app.display.note_activity(); pump(0.2)
check("wake with items in the cart: the item is back, not the greeting", last() == item, last())
app.cancel_sale(); pump(2.2); check("blanked again (nobody around)", ser.screens[-1] == [])
app.display.note_activity(); pump(0.2)
check("wake with an empty cart: date/time greeting", is_idle(last()), last())
print("ALL OK")
