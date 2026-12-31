"""The print queue watch and Hardware Setup > Status (receipt printer), with the simulated Windows
of tests/sim_printers.py and REAL lanes: a receipt counts as printed only once Windows has sent it
to the printer (it left the Windows queue). One that stays in the queue (the printer cannot print
but Windows says nothing, the paper runs out, the drawer's 15 seconds pass) is reported with the
reason and taken out of the queue, so it does not print (and open the drawer) later by surprise.
These are simulations of Windows printing, not the real printers."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(170, exit=True)
import importlib.util, os, sys, tempfile, threading, time, types, tkinter as tk
from tkinter import messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_printers as sim
sim.install()                       # before the app is loaded: it imports win32print at the top
spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
if pos.Win32Raw is None:
    pos.Win32Raw = sim.Win32Raw
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.display_off_allowed = lambda t: False
popups, answer = [], {"askyesnocancel": False}
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
messagebox.askyesno = lambda *a, **k: False
messagebox.askyesnocancel = lambda t, m, **k: popups.append(("ask", t, m)) or answer["askyesnocancel"]
class Ser:
    def write(s, b): pass
    def flush(s): pass
    def close(s): pass
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: Ser())
pos.list_ports = None
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

os.chdir(tempfile.mkdtemp())
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.005)
def responsive_while(seconds):
    gaps, last = [], [time.monotonic()]
    def beat():
        now = time.monotonic(); gaps.append(now - last[0]); last[0] = now
        job[0] = root.after(10, beat)
    job = [root.after(10, beat)]; pump(seconds); root.after_cancel(job[0])
    return max(gaps)
def errors_box(): return [p for p in popups if p[0] == "showerror"]
def label(): return app.receipt_label.cget("text")

pc = sim.use(sim.Machine(["epson_printer100", "generic_pos80_text_only"]))
epson = pc.printer("EPSON PRINTER100")
app = pos.POSApp(root); app.wait_devices(10); pump(0.2)
pos.PRINT_QUEUE_WAIT_S = 2
def sale(price="249"):
    for ch in price: app.button_press(ch)
    app.add_product(); app.finish_sale()
sale()
receipt = app.last_transaction if hasattr(app, "last_transaction") else pos.load_transactions()[-1]

print("== a printer that works: the receipt counts as printed once it left the Windows queue")
popups.clear(); mark = epson.mark(); app.print_last_receipt(); app.wait_devices(10); pump(0.1)
check("it printed, nothing waits in the queue, no error", len(epson.since(mark)) == 1 and not epson.held
      and not errors_box() and app.receipt_job is None, (popups, epson.held))
check("the drawer opened with it", epson.drawer_opened == 1, epson.drawer_opened)

print("== the printer cannot print but Windows says nothing (no paper, a driver that does not tell)")
epson.state = "silent"
popups.clear(); mark = epson.mark()
t0 = time.monotonic(); app.print_last_receipt(); took = time.monotonic() - t0
check("Print Receipt returns at once", took < 0.2, took)
check("the window keeps answering while the receipt waits in the queue", responsive_while(0.6) < 0.1)
check("the header says it is printing", label() == "Printing receipt...", label())
sale("100")
check("Total waits: the receipt has not left the Windows queue", any("still printing" in p[2] for p in popups)
      and app.products)
app.wait_devices(10); pump(0.1)
box = errors_box()
check("then an error box says the printer has not taken it", len(box) == 1
      and f"has not taken the receipt for {pos.PRINT_QUEUE_WAIT_S} seconds" in box[0][2], box)
check("...that it was taken out of the queue (it will not print later)",
      "taken out of the Windows queue, so it will not print later" in box[0][2], box[0][2])
check("...and that the cash drawer may not have opened either", "may not have opened either" in box[0][2], box[0][2])
check("the queue is empty: the receipt was deleted from it", not epson.held and len(epson.deleted) == 1,
      (epson.held, epson.deleted))
check("the header says the last receipt did not print", "did not print" in label(), label())
answer["askyesnocancel"] = False
app.finish_sale(); pump(0.1)
check("Total asks; No goes on without it (the sale is saved)", any(p[0] == "ask" for p in popups) and not app.products)
epson.release(); pump(0.1)
check("the printer is fixed: nothing prints by surprise, the drawer stays shut",
      not epson.since(mark) and epson.drawer_opened == 1, (epson.since(mark), epson.drawer_opened))

print("== the paper runs out after the receipt reached the queue")
epson.state = "silent"
pos.PRINT_QUEUE_WAIT_S = 10
threading.Timer(0.4, lambda: setattr(epson, "state", "paper_out")).start()
popups.clear(); t0 = time.monotonic(); app.print_last_receipt(); app.wait_devices(10); pump(0.1)
box = errors_box()
check("it says the printer is out of paper (what Windows says about the job and the printer)",
      len(box) == 1 and "EPSON PRINTER100 is out of paper; the receipt did not print" in box[0][2], box)
check("well before the queue's time limit", time.monotonic() - t0 < 4, time.monotonic() - t0)
check("taken out of the queue", not epson.held and len(epson.deleted) == 2)
epson.release()

print("== the cash drawer's 15 seconds pass while the receipt still waits in the queue")
wait_s = pos.DRAWER_MAX_WAIT_S
pos.DRAWER_MAX_WAIT_S = 0.6
epson.state = "silent"
popups.clear(); mark = epson.mark(); app.print_last_receipt(); app.wait_devices(10); pump(0.1)
box = errors_box()
check("it is taken out of the queue at the drawer's deadline: the drawer stays shut",
      len(box) == 1 and "did not take the receipt within 0.6 seconds" in box[0][2]
      and "the cash drawer stays shut" in box[0][2] and not epson.held, box)
epson.release(); pump(0.1)
check("fixed later: no surprise receipt, no surprise drawer", not epson.since(mark) and epson.drawer_opened == 1)
pos.DRAWER_MAX_WAIT_S = wait_s
pos.PRINT_QUEUE_WAIT_S = 2

print("== normal Windows printing: the job has no id from win32ui, it is found by its name")
s = pos.default_settings(); s["printer"].update(mode="text"); app.apply_settings(s); app.wait_devices(5)
old = sim.Job("gdi", pos.TEXT_JOB_NAME); old.job_id = 5          # an older job of ours, stuck in the queue
epson.held.append((old, None, []))
popups.clear(); mark = epson.mark(); app.print_last_receipt(); app.wait_devices(10); pump(0.1)
check("a printer that works: printed, the older stuck job is not taken for this one",
      len(epson.since(mark)) == 1 and not errors_box() and app.receipt_job is None, popups)
epson.held.clear()
epson.state = "silent"
popups.clear(); app.print_last_receipt(); app.wait_devices(10); pump(0.1)
box = errors_box()
check("a printer that does not take it: found by its name, reported and taken out of the queue",
      len(box) == 1 and "has not taken the receipt" in box[0][2] and not epson.held, (box, epson.held))
epson.release()
app.apply_settings(pos.default_settings()); app.wait_devices(5)

print("== Hardware Setup > Test: a test slip the printer does not take")
epson.state = "silent"
hs = app.open_hardware_setup(); pump(0.1)
hs.test_printer(); app.wait_devices(10); pump(0.1)
check("the result says it was not taken, and why", "could not be printed" in hs.result.cget("text")
      and "has not taken the test slip" in hs.result.cget("text"), hs.result.cget("text"))
epson.release()

print("== Hardware Setup > Status")
real_report = pos.printer_report
pos.printer_report = lambda name: (time.sleep(0.5), real_report(name))[1]    # Windows takes its time
t0 = time.monotonic(); hs.start_printer_status(); took = time.monotonic() - t0
st = hs.status
def report(): return st.text.get("1.0", "end")
check("Status opens at once", took < 0.3, took)
check("it says it is asking Windows", "Asking Windows about EPSON PRINTER100" in report(), report())
check("the window keeps answering meanwhile", responsive_while(0.2) < 0.1)
app.wait_devices(5); pump(0.1)
check("a printer that works: Ready, its driver and port, nothing waiting",
      "What Windows says about it: Ready (no problem reported)" in report() and "Driver: Epson TM-T88V" in report()
      and "Port: USB001" in report() and "Waiting in its Windows queue: nothing" in report()
      and "Windows sees no problem" in report(), report())
epson.state = "paper_out"
st.check(); app.wait_devices(5); pump(0.1)
check("Check again after the paper ran out: Out of paper, receipts cannot print",
      "What Windows says about it: Out of paper" in report()
      and "Receipts cannot print now: EPSON PRINTER100 is out of paper." in report(), report())
epson.state = "silent"
stuck = sim.Job("raw", pos.RAW_JOB_NAME); stuck.job_id = 9; epson.held.append((stuck, b"", None))
st.check(); app.wait_devices(5); pump(0.1)
check("something waits although Windows says Ready: it is listed, and what that means",
      "Waiting in its Windows queue: 1" in report() and "From this register (a receipt or test slip): waiting" in report()
      and "the printer is probably not taking it" in report(), report())
epson.release()
s = pos.default_settings(); s["printer"]["name"] = "POS-80C"; app.apply_settings(s); app.wait_devices(5)
st.check(); app.wait_devices(5); pump(0.1)
check("Windows' generic driver: says it does not report paper or cover problems",
      "This is Windows' generic driver" in report(), report())
s["printer"]["name"] = "EPSON 100"; app.apply_settings(s); app.wait_devices(5)
st.check(); app.wait_devices(5); pump(0.1)
check("a name that is not installed: says so and lists the printers Windows has",
      "is not installed in Windows under this name" in report() and "EPSON PRINTER100" in report(), report())
st.check(); hs.close(); app.wait_devices(5); pump(0.1)
check("closing Hardware Setup closes Status; its late answer is not used", not st.win.winfo_exists() and not errors,
      errors[:1])
pos.printer_report = real_report
app.apply_settings(pos.default_settings()); app.wait_devices(5)

print("== watch_print_job on its own: what Windows can say about a job")
class Win:
    """A win32print whose job goes through the given states, one per GetJob."""
    def __init__(self, states, delete_fails=False):
        self.states, self.delete_fails, self.deleted = list(states), delete_fails, []
    def OpenPrinter(self, name): return "h"
    def ClosePrinter(self, h): pass
    def GetPrinter(self, h, level): return {"Status": 0, "Attributes": 0, "pPortName": "USB001"}
    def GetJob(self, h, job_id, level=1):
        if not self.states: raise OSError(87, "GetJob")
        st = self.states.pop(0)
        if st is None: raise OSError(87, "GetJob")          # gone: sent to the printer
        return {"JobId": job_id, "Status": st, "pStatus": None}
    def SetJob(self, h, job_id, level, info, command):
        if self.delete_fails: raise OSError(5, "SetJob", "Access is denied.")
        self.deleted.append((job_id, command))
real_win = pos.win32print
def watch(win, **kw):
    pos.win32print = win
    try:
        pos.watch_print_job("EPSON PRINTER100", 7, **kw); return None
    except RuntimeError as e:
        return str(e)
    finally:
        pos.win32print = real_win
pos.PRINT_QUEUE_POLL_S = 0.05
check("spooling, printing, then gone: printed", watch(Win([0x8, 0x10, 0x10, None])) is None)
check("printed and kept in the queue ('Keep printed documents'): printed", watch(Win([0x10, 0x80 | 0x2000])) is None)
w = Win([0x2 | 0x10] * 4)
why = watch(w)
check("'Error - Printing' twice in a row: reported and taken out of the queue",
      why and "reports an error" in why and w.deleted == [(7, 5)], (why, w.deleted))
check("one passing error is not reported", watch(Win([0x2, 0x10, None])) is None)
why = watch(Win([0x4]))
check("deleted by someone in the queue: 'taken out ... before it printed'", why and "before it printed" in why, why)
w = Win([0x400] * 4, delete_fails=True)
why = watch(w)
check("Windows refuses to take it out: says it may print later, and how to cancel it",
      why and "may print later" in why and "Printers & scanners" in why, why)
w = Win([0x10] * 12 + [None])
check("with a drawer kick: a job that is already printing at the deadline is not taken out",
      watch(w, kick_deadline=time.monotonic() + 0.1) is None and not w.deleted, w.deleted)
w = Win([0] * 12)
why = watch(w, kick_deadline=time.monotonic() + 0.1)
check("...one still waiting at the deadline is", why and "the cash drawer stays shut" in why and w.deleted, why)
pos.win32print = None
check("no Windows printer information (not Windows): counts as printed, as before",
      pos.watch_print_job("EPSON PRINTER100", 7) is None)
pos.win32print = real_win

app.on_close()
check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED (simulated Windows printing, not the real printers)")
os._exit(0)
