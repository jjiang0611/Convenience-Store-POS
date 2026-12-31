"""Acceptance test for the device lanes: a whole session at a register where EVERY question to
Windows or a device takes 3 seconds (a shared printer whose computer is off, a Bluetooth display
that is switched off, a slow USB adapter). The register must never stop answering for more than
150 ms: start-up, sales, receipts, the cash drawer, Restart Display, the minute's hardware check,
Hardware Setup, Advanced Setup, Auto-detect & Test, and closing. Real lanes (not sync_lanes)."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(240, exit=True)
import importlib.util, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.display_off_allowed = lambda t: False
popups = []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
messagebox.askyesno = lambda *a, **k: False
messagebox.askyesnocancel = lambda *a, **k: False
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

SLOW = 3.0
LIMIT = 0.150                        # the longest the register may not answer
reached = []                         # what reached a device
def slow(result=None, record=None):
    def fn(*a, **k):
        time.sleep(SLOW)
        if record: reached.append(record)
        return result
    return fn
class Raw:                           # the receipt printer, behind a Windows that takes 3 s to answer
    def __init__(self, name): time.sleep(SLOW)
    def text(self, t): reached.append("receipt text")
    def cut(self): reached.append("cut")
    def open(self): pass             # OpenPrinter + StartDoc (Win32Raw opens on first use otherwise)
    def cashdraw(self, pin): reached.append("drawer kick")
    def close(self): pass
pos.Win32Raw = Raw
pos.win32print = types.SimpleNamespace()
pos.check_printer = slow()
pos.printer_problem = slow()
pos.installed_printer_name = lambda name: name.strip()
pos.list_printers = slow(["EPSON PRINTER100"])
pos.list_serial_ports = slow([("COM3", "Standard Serial over Bluetooth link (COM3)")])
pos.hardware_problems = slow({})
pos.print_test_slip = slow(record="test slip")
class Port:                          # the customer display: 3 s to open, a slow write
    def __init__(self, device, **kw): time.sleep(SLOW); self.writes = []
    def write(self, b): time.sleep(0.2); self.writes.append(bytes(b))
    def flush(self): pass
    def close(self): pass
pos.serial = types.SimpleNamespace(Serial=lambda device, **kw: Port(device, **kw))

os.chdir(tempfile.mkdtemp())
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)

worst = {"gap": 0.0, "where": ""}
last = [time.monotonic()]
doing = ["start-up"]
def beat():
    now = time.monotonic(); gap = now - last[0]; last[0] = now
    if gap > worst["gap"]:
        worst.update(gap=gap, where=doing[0])
    root.after(5, beat)
def pump(t):
    end = time.monotonic() + t
    while time.monotonic() < end: root.update(); time.sleep(0.002)
def act(what, fn, *args):
    """Do it on the window's thread, as a press would, and count its time as the register's."""
    doing[0] = what
    last[0] = time.monotonic()
    fn(*args)
    root.after(0, lambda: None); pump(0.25)

root.after(5, beat)
t0 = time.monotonic()
app = pos.POSApp(root)
check("start-up returns at once while the display's port takes 3 s", time.monotonic() - t0 < 0.5, time.monotonic() - t0)
last[0] = time.monotonic(); pump(0.3)

print("== a sale, its receipt, and the next sale while the receipt prints")
for key in "249":
    act(f"typing {key}", app.button_press, key)
act("Add", app.add_product)
act("Total", app.finish_sale)
act("Print Receipt", app.print_last_receipt)
check("the header says it is printing", app.receipt_label.cget("text") == "Printing receipt...", app.receipt_label.cget("text"))
for key in "199":
    act(f"typing {key} (next sale)", app.button_press, key)
act("Add (next sale)", app.add_product)
act("Total while the receipt prints", app.finish_sale)
check("Total waits for the receipt", any("still printing" in p[2] for p in popups) and app.products)

print("== the display, the minute's check")
act("Restart Display", app.restart_display)
act("the minute's hardware check", app.hardware_tick)

print("== Hardware Setup, Advanced Setup, Auto-detect & Test")
act("open Hardware Setup", app.open_hardware_setup)
hs = app.hardware_setup
act("Test printer", hs.test_printer)
act("Test drawer", hs.test_drawer)
act("Test display", hs.test_display)
act("open Advanced Setup", hs.start_advanced)
act("Advanced: Print test slip", hs.advanced.test_printer)
act("Advanced: Cancel", hs.advanced.cancel)
act("open Auto-detect & Test", hs.start_wizard)
w = hs.wizard
act("wizard: Start (scans the ports)", w.display_start)
act("wizard: Skip the display", w.display_skip)
act("wizard: Cancel", w.cancel)
act("close Hardware Setup", hs.close)

print("== everything the devices were asked comes back in time")
doing[0] = "waiting for the devices"
check("all answers arrived", app.wait_devices(120))
pump(0.3)
check("the receipt printed, the drawer kicked first", reached.index("drawer kick") < reached.index("receipt text")
      and "cut" in reached, reached[:6])
act("Total again (the receipt has printed)", app.finish_sale)
check("now the second sale is saved", len(pos.load_transactions()) == 2 and not app.products)
check("the display is connected", app.display.ser is not None)

print(f"== the register never stopped answering for more than {LIMIT * 1000:.0f} ms")
check(f"longest pause: {worst['gap'] * 1000:.0f} ms (during: {worst['where']})", worst["gap"] < LIMIT,
      f"{worst['gap'] * 1000:.0f} ms during {worst['where']}")

print("== closing with a display that does not answer")
pos.Port = Port
Port.write = lambda self, b: time.sleep(30)
act("ring up an item (the display gets stuck on it)", lambda: (app.current_input.set("1.00"), app.add_product()))
t1 = time.monotonic(); app.on_close(); took = time.monotonic() - t1
check(f"the app closes within {pos.DISPLAY_CLOSE_WAIT_S} s", took < pos.DISPLAY_CLOSE_WAIT_S + 0.5, took)
check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED (every device answered after {SLOW:.0f} s; longest pause {worst['gap'] * 1000:.0f} ms)")
os._exit(0)
