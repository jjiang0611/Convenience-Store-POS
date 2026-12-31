"""An existing Ftransactions.json is added to, never overwritten: not when it is damaged, cut off,
locked or saved with a byte-order mark, and not when the power fails while saving."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(90, exit=True)
import datetime as _dt, importlib.util, json, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pops = []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: pops.append((n, t, m)))(name))
messagebox.askyesno = lambda *a, **k: True
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: types.SimpleNamespace(write=lambda b: None, flush=lambda: None, close=lambda: None))
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

OLD = [{"id": 1, "datetime": "2026-08-27 10:00:00", "products": [{"name": "Item 1", "price": 3.5, "qty": 2}], "total_amount": 7.0, "payment_method": "EBT"},
       {"id": 2, "datetime": "2026-08-27 11:00:00", "products": [{"name": "Item 1", "price": 1.0, "qty": 1}], "total_amount": 1.0}]
root = tk.Tk(); root.withdraw()
app = pos.POSApp(root)
def pump(t=0.6):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def fresh(content):
    """A new folder with this Ftransactions.json (None = no file)."""
    os.chdir(tempfile.mkdtemp()); pops.clear()
    if content is not None:
        open(pos.TRANSACTION_FILE, "wb").write(content)
def ring(price=2.0):
    app.products = [{"name": "Item 1", "price": price, "qty": 1}]; app.update_product_list(); app.finish_sale()
def on_disk(): return open(pos.TRANSACTION_FILE, "rb").read()
def sales(): return json.load(open(pos.TRANSACTION_FILE, encoding="utf-8-sig"))
def errors(): return [p for p in pops if p[0] == "showerror"]

print("== the normal cases")
fresh(None); ring()
check("no file yet: the first sale creates it with sale #1", [t["id"] for t in sales()] == [1] and not errors())
fresh(json.dumps(OLD, indent=4).encode()); ring()
check("file from an older version: added to (2 -> 3 sales), ids continue", [t["id"] for t in sales()] == [1, 2, 3], [t["id"] for t in sales()])
check("...and the old sales are exactly as they were", sales()[:2] == OLD)
fresh(b"\xef\xbb\xbf" + json.dumps(OLD).encode()); ring()
check("file saved with a byte-order mark (old Notepad 'UTF-8'): read, added to, old sales kept", sales()[:2] == OLD and len(sales()) == 3 and not errors(), (len(sales()), errors()))
fresh(b""); ring()
check("empty file (0 bytes, holds no sales): treated as no sales, sale #1 saved", [t["id"] for t in sales()] == [1] and not errors())
fresh(b"  \r\n "); ring()
check("file with only blank space: same", [t["id"] for t in sales()] == [1])

print("== a file that cannot be read is never overwritten")
bad_files = {"cut off in the middle (power cut with the old version)": json.dumps(OLD).encode()[:60],
             "not a list": b'{"id": 1}',
             "garbage": b"\x00\xff\xfe not json at all"}
for label, content in bad_files.items():
    fresh(content)
    app.products = [{"name": "Item 1", "price": 2.0, "qty": 1}]; app.update_product_list(); app.finish_sale()
    check(f"{label}: Total refuses, says why", errors() and errors()[-1][1] == "Sales file cannot be read" and "NOT saved" in errors()[-1][2], pops)
    check(f"{label}: the file is byte for byte unchanged", on_disk() == content)
    check(f"{label}: the cart is kept, so the sale can be saved later", len(app.products) == 1)
    pops.clear(); app.view_report(); pump(0.1)
    check(f"{label}: View Report says so instead of showing an empty report", errors() and [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)] == [])
    pops.clear(); app.delete_last()
    check(f"{label}: Cancel Last says so and changes nothing", errors() and on_disk() == content)

print("== the file is locked or cannot be opened")
fresh(None); os.mkdir(pos.TRANSACTION_FILE)                 # a folder in its place: it cannot be opened as a file
app.products = [{"name": "Item 1", "price": 2.0, "qty": 1}]; app.finish_sale()
check("cannot be opened: refused with a message, nothing written", errors() and os.path.isdir(pos.TRANSACTION_FILE))
os.rmdir(pos.TRANSACTION_FILE)

print("== fixing the file lets sales continue, nothing lost")
fresh(json.dumps(OLD).encode()[:60])
app.products = [{"name": "Item 1", "price": 4.0, "qty": 1}]; app.finish_sale()
check("refused while damaged", errors() and len(app.products) == 1)
open(pos.TRANSACTION_FILE, "w").write(json.dumps(OLD))       # restored from a backup
pops.clear(); app.finish_sale()
check("after restoring the file, the same cart is saved as sale #3, old sales kept", [t["id"] for t in sales()] == [1, 2, 3] and sales()[2]["total_amount"] == 4.0 and sales()[:2] == OLD and not app.products)

print("== the power fails while saving")
fresh(json.dumps(OLD).encode()); before = on_disk()
real_dump = pos.json.dump
def dying_dump(obj, f, **k):
    f.write(json.dumps(obj)[:50]); raise OSError("power failure (simulated)")
pos.json.dump = dying_dump
app.products = [{"name": "Item 1", "price": 9.0, "qty": 1}]; app.finish_sale()
pos.json.dump = real_dump
check("the save fails and says so, the cart is kept", errors() and errors()[-1][1] == "Save Failed" and len(app.products) == 1)
check("the real file is untouched (the half-written copy never replaced it)", on_disk() == before)
check("no half-written temporary file is left behind", not os.path.exists(pos.TRANSACTION_FILE + ".tmp"))
pops.clear(); app.finish_sale()
check("the next try saves normally", [t["id"] for t in sales()] == [1, 2, 3])

print("== warning at start-up, before the first sale")
fresh(b'{"broken": ')
pops.clear(); root2 = tk.Toplevel(root); app2 = pos.POSApp(root2); pump(0.8)
check("opening the app with a damaged file shows the warning straight away", any(p[1] == "Sales file cannot be read" and "cannot be saved until this is fixed" in p[2] for p in errors()), pops)
fresh(json.dumps(OLD).encode()); pops.clear(); root3 = tk.Toplevel(root); app3 = pos.POSApp(root3); pump(0.8)
check("a good file: no warning", not errors(), pops)

print("== the monthly save does not back up a damaged file")
class FakeDT(_dt.datetime):
    @classmethod
    def now(cls, tz=None): return cls(2027, 1, 1, 0, 1, 0)
real_dt = pos.datetime; pos.datetime = FakeDT
fresh(json.dumps(OLD).encode()[:60]); pos.LAST_BACKUP_FILE = "last_backup.json"
try:
    pos._run_monthly_backup(quiet=True); failed = False
except pos.TransactionFileError:
    failed = True
check("monthly save stops with the sales-file error", failed)
check("no backup copy of the damaged file is made, and the month is not marked as done",
      not os.path.exists("transactions_backup_2027-01.json") and pos.get_last_backup_month() is None)
open(pos.TRANSACTION_FILE, "w").write(json.dumps(OLD)); pos.print_report = lambda *a, **k: None
msg = pos._run_monthly_backup(quiet=True)
check("once the file is good again, the monthly save works", msg and os.path.exists("transactions_backup_2027-01.json") and json.load(open("transactions_backup_2027-01.json")) == OLD)
pos.datetime = real_dt
print(f"ALL {n} CHECKS PASSED")
