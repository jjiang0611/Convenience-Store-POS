"""Hardware Setup, Advanced Setup, the Idle greeting preview and Auto-detect & Test with REAL lanes
(not sync_lanes) and a Windows that takes about a second for every answer: each button returns at
once, the window keeps answering, the answer arrives, and an answer that comes after the person
moved on (or closed the window) is not used."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(150, exit=True)
import importlib.util, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.display_off_allowed = lambda t: False
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, lambda *a, **k: None)
messagebox.askyesno = lambda *a, **k: False
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

SLOW = 0.8                          # every question to Windows or a device takes this long
did = []                            # what reached the devices
def slow(result=None, record=None):
    def fn(*a, **k):
        time.sleep(SLOW)
        if record: did.append((record, a))
        return result
    return fn
pos.list_printers = slow(["EPSON PRINTER100", "HP LaserJet"])
pos.list_serial_ports = slow([("COM3", "USB-SERIAL CH340 (COM3)"), ("COM5", "Prolific USB-to-Serial (COM5)")])
pos.print_test_slip = slow(record="test slip")
pos.open_drawer = slow(record="drawer")
pos.open_cash_drawer = slow(record="drawer pin")
pos.open_serial_drawer = slow(record="serial drawer")
pos.printer_problem = lambda name: None
pos.win32print = types.SimpleNamespace()     # "Windows": the printer rows ask for the printer list
pos.hardware_problems = lambda settings: {}
class Port:
    def __init__(self, device, **kw):
        time.sleep(SLOW); self.device = device; self.writes = []
    def write(self, b): self.writes.append(bytes(b))
    def flush(self): pass
    def close(self): pass
pos.serial = types.SimpleNamespace(Serial=lambda device, **kw: Port(device, **kw))

os.chdir(tempfile.mkdtemp())
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.005)
def quick(action, label, limit=0.2):
    """Press it: it must return at once, and the window must keep answering while Windows works."""
    t0 = time.monotonic(); action(); took = time.monotonic() - t0
    gaps, last = [], [time.monotonic()]
    def beat():
        now = time.monotonic(); gaps.append(now - last[0]); last[0] = now
        root.after(10, beat)
    job = root.after(10, beat); pump(0.3); root.after_cancel(job)
    check(f"{label}: returns at once ({took * 1000:.0f} ms) and the window keeps answering",
          took < limit and max(gaps) < 0.1, (took, max(gaps)))
def settle():
    check("  ...and the devices answered", app.wait_devices(15)); pump(0.1)

app = pos.POSApp(root); app.wait_devices(10); pump(0.2)
app.settings["drawer"].update(enabled=True, connection="printer", pin=2)

print("== Hardware Setup")
hs = [None]
quick(lambda: hs.__setitem__(0, app.open_hardware_setup()), "opening Hardware Setup (asks Windows for its printers)")
hs = hs[0]; settle()
check("the printer row says it is installed (the answer filled in)", "Installed in Windows" in hs.rows["printer"].cget("text"),
      hs.rows["printer"].cget("text"))
quick(hs.test_display, "Test (display)")
check("it says it is testing", "Testing the customer display" in hs.result.cget("text"), hs.result.cget("text"))
settle()
check("then that the display shows the test", "should show EXAMPLE POS TEST" in hs.result.cget("text"), hs.result.cget("text"))
quick(hs.test_printer, "Test (printer)"); settle()
check("the test slip was sent", ("test slip", ("EPSON PRINTER100", "receipt", 42)) in did
      and "test slip was sent" in hs.result.cget("text"), (did, hs.result.cget("text")))
quick(hs.test_drawer, "Test (drawer)"); settle()
check("the drawer was told to open", any(d[0] == "drawer" for d in did) and "told to open" in hs.result.cget("text"))

print("== Idle greeting: Show on display while the display is reconnecting")
app.display._sent(app.display.ser, OSError("unplugged"))
g = [None]
hs.start_greeting(); g = hs.greeting
quick(g.show, "Show on display")
check("it says it is connecting", "Connecting to the customer display" in g.error.cget("text"), g.error.cget("text"))
settle()
check("then that it is on the display", "on the customer display now" in g.error.cget("text"), g.error.cget("text"))
g.cancel(); pump(0.1)

print("== Advanced Setup")
adv = [None]
quick(lambda: adv.__setitem__(0, (hs.start_advanced(), hs.advanced)[1]), "opening Advanced Setup (asks for ports and printers)")
adv = adv[0]; settle()
check("its lists filled in when Windows answered", list(adv.printer_box.cget("values")) == ["EPSON PRINTER100", "HP LaserJet"]
      and list(adv.port_boxes[0].cget("values")) == ["COM3", "COM5"], (adv.printer_box.cget("values"),))
quick(adv.test_printer, "Print test slip"); settle()
check("sent", "Test slip sent" in adv.error.cget("text"), adv.error.cget("text"))
quick(adv.test_display, "Test display"); settle()
check("the display answered", "should show EXAMPLE POS TEST" in adv.error.cget("text"), adv.error.cget("text"))
adv.v["display.enabled"].set(False)      # the form: no display; the register's display still holds COM3
adv.v["drawer.connection"].set(pos.DRAWER_CONNECTIONS["serial"]); adv.v["drawer.port"].set("COM3")
quick(adv.test_drawer, "Open drawer (on the display's port COM3)"); settle()
check("the display let go of COM3 first, then the drawer was opened", any(d[0] == "drawer" for d in did)
      and "told to open" in adv.error.cget("text"), adv.error.cget("text"))
adv.cancel(); settle()
check("Cancel puts the display back", app.display.ser is not None and app.display.port == "COM3")

print("== Auto-detect & Test")
hs.start_wizard(); w = hs.wizard; pump(0.1)
quick(w.display_start, "Start (looks for displays: lists ports, opens each one)")
check("it says it is looking", w.message.cget("text") == "Looking for customer displays...", w.message.cget("text"))
settle()
check("then asks which kind of display (COM ports and a receipt printer were found)",
      w.message.cget("text").startswith("Which customer display"), w.message.cget("text"))
quick(w.display_pole_start, "Pole display on a COM / USB port (opens the port at the first speed)"); settle()
check("then asks about the first display test", w.message.cget("text").startswith("Test 1: COM3"), w.message.cget("text"))
quick(lambda: w.display_answer("blank"), "an answer (the next test opens the port again)"); settle()
check("the next test is asked", w.message.cget("text").startswith("Test 2:"), w.message.cget("text"))
quick(w.display_skip, "Skip (puts the display back, then lists printers)"); settle()
check("the paper question comes once the printers are listed", w.message.cget("text") == "How wide is the receipt paper?",
      w.message.cget("text"))
quick(lambda: w.printer_paper(80), "80 mm (prints a test slip)"); settle()
check("it asks about the slip", "A test slip was sent to EPSON PRINTER100" in w.message.cget("text"), w.message.cget("text"))
w.printer_found()
quick(w.drawer_printer_start, "It plugs into the printer (pin 2)"); settle()
check("it asks whether the drawer opened", "Did the drawer open?" in w.message.cget("text"), w.message.cget("text"))
w.drawer_none()
settle()
print("== an answer that comes after the person moved on is not used")
w.drawer_start(); pump(0.05)
w.drawer_serial_start(); pump(0.05)               # still listing COM ports...
w.drawer_none()                                   # ...the person goes on to the scanner
settle()
check("the scanner question stays (the late port list did not take the wizard back)",
      w.title.cget("text") == "Barcode scanner", w.title.cget("text"))
check("the scanner step listens on the COM ports once they are listed", len(w.listeners) == 1
      and w.listeners[0].port == "COM5", [l.port for l in w.listeners])
w.printer_start(); pump(0.05)
w.cancel(); settle()
check("closing the wizard while Windows answers: nothing is used, no error", not errors, errors[:1])

hs.close(); pump(0.1)
check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
os._exit(0)
