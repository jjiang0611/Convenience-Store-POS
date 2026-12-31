"""The error log (pos_errors.log): every error and warning box, device problems once per outage
(and when they work again), a receipt the cashier went on without, a failed monthly save, and
anything that goes wrong unexpectedly in the window, in background work or at the top, with its
traceback. Started and closed lines. Never written by the tests' own app (only once started), never
more than about 3 MB, and a log that cannot be written never stops the register. Hardware Setup
shows how many problems it holds and opens it."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(120, exit=True)
import importlib.util, io, os, sys, tempfile, threading, time, types, tkinter as tk

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report_real = pos.monthly_backup_and_report
pos.display_off_allowed = lambda t: False
shown = []
for name in ("showinfo", "showwarning", "showerror"):       # Windows' own boxes: recorded, not shown
    setattr(pos._tk_messagebox, name, (lambda n: lambda *a, **k: shown.append(n))(name))
pos._tk_messagebox.askyesno = lambda *a, **k: False
fail_open = []
class Ser:
    def __init__(s, *a, **k):
        if fail_open: raise OSError("could not open port 'COM3'")
    def write(s, b): pass
    def flush(s): pass
    def close(s): pass
pos.serial = types.SimpleNamespace(Serial=Ser)
pos.list_ports = None
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

home = tempfile.mkdtemp(); os.chdir(home)
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.005)
def text(): return open(pos.ERROR_LOG_FILE, encoding="utf-8").read() if os.path.exists(pos.ERROR_LOG_FILE) else ""
def lines(): return [l for l in text().splitlines() if l[:2] == "20"]

print("== the tests' own app writes nothing (only the real app starts the log)")
app = pos.POSApp(root); app.wait_devices(10); pump(0.2)
pos.messagebox.showerror("Test", "not written")
check("no pos_errors.log", not os.path.exists(pos.ERROR_LOG_FILE))
app.on_close()

print("== started")
root = tk.Tk(); root.geometry("1366x768+0+0")
root.report_callback_exception = lambda *exc: errors.append(exc)
pos.start_error_log(root)
app = pos.POSApp(root); app.wait_devices(10); pump(0.2)
check("a 'Register started' line with the date and time", lines() and lines()[0][19:] .startswith(" INFO Register started"),
      lines()[:1])

print("== boxes")
pos.messagebox.showerror("Printer Error", "Paper out.\n\nCheck the printer.")
pos.messagebox.showwarning("Stock", "Only 2 left")
pos.messagebox.showinfo("Report Saved", "saved")
check("an error box: ERROR, its title and all its lines on one line",
      lines()[-2].endswith('ERROR Message "Printer Error": Paper out. / Check the printer.'), lines()[-2:])
check("a warning box: WARNING", lines()[-1].endswith('WARNING Message "Stock": Only 2 left'), lines()[-1])
check("a plain information box is not written", "Report Saved" not in text())
check("the boxes were still shown", shown[-3:] == ["showerror", "showwarning", "showinfo"], shown)

print("== what goes wrong unexpectedly")
def broken(): 1 / 0
root.after(0, broken); pump(0.1)
check("a button or timer that fails: ERROR with the traceback",
      "ERROR Error in the window (what was pressed did not finish)" in text() and "ZeroDivisionError" in text())
check("...and Tk's own handling still runs (here: the test's)", len(errors) == 1, errors)
errors.clear()
t = threading.Thread(target=broken, name="helper"); t.start(); t.join()
check("background work that fails: ERROR, named", "ERROR Error in background work (helper)" in text())
app.printer_lane.run(lambda: 1, done=lambda r, e: broken()); app.wait_devices(5); pump(0.1)
check("a device answer that could not be used: ERROR with the traceback",
      "ERROR receipt printer: answer could not be used" in text(), text()[-300:])
sys.excepthook(ValueError, ValueError("bad start"), None)
check("an error that stops the register: CRITICAL", "CRITICAL The register stopped because of an error" in text()
      and "ValueError: bad start" in text())

print("== device problems: once per outage, and when they work again")
before = len(lines())
app.display._sent(app.display.ser, OSError("unplugged")); app.wait_devices(5); pump(0.1)
check("display unplugged: WARNING with where and why",
      lines()[-1].endswith("WARNING Customer display: stopped answering on COM3: unplugged"), lines()[-1])
fail_open.append(1)
for _ in range(3):
    app.display.reconnect(); app.wait_devices(5); pump(0.05)
check("tried again 3 times (every hardware check): still one line, not three", len(lines()) == before + 1,
      lines()[before:])
fail_open.clear()
app.display.reconnect(); app.wait_devices(5); pump(0.1)
check("plugged back in: INFO 'connected on COM3'", lines()[-1].endswith("INFO Customer display: connected on COM3"),
      lines()[-1])
app.display.reconnect(); app.wait_devices(5); pump(0.05)
check("connecting again while it works writes nothing", lines()[-1].endswith("connected on COM3") and len(lines()) == before + 2)
app.display.probing = True
fail_open.append(1); app.display._sent(app.display.ser, OSError("tried")); app.display.reconnect(); app.wait_devices(5)
fail_open.clear()
check("Hardware Setup trying settings (failures expected): nothing written", "tried" not in text() and len(lines()) == before + 2)
app.display.probing = False
app.display.reconnect(); app.wait_devices(5); pump(0.05)

before = len(lines())
app.show_hardware_problems({"Receipt printer": "it is offline"})
app.show_hardware_problems({"Receipt printer": "it is offline"})
check("printer in the header: one WARNING, not one per check",
      len(lines()) == before + 1 and lines()[-1].endswith("WARNING Receipt printer: it is offline"), lines()[before:])
app.show_hardware_problems({})
check("and when it is gone from the header: INFO", lines()[-1].endswith("INFO Receipt printer: no problem reported any more"))

print("== a receipt the cashier went on without (no box)")
app._receipt_finished({"print": (None, RuntimeError("paper out")), "drawer": (None, RuntimeError("port gone")),
                       "drawer_by_printer": False, "abandoned": True}); app.wait_devices(5); pump(0.05)
check("WARNING with what did not print and the drawer",
      "WARNING Receipt the cashier went on without: it did not print (paper out). The cash drawer did not open (port gone)."
      in text(), text()[-400:])

print("== monthly save")
real = pos._run_monthly_backup
def disk_full(quiet=False): raise OSError("No space left on device")
pos._run_monthly_backup = disk_full
status, _ = pos.monthly_backup_and_report(quiet=True)
pos._run_monthly_backup = real
check("a quiet monthly save that fails: ERROR with the traceback",
      status == "failed" and "ERROR Monthly save failed (it is tried again)" in text() and "No space left on device" in text())

print("== Hardware Setup > Error log")
count, latest = pos.error_log_summary()
hs = app.open_hardware_setup(); pump(0.2)
row = hs.rows["log"].cget("text")
check("it says how many problems and the latest one's time",
      row.startswith(f"{count} problems written in pos_errors.log, the latest on {latest[:19]}"), row)
opened = []
pos.open_file = lambda path: opened.append(path) or True
hs.open_error_log(); pump(0.05)
check("Open opens the file itself (Notepad on Windows)", opened == [os.path.abspath("pos_errors.log")]
      and hs.result.cget("text").startswith("Opened "), (opened, hs.result.cget("text")))
hs.close(); pump(0.1)

print("== closed")
app.on_close()
check("a 'Register closed' line", lines()[-1].endswith("INFO Register closed"), lines()[-1])

print("== never more than about 3 MB")
for h in list(pos.log.handlers):
    if isinstance(h, pos.logging.handlers.RotatingFileHandler):
        h.close(); pos.log.removeHandler(h)
os.chdir(tempfile.mkdtemp())
pos.ERROR_LOG_MAX_BYTES = 2000
pos.start_error_log()
for i in range(400):
    pos.log.warning(f"filler line {i} " + "x" * 40)
files = sorted(f for f in os.listdir(".") if f.startswith("pos_errors.log"))
check("full: pos_errors.log, .1 and .2 only (the oldest is dropped)", files == ["pos_errors.log", "pos_errors.log.1", "pos_errors.log.2"], files)
check("each at most the limit", all(os.path.getsize(f) <= 2000 + 200 for f in files), [os.path.getsize(f) for f in files])
check("the newest line is in pos_errors.log", "filler line 399" in open("pos_errors.log").read())

print("== a log that cannot be written never stops the register")
for h in list(pos.log.handlers):
    if isinstance(h, pos.logging.handlers.RotatingFileHandler):
        h.close(); pos.log.removeHandler(h)
os.chdir(tempfile.mkdtemp()); os.mkdir("pos_errors.log")          # a folder where the file should be
pos.start_error_log()
real_err, sys.stderr = sys.stderr, io.StringIO()
try:
    pos.log.error("cannot be written"); pos.messagebox.showerror("x", "y"); raised = False
except Exception:
    raised = True
finally:
    sys.stderr = real_err
check("no error reaches the register", not raised)

check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
os._exit(0)
