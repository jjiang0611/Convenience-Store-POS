"""A device that is not working is named in the header (click = Hardware Setup), the register keeps selling,
and a display or scanner that comes back is reconnected by itself."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(90, exit=True)
import importlib.util, json, os, queue, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pops = []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: pops.append((n, t, m)))(name))
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

# a world where devices can be plugged in and out
plugged = {"COM3": False, "COM5": False}
written = []
class Port:
    def __init__(self, name, **k):
        if not plugged.get(name):
            raise OSError(f"could not open port '{name}'")
        self.name, self.incoming = name, queue.Queue()
    def write(self, b): written.append((self.name, b))
    def read(self, size=64):
        try: return self.incoming.get(timeout=0.05)
        except queue.Empty: return b""
    in_waiting = 0
    def flush(self): pass
    def close(self): pass
pos.serial = types.SimpleNamespace(Serial=lambda port, **k: Port(port, **k))
pos.list_ports = types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(device=p, description="USB-SERIAL CH340", hwid="USB")
                                                         for p, on in plugged.items() if on])
printers = ["Microsoft Print to PDF"]
pos.win32print = types.SimpleNamespace(PRINTER_ENUM_LOCAL=2, PRINTER_ENUM_CONNECTIONS=4,
                                       EnumPrinters=lambda f: [(0, "", p, "") for p in printers],
                                       GetDefaultPrinter=lambda: printers[0])
printed = []
class Raw:
    fail = None
    def __init__(self, name):
        if Raw.fail: raise OSError(Raw.fail)
        self.name = name
    def text(self, t): printed.append(t)
    def cut(self): pass
    def cashdraw(self, pin): printed.append(f"<drawer {pin}>")
    def open(self): pass             # OpenPrinter + StartDoc (Win32Raw opens on first use otherwise)
    def close(self): pass
pos.Win32Raw = Raw

root = tk.Tk(); root.geometry("1366x768+0+0")
app = pos.POSApp(root)
def pump(t=0.3):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def header(): return app.hardware_label.cget("text")
pump(1.8)

print("== start-up with the display unplugged and the printer not installed")
def note(): return app.display_status.cget("text")
check("the header names the printer", "Receipt printer ('EPSON PRINTER100' is not installed in Windows)" in header(), header())
check("the display has its own red note in the lower left", note().startswith("Customer display not found on COM3") and "works without it" in note(), note())
check("it says how to fix it", header().endswith("click to fix"))
check("the header line is red", app.hardware_label.cget("fg") == pos.RED_HOVER)
for ch in "249": app.button_press(ch)
app.add_product(); app.finish_sale(); pump(0.1)
check("a sale is still saved", len(json.load(open(pos.TRANSACTION_FILE))) == 1 and app.products == [])

print("== devices come back")
plugged["COM3"] = True; printers.append("EPSON PRINTER100")
app.hardware_tick(); pump(0.2)
check("the display is reconnected by itself and both notices clear", app.display.ser is not None and header() == "" and note() == "", (header(), note()))
check("it shows the greeting again", any(name == "COM3" for name, _ in written))

print("== a receipt fails, then works")
Raw.fail = "printer is offline"
pops.clear(); app.print_last_receipt(); app.wait_devices(); pump(0.1)
check("the error is shown and the header says the receipt did not print", pops and pops[-1][1] == "Printer Error" and "last receipt did not print: printer is offline" in header(), (pops, header()))
Raw.fail = None
app.print_last_receipt(); app.wait_devices(); pump(0.1)
check("once a receipt prints, the notice clears", header() == "" and "<drawer 2>" in printed, header())

print("== drawer and scanner on their own ports")
s = pos.default_settings()
s["drawer"].update(connection="serial", port="COM9", code="7")
s["scanner"].update(mode="serial", port="COM5")
app.apply_settings(s); pump(0.1)
check("a drawer port that is not there is named", "Cash drawer (COM9 not found)" in header(), header())
check("a scanner that cannot be opened has its own red line", "Scanner not found (COM5)" in app.scanner_label.cget("text"), app.scanner_label.cget("text"))
plugged["COM5"] = True
pump(pos.SCANNER_RETRY_MS / 1000 + 0.5)
check("the scanner is reconnected by itself", app.serial_scanner is not None and app.scanner_label.cget("text") == "", app.scanner_label.cget("text"))
pos.save_products([pos.new_product([], "0123456789012", "Cola", 1.5, 10)])
app.serial_scanner.ser.incoming.put(b"0123456789012\r\n"); pump(0.5)
check("and its scans reach the cart", [p["name"] for p in app.products] == ["Cola"], app.products)

print("== clicking the notice opens Hardware Setup")
app.hardware_label.event_generate("<Button-1>"); pump(0.2)
check("Hardware Setup is open", getattr(app, "hardware_setup", None) is not None and app.hardware_setup.win.winfo_exists())
print(f"ALL {n} CHECKS PASSED")
