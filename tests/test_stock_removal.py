"""Removing destroyed stock (units or cases, with a reason, logged) and a unit next to every number."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(110, exit=True)
import csv, datetime as _dt, importlib.util, json, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # checks what the display shows, not threading
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
popups = []
messagebox.showinfo = lambda t, m, **k: popups.append(("info", t, m))
messagebox.showwarning = lambda t, m, **k: popups.append(("warning", t, m))
messagebox.showerror = lambda t, m, **k: popups.append(("error", t, m))
messagebox.askyesno = lambda t, m, **k: True
class Ser:
    def write(s, b): pass
    def flush(s): pass
    def close(s): pass
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: Ser())
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

open("products.csv", "w", newline="", encoding="utf-8").write(
    "id,barcode,name,price,stock,case_size\n"
    "1,049000028911,Cola 12 oz,1.25,96,24\n"
    "2,083783375213,Whole Milk 1 gal,3.99,26,6\n"
    "3,,Loose candy,0.25,0,50\n"
    "4,028400090315,Potato Chips,2.25,40,\n"
    "5,,Deli sandwich,5.50,12,1\n")
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def descendants(w):
    for c in w.winfo_children(): yield c; yield from descendants(c)
def kids(w): return [c for c in w.winfo_children() if isinstance(c, tk.Toplevel)]
def shown(l):
    tv = str(l.cget("textvariable")); return root.getvar(tv) if tv else l.cget("text")
def texts(top): return [shown(l) for l in descendants(top) if isinstance(l, tk.Label)]
def button(top, text): return next(b for b in descendants(top) if isinstance(b, tk.Button) and b.cget("text").replace("\n", " ").startswith(text))
def entry(top): return next(e for e in descendants(top) if isinstance(e, tk.Entry))
def radio(top, text): return next(r for r in descendants(top) if isinstance(r, tk.Radiobutton) and r.cget("text") == text)
def info(top):
    return next(shown(l) for l in descendants(top) if isinstance(l, tk.Label) and str(l.cget("textvariable")) and l.cget("wraplength") and l.cget("height") == 2)
def by_name(name): return next(p for p in pos.load_products() if p["name"] == name)
def log_rows(): return list(csv.DictReader(open(pos.STOCK_LOG_FILE, newline="", encoding="utf-8-sig"))) if os.path.exists(pos.STOCK_LOG_FILE) else []
def drive(fn, parent, delay=300):
    def go():
        d = kids(parent)[-1]; fn(d)
        if d.winfo_exists(): button(d, "Cancel").invoke()
    root.after(delay, go)
def type_amount(d, text):
    e = entry(d); e.delete(0, "end"); e.insert(0, text); pump(0.05)

print("== the number box shows its unit right next to the entry")
rec = {}
def simple(d):
    e = entry(d); lbl = next(l for l in descendants(d) if isinstance(l, tk.Label) and shown(l) == "cases")
    rec["same_row"] = e.grid_info()["row"] == lbl.grid_info()["row"] and int(lbl.grid_info()["column"]) == int(e.grid_info()["column"]) + 1
    rec["blank"] = info(d); type_amount(d, "0"); rec["zero"] = info(d); type_amount(d, "abc"); rec["abc"] = info(d)
    type_amount(d, "2.5"); rec["dec"] = info(d); type_amount(d, "-3"); rec["neg"] = info(d)
    button(d, "Add").invoke(); rec["still_open"] = d.winfo_exists()          # refused: must stay open
    type_amount(d, "5"); rec["good"] = info(d); button(d, "Add").invoke()
root.after(300, lambda: simple(kids(root)[-1]))
got = pos.ask_quantity(root, "Add stock", "How many CASES?", "cases", ok_text="Add", preview=lambda k, u: f"= {k * 24} units")
check("'cases' is written in the same row, directly right of the entry", rec["same_row"])
check("blank, 0, letters, decimals, negatives are refused with a message in that unit",
      rec["blank"] == "Type a whole number of cases." and all(rec[k] == "The amount must be a whole number of cases, 1 or more." for k in ("zero", "abc", "dec", "neg")), rec)
check("OK with a bad amount does not close the box", rec["still_open"])
check("a good amount shows what it comes to and returns the number", rec["good"] == "= 120 units" and got == 5, (rec["good"], got))
root.after(300, lambda: kids(root)[-1].event_generate("<Escape>")); check("Esc cancels: None", pos.ask_quantity(root, "t", "m", "cases") is None)
drive(lambda d: (type_amount(d, "4"), button(d, "OK").invoke()), root); check("Enter/OK with only a unit: plain number", pos.ask_quantity(root, "t", "m", "units in a case") == 4)

print("== choose units or cases, and a reason")
rec = {}
def full(d):
    rec["radios"] = [r.cget("text") for r in descendants(d) if isinstance(r, tk.Radiobutton)]
    rec["default"] = d.getvar(str(radio(d, "units").cget("variable")))
    type_amount(d, "27"); rec["27u"] = info(d)
    radio(d, "cases").invoke(); type_amount(d, "5"); rec["5c"] = info(d)
    type_amount(d, "4"); rec["4c"] = info(d)
    radio(d, "Expired").invoke(); button(d, "Remove").invoke()
lim = lambda u: (26 if u == "units" else 26 // 6, "Only 26 units in stock (4 cases + 2).")
root.after(300, lambda: full(kids(root)[-1]))
got = pos.ask_quantity(root, "Remove stock", "m", "units", limit=lim, choices=["units", "cases"], reasons=pos.REMOVAL_REASONS,
                       preview=lambda k, u: f"= {k if u == 'units' else k * 6} units destroyed", ok_text="Remove")
check("radio buttons for units and cases and all four reasons", rec["radios"] == ["units", "cases"] + list(pos.REMOVAL_REASONS), rec["radios"])
check("units is the default unit", rec["default"] == "units")
check("more than the stock is refused, in units and in cases", rec["27u"] == "Only 26 units in stock (4 cases + 2)." and rec["5c"] == "Only 26 units in stock (4 cases + 2).", rec)
check("4 cases is allowed and shown in units", rec["4c"] == "= 24 units destroyed", rec["4c"])
check("returns (number, unit, reason)", got == (4, "cases", "Expired"), got)

print("== Remove Stock in the Products window")
app.open_products(); pump(0.3); win = app.products_win
tree = next(w for w in descendants(win) if w.winfo_class() == "Treeview")
def select(name): tree.selection_set(next(i for i in tree.get_children() if tree.item(i, "values")[1] == name)); pump(0.05)
def row(name): return next(tree.item(i, "values") for i in tree.get_children() if tree.item(i, "values")[1] == name)
def note(): return next(shown(l) for l in descendants(win) if isinstance(l, tk.Label) and l.cget("fg") == pos.GREEN and l.cget("font") and shown(l) and "Stock:" in shown(l) or False) if any("Stock:" in shown(l) for l in descendants(win) if isinstance(l, tk.Label)) else ""
check("there is a Remove Stock button", button(win, "Remove Stock") is not None)
# 3 broken bottles
select("Cola 12 oz")
drive(lambda d: (type_amount(d, "3"), button(d, "Remove").invoke()), win)
button(win, "Remove Stock").invoke(); pump(0.2)
check("3 units removed: 96 -> 93", by_name("Cola 12 oz")["stock"] == 93, by_name("Cola 12 oz")["stock"])
check("the list shows it in units and in cases", row("Cola 12 oz")[3] == "93" and row("Cola 12 oz")[5] == "3 cases + 21", row("Cola 12 oz"))
check("the window says what happened, with units", any("Removed 3 units (Broken / dropped) from Cola 12 oz.  Stock: 93 units" == shown(l) for l in descendants(win) if isinstance(l, tk.Label)))
r = log_rows()
check("a record was written: when, what, how much, why, before and after", len(r) == 1 and r[0]["name"] == "Cola 12 oz" and r[0]["units_removed"] == "3" and r[0]["entered_as"] == "3 units" and r[0]["reason"] == "Broken / dropped" and r[0]["stock_before"] == "96" and r[0]["stock_after"] == "93" and r[0]["product_id"] == "1" and r[0]["barcode"] == "049000028911" and len(r[0]["datetime"]) == 19, r)
# 1 case, expired
select("Cola 12 oz")
drive(lambda d: (radio(d, "cases").invoke(), type_amount(d, "1"), radio(d, "Expired").invoke(), button(d, "Remove").invoke()), win)
button(win, "Remove Stock").invoke(); pump(0.2)
r = log_rows()
check("1 case = 24 units removed, reason Expired", by_name("Cola 12 oz")["stock"] == 69 and len(r) == 2 and r[1]["units_removed"] == "24" and r[1]["entered_as"] == "1 cases" and r[1]["reason"] == "Expired" and r[1]["stock_before"] == "93" and r[1]["stock_after"] == "69", r[-1])
raw = open(pos.STOCK_LOG_FILE, "rb").read()
check("one header line and one byte-order mark only", raw.count(b"datetime,product_id") == 1 and raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\xef\xbb\xbf") == 1)
# too many
select("Whole Milk 1 gal"); seen = {}
def too_many(d):
    type_amount(d, "27"); seen["m"] = info(d); button(d, "Remove").invoke(); seen["open"] = d.winfo_exists()
drive(too_many, win)
button(win, "Remove Stock").invoke(); pump(0.2)
check("more than the stock: refused with a message, box stays open", seen["m"] == "Only 26 units in stock (4 cases + 2)." and seen["open"])
check("nothing removed, nothing logged", by_name("Whole Milk 1 gal")["stock"] == 26 and len(log_rows()) == 2)
# cancel
drive(lambda d: type_amount(d, "2"), win); button(win, "Remove Stock").invoke(); pump(0.2)
check("Cancel changes nothing", by_name("Whole Milk 1 gal")["stock"] == 26 and len(log_rows()) == 2)
# everything
drive(lambda d: (type_amount(d, "26"), button(d, "Remove").invoke()), win); button(win, "Remove Stock").invoke(); pump(0.2)
check("the whole stock can be removed (26 -> 0)", by_name("Whole Milk 1 gal")["stock"] == 0 and len(log_rows()) == 3)
# nothing left
popups.clear(); button(win, "Remove Stock").invoke(); pump(0.1)
check("nothing left to remove: told so, no box", popups and popups[-1][1] == "Remove stock" and "0 units in stock" in popups[-1][2] and not kids(win))
# product with no case size: units only
select("Potato Chips"); opts = {}
drive(lambda d: opts.update(r=[x.cget("text") for x in descendants(d) if isinstance(x, tk.Radiobutton)][:2], m=[shown(l) for l in descendants(d) if isinstance(l, tk.Label)][0]), win)
button(win, "Remove Stock").invoke(); pump(0.2)
check("no case size known: only 'units' is offered", opts["r"][0] == "units" and "cases" not in opts["r"], opts)
check("the box says how much is in stock now, in units", "40 units in stock now" in opts["m"], opts["m"])
# nothing selected
tree.selection_set(()); popups.clear(); button(win, "Remove Stock").invoke(); pump(0.1)
check("nothing selected: asks to click a product", popups and popups[-1][2].startswith("Click a product"))
# record cannot be written
real_log = pos.STOCK_LOG_FILE; os.mkdir("blocked"); pos.STOCK_LOG_FILE = "blocked"      # a folder: cannot be opened as a file
select("Deli sandwich"); popups.clear()
drive(lambda d: (type_amount(d, "2"), button(d, "Remove").invoke()), win); button(win, "Remove Stock").invoke(); pump(0.2)
check("record cannot be saved: stock is reduced and the user is warned", by_name("Deli sandwich")["stock"] == 10 and popups and popups[-1][0] == "warning" and "Removal record" == popups[-1][1], popups)
pos.STOCK_LOG_FILE = real_log
# a sale afterwards still works from the reduced number
select("Cola 12 oz"); button(win, "Add to Cart").invoke(); win.destroy(); pump(0.2); app.finish_sale(); pump(0.1)
check("selling from the reduced stock continues from it (69 -> 68)", by_name("Cola 12 oz")["stock"] == 68, by_name("Cola 12 oz")["stock"])

print("== a unit next to every number")
labs = {}
def newform(d):
    labs["a"] = texts(d); es = [e for e in descendants(d) if isinstance(e, tk.Entry)]
    es_sorted = sorted(es, key=lambda e: int(e.grid_info()["row"]))
    es_sorted[3].insert(0, "24"); es_sorted[4].delete(0, "end"); es_sorted[4].insert(0, "3"); pump(0.05); labs["b"] = texts(d)
drive(newform, root); app.product_form(root)
check("new product: '$ per unit', 'units per case', 'cases'", all(t in labs["a"] for t in ("$ per unit", "units per case", "cases")), labs["a"])
check("and the cases come to units as it is typed: cases  (= 72 units)", "cases  (= 72 units)" in labs["b"], labs["b"])
def editform(d): labs["e"] = texts(d)
drive(editform, root); app.product_form(root, product=by_name("Cola 12 oz"))
check("edit product: stock is in 'units', price '$ per unit'", "units" in labs["e"] and "cases" not in labs["e"] and "$ per unit" in labs["e"] and "units per case" in labs["e"], labs["e"])
price_row = app.entry.master
check("register price box has a '$' right before it", any(isinstance(c, tk.Label) and c.cget("text") == "$" for c in price_row.winfo_children()))
for ch in "249": app.button_press(ch)
check("typing a price still shows the digits in that box", app.entry.get() == "2.49", app.entry.get())

print("== the monthly backup keeps the removal record")
class FakeDT(_dt.datetime):
    @classmethod
    def now(cls, tz=None): return cls(2026, 12, 5, 9, 0, 0)
pos.datetime = FakeDT; pos.print_report = lambda *a, **k: None
json.dump([{"id": 1, "datetime": "2026-11-20 10:00:00", "total_amount": 5.0, "products": []}], open(pos.TRANSACTION_FILE, "w"))
msg = pos._run_monthly_backup(quiet=True)
check("copied as stock_removed_backup_YYYY-MM.csv, identical, and named in the message", os.path.exists("stock_removed_backup_2026-12.csv") and open("stock_removed_backup_2026-12.csv", "rb").read() == open(pos.STOCK_LOG_FILE, "rb").read() and "stock_removed_backup_2026-12.csv" in msg, msg)
print(f"ALL {n} CHECKS PASSED")
