"""Total saves the sale immediately: no EBT / Debit Card question. Older files stay readable."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(60, exit=True)
import importlib.util, json, os, sys, tempfile, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # these checks are about what the display shows, not threading
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
infos = []; messagebox.showinfo = lambda t, m, **k: infos.append((t, m))
messagebox.showerror = lambda t, m, **k: infos.append(("ERR " + t, m))
messagebox.askyesno = lambda *a, **k: True
class Ser:
    def __init__(s): s.screens, s.cur = [], []
    def write(s, b):
        if b == b"\x0c": s.cur = []; s.screens.append(s.cur)
        else: s.cur.append(b.decode().strip())
    def flush(s): pass
    def close(s): pass
ser = Ser(); pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: ser)
def check(label, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

# a file written by an OLDER version, with payment methods, plus one without
old = [{"id": 1, "datetime": "2026-10-30 17:40:10", "total_amount": 7.0, "payment_method": "EBT",
        "products": [{"name": "Item 1", "price": 3.5, "qty": 2}]},
       {"id": 2, "datetime": "2026-10-31 09:00:00", "total_amount": 2.0,
        "products": [{"name": "Item 1", "price": 2.0, "qty": 1}]}]
json.dump(old, open(pos.TRANSACTION_FILE, "w"))

root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
opened = []
real_top = tk.Toplevel
tk.Toplevel = lambda *a, **k: (opened.append(a), real_top(*a, **k))[1]
app.products = [{"name": "Item 1", "price": 2.49, "qty": 1}, {"name": "Item 2", "price": 1.00, "qty": 3}]
app.update_product_list()
app.finish_sale(); root.update()
tk.Toplevel = real_top
saved = json.load(open(pos.TRANSACTION_FILE))
check("Total opens NO window (no EBT / Debit Card question)", opened == [], opened)
check("sale saved at once as #3", len(saved) == 3 and saved[-1]["id"] == 3)
check("saved sale: id, datetime, products, total only", sorted(saved[-1]) == ["datetime", "id", "products", "total_amount"], sorted(saved[-1]))
check("total is right (2.49 + 3 x 1.00)", abs(saved[-1]["total_amount"] - 5.49) < 1e-9)
check("older sales in the file untouched", saved[:2] == old)
check("no 'Saved' box to close: the total stays on the register with a 'Saved' line",
      not any(i[0] == "Saved" for i in infos) and app.total_label.cget("text") == "Sale #3: $5.49"
      and app.sale_note.cget("text").startswith("Saved. "), (infos, app.total_label.cget("text"), app.sale_note.cget("text")))
check("customer display shows TOTAL $5.49", ser.screens[-1] == ["TOTAL", "$5.49"], ser.screens[-1])
check("cart cleared for the next customer", app.products == [])
app.delete_last()
check("Cancel Last removes the sale", len(json.load(open(pos.TRANSACTION_FILE))) == 2)

# reports with mixed old/new data
txs = pos.normalize_transactions(json.load(open(pos.TRANSACTION_FILE)))
check("old sale still shows its method; the one without shows nothing extra",
      pos.transaction_header(txs[0]).endswith("| EBT") and pos.transaction_header(txs[1]) == "Transaction 2 | 2026-10-31 09:00:00 | Total: $2.00")
check("payment block only when some sale has a method", pos.has_recorded_payments(txs) and not pos.has_recorded_payments(pos.normalize_transactions([dict(old[1])])))
check("summary lists only methods that occur, 'Not recorded' last", pos.payment_summary(txs) == [("EBT", 1, 7.0), ("Not recorded", 1, 2.0)], pos.payment_summary(txs))
# on-screen report for a file with NO payment methods
json.dump([old[1]], open(pos.TRANSACTION_FILE, "w"))
app.view_report(); root.update()
top = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
def walk(w):
    for c in w.winfo_children(): yield c; yield from walk(c)
body = next(w for w in walk(top) if isinstance(w, tk.Text)).get("1.0", "end")
check("on-screen report: no payment block, no 'Not recorded'", "PAYMENT" not in body and "Not recorded" not in body and "EBT" not in body)
check("on-screen report: has monthly and weekly totals", "MONTHLY TOTALS BREAKDOWN" in body and "WEEKLY TOTALS (MONDAY TO SUNDAY)" in body)
check("weekly row is right (Thu Oct 29 .. Sun Nov 01 week)", "Mon Oct 26, 2026 - Sun Nov 01, 2026" in body, body)
top.destroy()
json.dump(old, open(pos.TRANSACTION_FILE, "w"))
app.view_report(); root.update()
top = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
body = next(w for w in walk(top) if isinstance(w, tk.Text)).get("1.0", "end")
check("on-screen report of an older file still has its payment block", "SALES BY PAYMENT METHOD" in body and "EBT" in body and "Not recorded" in body)
print("ALL OK")
