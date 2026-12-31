"""Restart Display button (lower left corner): reconnects the customer display and redraws it."""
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
popups = []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
pos.IDLE_SCREEN_MS = 400
pos.DISPLAY_STATUS_MS = 700

class Port:
    """A fake serial port. broken=True: writing fails, like an unplugged cable."""
    count = 0
    def __init__(s, *a, **k):
        Port.count += 1; s.n = Port.count; s.screens, s.cur, s.closed, s.broken = [], [], False, False
    def write(s, b):
        if s.broken or s.closed: raise OSError("device disconnected")
        if b == b"\x0c": s.cur = []; s.screens.append(s.cur)
        else: s.cur.append(b.decode().strip())
    def flush(s): pass
    def close(s): s.closed = True
PLUGGED = {"on": True}
opened = []
def open_port(*a, **k):
    if not PLUGGED["on"]: raise OSError("could not open port 'COM3': FileNotFoundError")
    p = Port(*a, **k); opened.append((a, k, p)); return p
pos.serial = types.SimpleNamespace(Serial=open_port)

n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def status(): return app.display_status.cget("text")
def press(): app.restart_display_button.invoke(); pump(0.1)
def last(port): return list(port.screens[-1]) if port.screens else None
pump(0.5)
d = app.display; first = d.ser

print("== where the button is")
b = app.restart_display_button
check("a 'Restart Display' button exists", b.cget("text") == "Restart Display")
bx, by, bw, bh = b.winfo_rootx() - root.winfo_rootx(), b.winfo_rooty() - root.winfo_rooty(), b.winfo_width(), b.winfo_height()
W, H = root.winfo_width(), root.winfo_height()
check("in the lower left corner of the window", bx < 40 and by + bh > H - 40, (bx, by, bw, bh, W, H))
def box(w): return (w.winfo_rootx(), w.winfo_rooty(), w.winfo_rootx() + w.winfo_width(), w.winfo_rooty() + w.winfo_height())
def overlap(a, c): return not (a[2] <= c[0] or c[2] <= a[0] or a[3] <= c[1] or c[3] <= a[1])
keypad = app.entry.master.master; cart = app.product_list.master.master
others = [w for w in descendants(root)] if False else []
check("it covers neither the keypad nor the cart panel", not overlap(box(b), box(keypad)) and not overlap(box(b), box(cart)), (box(b), box(keypad), box(cart)))
check("the display opened on COM3 at 9600 baud at start-up", opened[0][0][0] == "COM3" and opened[0][1].get("baudrate") == 9600)

print("== restart while the display works")
for ch in "249": app.button_press(ch)
app.add_product(); pump(0.1)
first_writes = len(first.screens)
press()
second = d.ser
check("the old port was closed and a new one opened", first.closed and second is not first and len(opened) == 2)
check("the new display was cleared and shows the item of the sale in progress", second.screens[0] == [] and last(second) == ["Item 1 x1", "$2.49"], second.screens)
check("nothing more is sent to the old port", len(first.screens) == first_writes)
check("status: 'Display restarted (COM3)' in green", status() == "Display restarted (COM3)" and app.display_status.cget("fg") == pos.GREEN, status())
check("the cart is untouched", [p["price"] for p in app.products] == [2.49])
check("focus is back on the price box (the next scan is not lost)", root.focus_get() is app.entry, root.focus_get())
pump(0.9); check("the message goes away by itself", status() == "")

print("== empty cart: the greeting loop runs once, not twice")
app.products.clear(); app.update_product_list()
press(); p3 = d.ser
check("restart with an empty cart shows the date/time greeting", last(p3) and last(p3)[0].count("/") == 2, last(p3))
before = len(p3.screens); pump(1.7)            # about two screens of 0.4 s each... 1.7 s = 4 screens
shown = len(p3.screens) - before
check("one idle loop only (about 4 screens in 1.7 s, not 8)", 3 <= shown <= 5, shown)

print("== the cable was pulled out during the shift")
p3.broken = True
app.handle_barcode if False else None
for ch in "100": app.button_press(ch)
app.add_product(); pump(0.1)
check("the app noticed and stopped using the display, no crash", d.ser is None and app.products and popups == [], (d.ser, popups))
PLUGGED["on"] = False
press()
check("still unplugged: red message with the reason, nothing breaks", "Display not found on COM3" in status() and "could not open port" in status() and app.display_status.cget("fg") == pos.RED_HOVER and d.ser is None, status())
check("the sale can go on without the display", (app.button_press("5"), app.add_product(), len(app.products))[2] == 2)
PLUGGED["on"] = True
press(); p4 = d.ser
check("plugged back in + Restart Display: works again, shows the last item", p4 is not None and last(p4) == ["Item 2 x1", "$0.05"], last(p4))
check("status green again", status() == "Display restarted (COM3)")

print("== display not found at start-up, plugged in later")
PLUGGED["on"] = False
app2_root = tk.Toplevel(root)
d2 = pos.CD7220Display(root, port="COM3")
check("not found at start-up: no display, reason kept", d2.ser is None and "could not open port" in (d2.last_error or ""))
PLUGGED["on"] = True
check("restart finds it", d2.restart() and d2.ser is not None and d2.last_error is None)
d2.shutdown(); app2_root.destroy()

print("== restart while the display is switched off (night)")
d.turn_off = pos.CD7220Display.turn_off.__get__(d)
pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 0, 24
d.last_activity = pos.datetime.now() - pos.timedelta(hours=1); d.turn_off()
check("display is off", d.is_off)
press()
check("Restart Display switches it back on", not d.is_off and d.ser is not None and d.wake_job is None)
check("and the off timer is running again", d.off_job is not None)

print("== closing the app afterwards still blanks and releases the port")
p5 = d.ser; app.on_close()
check("cleared and closed on exit", p5.closed and p5.screens[-1] == [])
print(f"ALL {n} CHECKS PASSED")
