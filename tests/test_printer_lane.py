"""Receipts print in the background (the receipt printer's own lane): the register keeps answering
while Windows is slow. Total waits for the last receipt: while it prints, and after it did not print
until it is printed again or the cashier goes on without it. The cash drawer opens while the receipt
prints, and is left shut if Windows answered too late (it must not pop open later)."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(120, exit=True)
import importlib.util, os, sys, tempfile, time, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
popups, answers = [], {"askyesno": True, "askyesnocancel": False}
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
for name in ("askyesno", "askyesnocancel"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)) or answers[n])(name))
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

events = []                      # what reached the printer / drawer, in order, with the time
printer = {"slow": 0.0, "fail": None}
class Raw:
    def __init__(self, name): pass
    def text(self, t): events.append(("text", time.monotonic()))
    def cut(self): events.append(("cut", time.monotonic()))
    def open(self): pass             # OpenPrinter + StartDoc (Win32Raw opens on first use otherwise)
    def cashdraw(self, pin): events.append(("kick", time.monotonic()))
    def close(self): pass
def check_printer(name):         # Windows asked about the printer: as slow as the test says
    time.sleep(printer["slow"])
    if printer["fail"]:
        raise RuntimeError(printer["fail"])
pos.Win32Raw = Raw
pos.win32print = None            # no Windows printer list here: the printer is taken as installed
pos.check_printer = check_printer

os.chdir(tempfile.mkdtemp())
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
app = pos.POSApp(root)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def sales(): return len(pos.load_transactions())
def ring_up(price="249"):
    for ch in price: app.button_press(ch)
    app.add_product()
def label(): return app.receipt_label.cget("text")
def kinds(): return [k for k, _ in events]
pump(0.3)

print("== the receipt prints in the background; the window keeps answering")
ring_up(); app.finish_sale(); first = sales()
printer["slow"] = 0.8
events.clear(); popups.clear()
t0 = time.monotonic(); app.print_last_receipt(); took = time.monotonic() - t0
check("Print Receipt returns at once while Windows takes 0.8 s", took < 0.1, took)
check("the header says it is printing", label() == "Printing receipt...", label())
gaps, last = [], [time.monotonic()]
def beat():
    now = time.monotonic(); gaps.append(now - last[0]); last[0] = now
    if len(gaps) < 25: root.after(10, beat)
root.after(10, beat); pump(0.4)
check("the window answered every few ms meanwhile (longest gap under 100 ms)", max(gaps) < 0.1, max(gaps))

print("== Total waits while the last receipt prints")
ring_up("100"); app.finish_sale()
check("Total says the receipt is still printing", any(p[0] == "showinfo" and "still printing" in p[2] for p in popups), popups)
check("and the sale is not saved yet (the cart stays)", sales() == first and app.products, (sales(), app.products))
check("everything is done in time", app.wait_devices(5))
check("the drawer kick went first, then the receipt (the drawer opens as it prints)",
      kinds()[:2] == ["kick", "text"] and kinds()[-1] == "cut", kinds())
check("no error, the header line is cleared", not [p for p in popups if p[0] == "showerror"] and label() == "",
      (popups, label()))
app.finish_sale()
check("now Total saves the sale", sales() == first + 1 and not app.products)

print("== a receipt that did not print: Total asks to print it again or go on without it")
printer["slow"], printer["fail"] = 0.0, "The printer is offline"
popups.clear(); app.print_last_receipt(); app.wait_devices(5); pump(0.1)
check("the printer error is shown", any(p[0] == "showerror" and "offline" in p[2] and "Print Receipt" in p[2]
                                        for p in popups), popups)
check("the header says the last receipt did not print", "did not print" in label(), label())
ring_up("150"); before = sales()
answers["askyesnocancel"] = None; popups.clear(); app.finish_sale()
check("Cancel (go back): the sale is not saved", sales() == before and app.products
      and any(p[0] == "askyesnocancel" for p in popups))
printer["fail"] = None
answers["askyesnocancel"] = True; events.clear(); app.finish_sale()
check("Yes (print it again): not saved yet, the receipt is printed again", sales() == before and app.products)
app.wait_devices(5); pump(0.1)
check("it printed", "cut" in kinds() and label() == "", (kinds(), label()))
popups.clear(); app.finish_sale()
check("then Total saves without asking", sales() == before + 1 and not any(p[0] == "askyesnocancel" for p in popups))
printer["fail"] = "Out of paper"
app.print_last_receipt(); app.wait_devices(5)
ring_up("175"); before = sales()
answers["askyesnocancel"] = False; app.finish_sale()
check("No (go on without it): the sale is saved", sales() == before + 1 and not app.products)
check("and nothing is waited for any more", app.receipt_job is None)
printer["fail"] = None

print("== Cancel Last of the sale whose receipt did not print: nothing left to wait for")
printer["fail"] = "The printer is offline"
app.print_last_receipt(); app.wait_devices(5)
check("Total waits for it", app.receipt_job is not None and app.receipt_job["state"] == "failed")
answers["askyesno"] = True; app.delete_last(); pump(0.1)
check("after Cancel Last it does not", app.receipt_job is None and "did not print" not in label(), label())
printer["fail"] = None
ring_up("120"); before = sales(); popups.clear(); app.finish_sale()
check("Total saves without asking", sales() == before + 1 and not any(p[0] == "askyesnocancel" for p in popups))

print("== Windows does not answer for long: the cashier may go on without the receipt")
stuck_s = pos.LANE_STUCK_S
pos.LANE_STUCK_S = 0.3
printer["slow"] = 2.5
app.print_last_receipt(); ring_up("130"); before = sales()
popups.clear(); app.finish_sale()
check("at first Total just says it is still printing", sales() == before
      and any(p[0] == "showinfo" and "still printing" in p[2] for p in popups))
pump(1.2)         # the header line is refreshed every second
check("after a while the header says Windows is not answering", label().startswith("Waiting for Windows: receipt printer"),
      label())
answers["askyesno"] = False; popups.clear(); app.finish_sale()
check("asked to go on without it; No: still not saved",
      sales() == before and any(p[0] == "askyesno" and "not answered" in p[2] for p in popups), popups)
answers["askyesno"] = True; app.finish_sale()
check("Yes: the sale is saved", sales() == before + 1 and not app.products)
popups.clear(); app.wait_devices(5); pump(0.1)
check("the late receipt still printed, without a pop-up in the middle of the next sale",
      "cut" in kinds() and not popups, popups)
pos.LANE_STUCK_S = stuck_s
printer["slow"] = 0.0

print("== the drawer stays shut if Windows answered too late")
wait_s = pos.DRAWER_MAX_WAIT_S
pos.DRAWER_MAX_WAIT_S = 0.2
printer["slow"] = 0.5
events.clear(); popups.clear(); app.print_last_receipt(); app.wait_devices(5); pump(0.1)
check("the receipt printed, without the drawer kick", "text" in kinds() and "kick" not in kinds(), kinds())
check("the cashier is told why", any(p[0] == "showerror" and "did not answer within" in p[2] for p in popups), popups)
check("and the header says so", "Cash drawer did not open" in label(), label())
check("Total does not wait (the receipt printed)", app.receipt_job is None)
printer["slow"] = 0.0
pos.DRAWER_MAX_WAIT_S = wait_s

print("== a drawer on its own port opens at the same time as the receipt prints")
real_open_drawer = pos.open_drawer
def serial_drawer(settings, deadline=None):
    time.sleep(0.1)
    pos.check_deadline(deadline, "the cash drawer")
    events.append(("serial kick", time.monotonic()))
pos.open_drawer = serial_drawer
app.settings["drawer"].update(connection="serial", port="COM9")
printer["slow"] = 0.6
events.clear(); popups.clear(); app.print_last_receipt(); app.wait_devices(5); pump(0.1)
times = dict((k, t) for k, t in events)
check("the drawer opened while the receipt was still waiting for Windows",
      "serial kick" in times and times["serial kick"] < times["text"], kinds())
check("no error", not [p for p in popups if p[0] == "showerror"], popups)
pos.DRAWER_MAX_WAIT_S = 0.05
events.clear(); popups.clear(); app.print_last_receipt(); app.wait_devices(5); pump(0.1)
check("a drawer port that answers too late stays shut", "serial kick" not in kinds() and "cut" in kinds(), kinds())
check("and the cashier is told", any(p[0] == "showerror" and "did not answer within" in p[2] for p in popups), popups)
pos.DRAWER_MAX_WAIT_S = wait_s
printer["slow"] = 0.0
pos.open_drawer = real_open_drawer

print("== review 8: the drawer deadline is checked after Windows opened the print job")
Raw.open = lambda self: time.sleep(0.5)          # OpenPrinter / StartDoc take 0.5 s
pos.DRAWER_MAX_WAIT_S = 0.2
events.clear(); popups.clear(); app.print_last_receipt(); app.wait_devices(5); pump(0.1)
check("a job Windows opened too late gets no drawer kick (the receipt still prints)",
      "kick" not in kinds() and "text" in kinds(), kinds())
events.clear()
try:
    pos.open_cash_drawer("EPSON PRINTER100", 2, deadline=time.monotonic() + 0.2)
    went = True
except Exception:
    went = False
check("Open drawer on its own: no kick once the job opened too late", not went and "kick" not in kinds(), kinds())
Raw.open = lambda self: None
pos.DRAWER_MAX_WAIT_S = wait_s

print("== review 8: a drawer port that hangs does not keep the printed receipt 'printing'")
hang = {"on": True}
def hanging_drawer(settings, deadline=None):
    while hang["on"]: time.sleep(0.02)
pos.open_drawer = hanging_drawer
app.settings["drawer"].update(connection="serial", port="COM9")
events.clear(); popups.clear(); app.print_last_receipt()
end = time.time() + 3
while time.time() < end and "cut" not in kinds(): pump(0.05)
pump(0.1)
check("once the receipt printed, Total is free", "cut" in kinds() and app.receipt_job is None, (kinds(), label()))
check("and the header does not say it is still printing", label() != "Printing receipt...", label())
hang["on"] = False; app.wait_devices(5); pump(0.1)
pos.open_drawer = real_open_drawer
app.settings["drawer"].update(connection="printer")

check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
