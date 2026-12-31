"""The display may only be switched off between 12:00 am and 4:00 am (checked with a fake clock)."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(60, exit=True)
import datetime as _dt, importlib.util, os, sys, tempfile, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # these checks are about what the display shows, not threading
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
messagebox.showinfo = messagebox.showwarning = messagebox.showerror = lambda *a, **k: None

class FakeDT(_dt.datetime):
    _now = _dt.datetime(2026, 12, 4, 14, 0, 0)
    @classmethod
    def now(cls, tz=None): return cls._now
pos.datetime = FakeDT
def at(h, m=0, s=0, day=4): FakeDT._now = _dt.datetime(2026, 12, day, h, m, s); return FakeDT._now
D = lambda h, m=0, s=0, day=4: _dt.datetime(2026, 12, day, h, m, s)

n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

print("== the window itself (default settings)")
check("settings: 0 and 4", (pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR) == (0, 4))
allowed = lambda h, m=0, s=0: pos.display_off_allowed(D(h, m, s))
check("23:59:59 not allowed, 00:00:00 allowed, 00:00:01 allowed", (allowed(23, 59, 59), allowed(0), allowed(0, 0, 1)) == (False, True, True))
check("03:59:59 allowed, 04:00:00 not allowed, noon not allowed", (allowed(3, 59, 59), allowed(4), allowed(12)) == (True, False, False))
check("every hour of the day: only 0, 1, 2, 3 are allowed", [h for h in range(24) if allowed(h, 30)] == [0, 1, 2, 3])
check("start of window: from 14:00 -> next midnight; from 23:40 -> midnight; inside -> now; at 04:00 -> next midnight",
      (pos.next_off_window_start(D(14)), pos.next_off_window_start(D(23, 40)), pos.next_off_window_start(D(0, 10)), pos.next_off_window_start(D(4)), pos.next_off_window_start(D(3, 59, 59)))
      == (D(0, day=5), D(0, day=5), D(0, 10), D(0, day=5), D(3, 59, 59)))
check("end of window: from 00:30 -> 04:00 today; 03:00 -> 04:00; 14:00 -> 04:00 tomorrow; at 04:00 -> tomorrow",
      (pos.next_off_window_end(D(0, 30)), pos.next_off_window_end(D(3)), pos.next_off_window_end(D(14)), pos.next_off_window_end(D(4)))
      == (D(4), D(4), D(4, day=5), D(4, day=5)))
pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 22, 4          # a window that crosses midnight also works
check("a window of 10 pm to 4 am: 23:00, 01:00 allowed; 12:00, 05:00 not", (allowed(23), allowed(1), allowed(12), allowed(5)) == (True, True, False, False))
check("...next start from noon is 22:00 today", pos.next_off_window_start(D(12)) == D(22))
pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 0, 4

class Ser:
    def __init__(s): s.log = []
    def write(s, b): s.log.append("CLEAR" if b == b"\x0c" else b.decode().strip())
    def flush(s): pass
    def close(s): pass
ser = Ser(); pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: ser)
at(14)
root = tk.Tk(); root.geometry("1366x768+0+0")
real_after = root.after; calls = []
def spy(ms, func=None, *a):
    calls.append((ms, getattr(func, "__name__", "")))
    return real_after(ms, func, *a) if func else real_after(ms)
root.after = spy
app = pos.POSApp(root); d = app.display
MS = lambda td: int(td.total_seconds() * 1000)
def last_delay(name):
    return next((ms for ms, f in reversed(calls) if f == name), None)
def activity(clock):
    at(*clock) if isinstance(clock, tuple) else None
    calls.clear(); app.display.note_activity()
close = lambda a, b: a is not None and abs(a - b) <= 5

print("== when the off timer is set (in use at...)")
activity((14,)); check("in use at 14:00 -> off at the next midnight (10 h), not 30 minutes later", close(last_delay("turn_off"), MS(_dt.timedelta(hours=10))), last_delay("turn_off"))
activity((23, 10)); check("in use at 23:10 -> off at midnight (50 min), not at 23:40", close(last_delay("turn_off"), MS(_dt.timedelta(minutes=50))), last_delay("turn_off"))
activity((23, 40)); check("in use at 23:40 -> 30 minutes later (00:10 is inside the window)", close(last_delay("turn_off"), MS(_dt.timedelta(minutes=30))), last_delay("turn_off"))
activity((0, 10)); check("in use at 00:10 -> 30 minutes later", close(last_delay("turn_off"), MS(_dt.timedelta(minutes=30))))
activity((3, 50)); check("in use at 03:50 -> NOT at 04:20 but the next midnight (20 h 10 min)", close(last_delay("turn_off"), MS(_dt.timedelta(hours=20, minutes=10))), last_delay("turn_off"))
activity((4, 0)); check("in use at 04:00 -> next midnight (20 h)", close(last_delay("turn_off"), MS(_dt.timedelta(hours=20))))

print("== the timer fires: outside the window nothing is switched off")
ser.log.clear(); at(14, 0)
d.last_activity = D(13, 20)                         # quiet for 40 minutes, but it is 2 pm
calls.clear(); d.turn_off()
check("2 pm, 40 minutes quiet: still ON, nothing cleared, checked again later", not d.is_off and "CLEAR" not in ser.log and last_delay("turn_off") is not None and last_delay("wake_at_end_of_window") is None)
check("...and it is set for the next midnight", close(last_delay("turn_off"), MS(_dt.timedelta(hours=10))), last_delay("turn_off"))
at(3, 59, 59); d.last_activity = D(3, 20); calls.clear(); d.turn_off()
check("03:59:59, quiet for 40 min: off (the window is still open)", d.is_off and ser.log[-1] == "CLEAR")
check("...and it will come back at 04:00 (1 second later)", close(last_delay("wake_at_end_of_window"), 1000), last_delay("wake_at_end_of_window"))
at(4, 0, 0); calls.clear(); ser.log.clear(); d.wake_at_end_of_window()
check("04:00: it switches itself back on (date/time greeting)", not d.is_off and "CLEAR" in ser.log and any("/" in l for l in ser.log), ser.log)
check("...and will next go off at midnight (20 h), not at 04:30", close(last_delay("turn_off"), MS(_dt.timedelta(hours=20))), last_delay("turn_off"))

print("== a normal night")
at(23, 50); d.note_activity()
at(0, 20, day=5); calls.clear(); d.turn_off()
check("00:20 after 30 quiet minutes -> off", d.is_off)
check("it will come back at 04:00 (3 h 40 min)", close(last_delay("wake_at_end_of_window"), MS(_dt.timedelta(hours=3, minutes=40))), last_delay("wake_at_end_of_window"))
at(2, 0, day=5); ser.log.clear(); calls.clear(); d.note_activity()
check("a key press at 02:00 wakes it", not d.is_off and any("/" in l for l in ser.log))
check("the 04:00 wake-up was cancelled, and it goes off again 30 min after the key press", d.wake_job is None and close(last_delay("turn_off"), MS(_dt.timedelta(minutes=30))))
at(2, 31, day=5); d.turn_off(); check("02:31 -> off again", d.is_off)
at(4, 0, day=5); d.wake_at_end_of_window(); check("04:00 -> on again", not d.is_off)

print("== items in the cart")
at(0, 40); d.last_activity = D(0, 5)
app.products.append({"name": "Chips", "price": 2.25, "qty": 1, "product_id": 1, "barcode": ""})
app.display.show_text("Chips", "$2.25"); d.last_activity = D(0, 5); calls.clear(); d.turn_off()
check("00:40 with items in the cart, quiet 35 min: off (the window rules, as before)", d.is_off)
at(4, 0); ser.log.clear(); d.wake_at_end_of_window()
check("at 04:00 the item comes back on the display, not the greeting", not d.is_off and ser.log[-2:] == ["Chips", "$2.25"], ser.log)
app.products.clear()
print("== an item rung up while it is off")
at(1, 0); d.last_activity = D(0, 20); d.turn_off(); check("off at 01:00", d.is_off)
calls.clear(); app.display.show_text("Item 1 x1", "$1.99")
check("an item switches it on at once and cancels the 04:00 wake-up", not d.is_off and d.wake_job is None)
d.shutdown(); check("closing the app cancels everything", d.off_job is None and d.wake_job is None)
print(f"ALL {n} CHECKS PASSED")
