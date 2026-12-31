"""The monthly save inside the RUNNING register: quiet, automatic at the month change, visible in the header."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(90, exit=True)
import datetime as _dt, importlib.util, json, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
work = tempfile.mkdtemp(); os.chdir(work)

class FakeDT(_dt.datetime):
    _now = _dt.datetime(2026, 11, 30, 23, 58, 0)
    @classmethod
    def now(cls, tz=None): return cls._now
pos.datetime = FakeDT
def set_clock(y, mo, d, h=0, mi=0, s=0): FakeDT._now = _dt.datetime(y, mo, d, h, mi, s)

popups, viewers = [], []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
messagebox.askyesno = lambda *a, **k: popups.append(("ask", a)) or True
real_system = os.system
os.system = lambda cmd: viewers.append(cmd) or 0
class Ser:
    def write(s, b): pass
    def flush(s): pass
    def close(s): pass
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: Ser())
pos.MONTHLY_CHECK_MS = 150           # "once a minute" in real life; fast here

def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)
def pump(t):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def files(prefix): return sorted(f for f in os.listdir(".") if f.startswith(prefix))
def header(): return app.monthly_label.cget("text")

DATA = [{"id": 1, "datetime": "2026-11-20 10:00:00", "total_amount": 5.0,
         "products": [{"name": "Milk", "price": 5.0, "qty": 1}]},
        {"id": 2, "datetime": "2026-11-30 23:30:00", "total_amount": 2.5,
         "products": [{"name": "Gum", "price": 2.5, "qty": 1}]}]
json.dump(DATA, open(pos.TRANSACTION_FILE, "w"))
open(pos.PRODUCTS_FILE, "w").write("id,barcode,name,price,stock\n1,0123456789012,Cola,1.50,10\n")
json.dump({"last_backup_month": "2026-11", "last_backup_time": "2026-11-02 09:00:00"}, open(pos.LAST_BACKUP_FILE, "w"))

print("A. register open late on Nov 30, November already saved")
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
pump(0.6)
check("no pop-up at start-up (nothing to do)", popups == [], popups)
check("header says when the last monthly save was", header() == "Last monthly save: Nov 02, 2026", header())
check("no new files", files("transactions_backup_") == [] and files("financial_report_") == [])

print("B. a sale is in progress, then the clock passes midnight into December")
app.entry.focus_force(); root.update()
app.products.append({"name": "Chips", "price": 2.25, "qty": 1})
app.current_input.set("12") if hasattr(app, "current_input") else None
cart_before = list(app.products)
set_clock(2026, 12, 1, 0, 0, 20)
t0 = time.time()
pump(0.6)
check("backup of the transaction file made by itself", files("transactions_backup_") == ["transactions_backup_2026-12.json"], files("transactions_backup_"))
check("backup content equals the data file", json.load(open("transactions_backup_2026-12.json")) == DATA)
check("product list backed up too", files("products_backup_") == ["products_backup_2026-12.csv"])
pdfs = files("financial_report_")
check("a PDF report was saved", len(pdfs) == 1 and os.path.getsize(pdfs[0]) > 1000, pdfs)
check("NO pop-up appeared while the register was in use", popups == [], popups)
check("PDF viewer was NOT launched", viewers == [], viewers)
check("the sale in progress is untouched", app.products == cart_before)
mark = json.load(open(pos.LAST_BACKUP_FILE))
check("last_backup.json updated (month and time)", mark == {"last_backup_month": "2026-12", "last_backup_time": "2026-12-01 00:00:20"}, mark)
check("header now shows the new save date", header() == "Last monthly save: Dec 01, 2026", header())
check("header colour is the normal grey", app.monthly_label.cget("fg") == pos.MUTED)

print("C. later minutes: no second backup")
set_clock(2026, 12, 1, 0, 5, 0); pump(0.6)
set_clock(2026, 12, 20, 15, 0, 0); pump(0.6)
check("still exactly one backup + one PDF", len(files("transactions_backup_")) == 1 and len(files("financial_report_")) == 1)

print("D. January: the PDF cannot be written -> visible in header, no pop-up, month NOT marked done, retried later")
real_canvas = pos.canvas
class Boom:
    def Canvas(*a, **k): raise OSError("disk full")
pos.canvas = Boom
set_clock(2027, 1, 1, 0, 0, 5); pump(0.6)
check("header shows the failure in red", header() == "Monthly save FAILED - will retry" and app.monthly_label.cget("fg") == pos.RED, header())
check("no pop-up for the failure", popups == [], popups)
check("January NOT marked done", json.load(open(pos.LAST_BACKUP_FILE))["last_backup_month"] == "2026-12")
pos.canvas = real_canvas
pump(0.6)
check("not retried before the wait is over", header().startswith("Monthly save FAILED"))
app.monthly_retry_at = 0; pump(0.6)
check("retry succeeds after the wait", header() == "Last monthly save: Jan 01, 2027", header())
check("January backup + PDF exist", "transactions_backup_2027-01.json" in files("transactions_backup_") and len(files("financial_report_")) == 2, files("financial_report_"))
check("still no pop-up and no viewer", popups == [] and viewers == [])

print("E. no data file at all (new store): nothing happens, nothing breaks")
os.remove(pos.TRANSACTION_FILE)
set_clock(2027, 2, 1, 0, 1, 0); pump(0.6)
check("no backup, no pop-up, header unchanged", header() == "Last monthly save: Jan 01, 2027" and popups == [], (header(), popups))
root.destroy()

print("F. start-up keeps its pop-up and opens the PDF")
json.dump(DATA, open(pos.TRANSACTION_FILE, "w"))
set_clock(2027, 3, 4, 8, 0, 0); popups.clear(); viewers.clear()
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root); pump(0.9)
check("start-up pop-up 'Monthly Backup' shown", any(p[0] == "showinfo" and p[1] == "Monthly Backup" and "March 2027" in p[2] for p in popups), popups)
check("pop-up lists the PDF too", any(".pdf" in p[2] for p in popups if p[1] == "Monthly Backup"))
check("PDF viewer launched at start-up", len(viewers) == 1 and "financial_report_" in viewers[0], viewers)
check("header updated after the start-up save", header() == "Last monthly save: Mar 04, 2027", header())
root.destroy()

print("G. start-up failure: error pop-up (as before), header red, retried quietly later")
popups.clear(); viewers.clear()
pos.canvas = Boom
set_clock(2027, 4, 2, 8, 0, 0)
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root); pump(0.9)
check("error pop-up shown at start-up", any(p[0] == "showerror" and p[1] == "Monthly Backup Failed" for p in popups), popups)
check("header red", header().startswith("Monthly save FAILED"))
pos.canvas = real_canvas; popups.clear(); app.monthly_retry_at = 0; pump(0.6)
check("quiet retry fixes it, no pop-up", header() == "Last monthly save: Apr 02, 2027" and popups == [], (header(), popups))
root.destroy()

print("H. how long does the save block the register? (20,000 sales)")
big = [{"id": i + 1, "datetime": f"2026-{1 + i % 12:02d}-{1 + i % 28:02d} 10:00:00", "total_amount": 3.5,
        "products": [{"name": "Item", "price": 3.5, "qty": 1}]} for i in range(20000)]
json.dump(big, open(pos.TRANSACTION_FILE, "w"))
set_clock(2027, 5, 1, 0, 0, 1)
t0 = time.time(); status = pos.monthly_backup_and_report(quiet=True); dt = time.time() - t0
check(f"saved 20,000 sales in {dt:.1f}s", status[0] == "done")
print("ALL OK")
os.system = real_system
