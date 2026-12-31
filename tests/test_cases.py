"""Barcode optional, units-per-case saved, stock received in cases, Add to Cart without a scanner."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(100, exit=True)
import csv, importlib.util, json, os, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox, simpledialog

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
ASKS = []; ANSWERS = []
def fake_ask_quantity(parent, title, message, unit, **k):
    ASKS.append((title, message, dict(k, unit=unit))); return ANSWERS.pop(0)
pos.ask_quantity = fake_ask_quantity
class Ser:
    def __init__(s): s.screens, s.cur = [], []
    def write(s, b):
        if b == b"\x0c": s.cur = []; s.screens.append(s.cur)
        else: s.cur.append(b.decode().rstrip("\r\n"))
    def flush(s): pass
    def close(s): pass
ser = Ser(); pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: ser)
pos.lookup_barcode_name = lambda code, timeout=0: None

n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

print("== catalog file")
check("cases_text", [pos.cases_text(26, 12), pos.cases_text(24, 12), pos.cases_text(12, 12), pos.cases_text(5, 12), pos.cases_text(5, 1), pos.cases_text(5, 0), pos.cases_text(-3, 12)]
      == ["2 cases + 2", "2 cases", "1 case", "0 cases + 5", "", "", ""], [pos.cases_text(26, 12), pos.cases_text(5, 12)])
open("products.csv", "w", newline="", encoding="utf-8").write(
    "id,barcode,name,price,stock,case_size\n"
    "1,,Loose candy,0.25,100,50\n"           # no barcode
    "2,049000028911,Cola,1.25,48,24\n"
    "3,036000291452,Chips,2.25,10,\n"        # no case size yet
    "4,,Mystery,1.00,0,abc\n"                # nonsense case size
    "5,073296021004,Rice,5.99,3,-5\n"        # negative case size
    ",,,,,\n")                                # unusable row (no name)
cat = pos.load_products()
check("rows without a barcode are loaded now", [p["name"] for p in cat] == ["Loose candy", "Cola", "Chips", "Mystery", "Rice"], [p["name"] for p in cat])
check("case size read; blank / nonsense / negative = 0 (unknown)", [p["case_size"] for p in cat] == [50, 24, 0, 0, 0], [p["case_size"] for p in cat])
old = "id,barcode,name,price,stock\n1,049000028911,Cola,1.25,48\n"
open("old.csv", "w").write(old); real = pos.PRODUCTS_FILE; pos.PRODUCTS_FILE = "old.csv"
check("a file from the older version (no case_size column) still loads", pos.load_products()[0]["case_size"] == 0)
pos.PRODUCTS_FILE = real
pos.save_products(cat)
rows = list(csv.DictReader(open("products.csv", newline="", encoding="utf-8-sig")))
check("saved file has the case_size column; unknown is left blank", list(rows[0].keys()) == ["id", "barcode", "name", "price", "stock", "case_size"] and rows[0]["case_size"] == "50" and rows[2]["case_size"] == "" and rows[0]["barcode"] == "", rows[:3])
check("round trip", pos.load_products() == cat)
check("scanning never finds a product that has no barcode", pos.find_product(cat, "") is None and pos.find_product(cat, "   ") is None)
check("scanning still finds the others (12 and 13 digit forms)", pos.find_product(cat, "049000028911")["name"] == "Cola" and pos.find_product(cat, "0049000028911")["name"] == "Cola")
check("new_product without a case size = 0", pos.new_product(cat, "", "X", 1, 0)["case_size"] == 0)

root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def descendants(w):
    for c in w.winfo_children(): yield c; yield from descendants(c)
def toplevels(parent=None): return [w for w in (parent or root).winfo_children() if isinstance(w, tk.Toplevel)]
def button(top, text): return next(b for b in descendants(top) if isinstance(b, tk.Button) and b.cget("text").replace("\n", " ").startswith(text))
def entries(top): return sorted([e for e in descendants(top) if isinstance(e, tk.Entry)], key=lambda e: int(e.grid_info().get("row", 0)))
def labels(top):
    out = []
    for l in descendants(top):
        if isinstance(l, tk.Label):
            tv = str(l.cget("textvariable"))
            out.append(root.getvar(tv) if tv else l.cget("text"))
    return out
def catalog(): return pos.load_products()
def by_name(name): return next(p for p in catalog() if p["name"] == name)

def fill_form(values, then="Save", parent=None):
    """Schedule: when the form opens, put values into barcode/name/price/case/stock and press a button."""
    def go():
        d = toplevels(parent)[-1]
        es = entries(d)
        for e, v in zip(es, values):
            e.delete(0, "end"); e.insert(0, v)
        pump(0.05); button(d, then).invoke()
        if d.winfo_exists(): button(d, "Cancel").invoke()      # a refused save leaves the form open
    root.after(300, go)

print("== New Product form")
before = len(catalog()); popups.clear()
labs = {}
def peek():
    d = toplevels()[-1]; labs["l"] = labels(d)
    es = entries(d)
    for e, v in zip(es, ["", "Bottled water 500ml", "0.99", "24", "3"]): e.delete(0, "end"); e.insert(0, v)
    pump(0.05); button(d, "Save").invoke()
root.after(300, peek)
saved = app.product_form(root)
check("form asks: Barcode (optional), Units in a case, and the stock in cases", all(t in labs["l"] for t in ("Barcode (optional)", "Units in a case", "In stock", "cases")), labs["l"])
check("a product with NO barcode is saved", saved and saved["barcode"] == "" and len(catalog()) == before + 1, popups)
check("units in a case is saved (24)", by_name("Bottled water 500ml")["case_size"] == 24)
check("3 cases x 24 = 72 single units in stock", by_name("Bottled water 500ml")["stock"] == 72, by_name("Bottled water 500ml")["stock"])

popups.clear(); before = len(catalog())
fill_form(["", "No case size given", "1.00", "", "2"]); r = app.product_form(root)
check("units in a case is REQUIRED for a new product (nothing saved, message shown)", r is None and len(catalog()) == before and popups and popups[-1][1] == "Units in a case", popups)
fill_form(["", "Zero case", "1.00", "0", "2"]); popups.clear(); r = app.product_form(root)
check("0 units in a case is refused", r is None and popups and popups[-1][1] == "Units in a case")
fill_form(["", "Bad case", "1.00", "x", "2"]); popups.clear(); r = app.product_form(root)
check("letters as units in a case are refused", r is None and popups and popups[-1][1] == "Units in a case")
fill_form(["", "Bad cases", "1.00", "6", "-1"]); popups.clear(); r = app.product_form(root)
check("negative cases are refused", r is None and popups and popups[-1][1] == "Stock")
fill_form(["", "Single item", "1.00", "1", "10"]); r = app.product_form(root)
check("type 1 for something without cases: 10 cases x 1 = 10 units", r and r["stock"] == 10 and r["case_size"] == 1)
fill_form(["", "Second no-barcode item", "2.00", "6", "0"]); r = app.product_form(root)
check("a second product without a barcode does not clash with the first", r is not None and r["barcode"] == "")
fill_form(["123", "Short barcode", "1.00", "6", "0"]); popups.clear(); r = app.product_form(root)
check("a barcode that is typed must still be long enough", r is None and popups and popups[-1][1] == "Barcode")
fill_form(["049000028911", "Cola again", "1.00", "6", "0"]); popups.clear(); r = app.product_form(root)
check("a barcode already in use is still refused", r is None and popups and popups[-1][1] == "Barcode in use")
fill_form(["8000000000015", "With barcode", "1.99", "12", "2"]); r = app.product_form(root)
check("with a barcode: saved, 2 cases x 12 = 24", r and r["barcode"] == "8000000000015" and r["stock"] == 24 and r["case_size"] == 12)

print("== Edit form")
chips = by_name("Chips")
labs = {}
def edit_peek():
    d = toplevels()[-1]; labs["l"] = labels(d); es = entries(d)
    labs["vals"] = [e.get() for e in es]
    es[2].delete(0, "end"); es[2].insert(0, "2.50"); pump(0.05); button(d, "Save").invoke()
root.after(300, edit_peek); r = app.product_form(root, product=chips)
check("editing shows the stock in single units", "Stock now" in labs["l"] and "units" in labs["l"] and "cases" not in labs["l"] and labs["vals"][4] == "10", labs)
check("old product with unknown case size can still be edited (price) without being forced", r and by_name("Chips")["price"] == 2.5 and by_name("Chips")["case_size"] == 0 and by_name("Chips")["stock"] == 10)
cola = by_name("Cola")
fill_form(["049000028911", "Cola", "1.25", "", "48"]); popups.clear(); r = app.product_form(root, product=cola)
check("but once a case size exists it cannot be blanked", r is None and popups and popups[-1][1] == "Units in a case")
fill_form(["049000028911", "Cola", "1.25", "12", "36"]); r = app.product_form(root, product=cola)
check("case size and stock can be corrected", by_name("Cola")["case_size"] == 12 and by_name("Cola")["stock"] == 36)

print("== Products window: Add Stock in CASES")
app.open_products(); pump(0.3); win = app.products_win
tree = next(w for w in descendants(win) if w.winfo_class() == "Treeview")
def rows(): return [tree.item(i, "values") for i in tree.get_children()]
def select(name):
    iid = next(i for i in tree.get_children() if tree.item(i, "values")[1] == name); tree.selection_set(iid); pump(0.05)
labels = [b.cget("text") for b in descendants(win) if isinstance(b, tk.Button)]
check("buttons say what they act on", labels == ["Add to Cart", "New Product", "Edit Product", "Receive Stock", "Remove Stock", "Delete Product", "Close"], labels)
check("columns say their unit: Price ($), Stock (units), Per case (units), In cases", [tree.heading(c)["text"] for c in tree["columns"]] == ["Barcode", "Name", "Price ($)", "Stock (units)", "Per case (units)", "In cases"])
r = next(r for r in rows() if r[1] == "Cola"); check("Cola row: 36 units = 3 cases", r[3] == "36" and r[4] == "12" and r[5] == "3 cases", r)
r = next(r for r in rows() if r[1] == "Loose candy"); check("no-barcode product row has an empty barcode", r[0] == "" and r[4] == "50" and r[5] == "2 cases")
# known case size: ONE question, in cases
select("Cola"); ASKS.clear(); ANSWERS[:] = [5]; button(win, "Receive Stock").invoke(); pump(0.1)
check("asks only for the number of cases (unit shown: cases)", len(ASKS) == 1 and "CASES" in ASKS[0][1] and "12 units in a case" in ASKS[0][1] and ASKS[0][2]["unit"] == "cases", ASKS)
check("5 cases x 12 = +60 units", by_name("Cola")["stock"] == 36 + 60, by_name("Cola")["stock"])
r = next(r for r in rows() if r[1] == "Cola"); check("list updated: 96 units = 8 cases", r[3] == "96" and r[5] == "8 cases", r)
# unknown case size: asked once, saved, then cases
select("Chips"); ASKS.clear(); ANSWERS[:] = [20, 2]; button(win, "Receive Stock").invoke(); pump(0.1)
check("first time: asks units per case, then cases (units shown next to each)", len(ASKS) == 2 and "fit in one case" in ASKS[0][1] and ASKS[0][2]["unit"] == "units in a case" and "CASES" in ASKS[1][1] and "20 units in a case" in ASKS[1][1] and ASKS[1][2]["unit"] == "cases", ASKS)
check("the case size is saved (20) and stock is +40", by_name("Chips")["case_size"] == 20 and by_name("Chips")["stock"] == 10 + 40, by_name("Chips"))
select("Chips"); ASKS.clear(); ANSWERS[:] = [1]; button(win, "Receive Stock").invoke(); pump(0.1)
check("next time it is not asked again", len(ASKS) == 1 and by_name("Chips")["stock"] == 50 + 20)
select("Mystery"); ASKS.clear(); ANSWERS[:] = [None]; button(win, "Receive Stock").invoke(); pump(0.1)
check("cancel at the case-size question: nothing changes", by_name("Mystery")["case_size"] == 0 and by_name("Mystery")["stock"] == 0 and len(ASKS) == 1)
select("Mystery"); ASKS.clear(); ANSWERS[:] = [6, None]; button(win, "Receive Stock").invoke(); pump(0.1)
check("case size answered, cases cancelled: case size kept, stock unchanged", by_name("Mystery")["case_size"] == 6 and by_name("Mystery")["stock"] == 0)

print("== Add to Cart without a scanner")
select("Loose candy"); popups.clear(); stock0 = by_name("Loose candy")["stock"]
button(win, "Add to Cart").invoke(); button(win, "Add to Cart").invoke(); pump(0.1)
check("two presses -> one cart line of quantity 2", len(app.products) == 1 and app.products[0]["name"] == "Loose candy" and app.products[0]["qty"] == 2 and app.products[0]["price"] == 0.25, app.products)
check("the line is tied to the product (so stock follows) and has no barcode", app.products[0]["product_id"] == by_name("Loose candy")["id"] and app.products[0]["barcode"] == "")
check("customer display shows the name and the price", ser.screens[-1][0].startswith("Loose candy") and "x2" in ser.screens[-1][1], ser.screens[-1])
lab = next(l for l in descendants(win) if isinstance(l, tk.Label) and l.cget("text").startswith("Added"))
check("window says what was added and how many are in the cart", lab.cget("text") == "Added Loose candy.  Cart: 2 item(s), $0.50", lab.cget("text"))
select("Cola"); button(win, "Add to Cart").invoke(); pump(0.1)
check("another product joins the same cart", [l["name"] for l in app.products] == ["Loose candy", "Cola"])
tree.selection_set(()); popups.clear(); button(win, "Add to Cart").invoke(); pump(0.1)
check("nothing selected: asks to click a product, cart unchanged", popups and popups[-1][2].startswith("Click a product") and len(app.products) == 2)
win.destroy(); pump(0.2)
cola_stock = by_name("Cola")["stock"]
app.finish_sale(); pump(0.1)
check("finishing the sale takes the units out of stock (2 candy, 1 cola)", by_name("Loose candy")["stock"] == stock0 - 2 and by_name("Cola")["stock"] == cola_stock - 1, (by_name("Loose candy")["stock"], by_name("Cola")["stock"]))
tx = json.load(open(pos.TRANSACTION_FILE))[-1]
check("the sale record names the items", [l["name"] for l in tx["products"]] == ["Loose candy", "Cola"] and tx["total_amount"] == 0.5 + 1.25)
app.delete_last(); pump(0.1)
check("Cancel Last puts the stock back", by_name("Loose candy")["stock"] == stock0 and by_name("Cola")["stock"] == cola_stock)

print("== miscellaneous items by typed price still work")
for ch in "175": app.button_press(ch)
app.add_product(); pump(0.1)
check("typed price -> 'Item N' in the cart, no product needed", app.products and app.products[-1]["name"].startswith("Item") and app.products[-1]["price"] == 1.75 and "product_id" not in app.products[-1])
print(f"ALL {n} CHECKS PASSED")
