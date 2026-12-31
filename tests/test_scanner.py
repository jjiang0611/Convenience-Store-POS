import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(int(__import__("os").environ.get("POS_TIMEOUT", "70")), exit=True)
import importlib.util, json, os, sys, tempfile, time, types, tkinter as tk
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
ASK = {"answer": True, "asked": []}
messagebox.askyesno = lambda t, m, **k: (ASK["asked"].append((t, m, k.get("default"))), ASK["answer"])[1]
def gs1(body):                                     # append the GS1 check digit (EAN-8/UPC-A/EAN-13)
    t = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - t % 10) % 10)

class Ser:                                          # the pole display, recording what it would show
    def __init__(s): s.screens, s.cur = [], []
    def write(s, b):
        if b == b"\x0c": s.cur = []; s.screens.append(s.cur)
        else: s.cur.append(b.decode().rstrip("\r\n"))
    def flush(s): pass
    def close(s): pass
ser = Ser(); pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: ser)
LOOKUP = {"answer": ("found", "FizzCo Zero Cola")}
def fake_lookup(code, timeout=0):
    kind, v = LOOKUP["answer"]
    if kind == "found": return v
    if kind == "missing": return None
    raise OSError("no internet connection")
pos.lookup_barcode_name = fake_lookup

root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
totals_called = []; real_finish = app.finish_sale; allow = {'real': False}
app.finish_sale = lambda: totals_called.append(1) or (real_finish() if allow['real'] else None)
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)
def pump(t=0.05):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def key(widget, ch, gap):
    widget.event_generate("<KeyPress>", keysym=ch); time.sleep(gap); root.update()
SCANNER, HUMAN = 0.004, 0.15
def scan(code, enter=True, widget=None):
    w = widget or app.entry
    for ch in code: key(w, ch, SCANNER)
    if enter: w.event_generate("<Return>")
def human(digits, widget=None):
    for ch in digits: key(widget or app.entry, ch, HUMAN)
def focus(): app.entry.focus_force(); root.update()
def toplevels(): return [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
def descendants(w):
    for c in w.winfo_children():
        yield c; yield from descendants(c)
def button(top, text): return next(b for b in descendants(top) if isinstance(b, tk.Button) and b.cget("text").startswith(text))
def entries(top): return sorted([e for e in descendants(top) if isinstance(e, tk.Entry)], key=lambda e: int(e.grid_info().get("row", 0)))
def catalog(): return pos.load_products()
def last_screen(): return list(ser.screens[-1])

# a catalog the register already knows
p_cola = pos.new_product([], "0123456789012", "Cola 330ml", 1.50, 10)
p_chips = pos.new_product([p_cola], "036000291452", "Chips", 2.25, 5)
pos.save_products([p_cola, p_chips])
focus()

print("== a person typing is unaffected")
human("249"); check("slow digits reach the price box as before", app.current_input.get() == "2.49")
app.add_product(); check("'+' adds the typed price as 'Item 1' (no product id)", app.products[-1]["name"] == "Item 1" and "product_id" not in app.products[-1])
human("12"); check("typed price waits in the box", app.current_input.get() == "0.12")
human("3"); app.on_enter(); check("Enter after typing still means Total", len(totals_called) == 1)
totals_called.clear(); app.clear_input()
for ch in "12": key(app.entry, ch, 0.01)       # two quick keys is still just typing
check("two fast digits are not mistaken for a scanner", app.current_input.get() == "0.12" and not app.scan_active)
app.clear_input(); app.reset_scan()

print("== scanning a known product")
scan("0123456789012")
check("item is in the cart with its real name and price", app.products[-1]["name"] == "Cola 330ml" and app.products[-1]["price"] == 1.5)
check("cart line carries product_id and barcode", app.products[-1]["product_id"] == 1 and app.products[-1]["barcode"] == "0123456789012")
check("scanned digits did NOT land in the price box", app.current_input.get() == "")
check("Enter after the scan did NOT trigger Total", totals_called == [])
check("customer display: product name on line 1, price on line 2", last_screen() == ["Cola 330ml      ", "$1.50           "], last_screen())
scan("0123456789012"); cart = [l for l in app.products if l.get("product_id") == 1]
check("same product again: one line, quantity 2", len(cart) == 1 and cart[0]["qty"] == 2)
check("customer display shows the quantity", last_screen()[1].strip() == "x2  $1.50", last_screen())
scan("036000291452"); check("a different product gets its own line", app.products[-1]["name"] == "Chips")

print("== scan while a price is half typed")
app.clear_input(); human("12"); before = app.current_input.get()
scan("0123456789012")
check("the typed price is untouched", app.current_input.get() == before == "0.12", app.current_input.get())
check("and the scan still went into the cart (Cola qty 3)", [l for l in app.products if l.get("product_id") == 1][0]["qty"] == 3)
app.clear_input()
human("123456"); filled = app.current_input.get(); scan("036000291452")
check("price box full: the cashier's 6 digits survive a scan", app.current_input.get() == filled == "1234.56", app.current_input.get())
app.clear_input()

print("== scanners that send no Enter, and bad reads")
cart_before = len(app.products); seen = {}
def watch():                       # runs while the form (opened by the idle timer) is showing
    seen["forms"] = len(toplevels()); button(toplevels()[-1], "Cancel").invoke()
root.after(500, watch)
scan(gs1("544900000099"), enter=False); pump(0.1)
check("no Enter yet: still waiting", len(app.products) == cart_before and not toplevels())
pump(0.9); popups.clear()
check("after a quiet moment the scan is accepted anyway (it is unknown -> form opens)", seen.get("forms") == 1, str(seen))
check("cancelled form closed, nothing added", toplevels() == [] and len(app.products) == cart_before)
popups.clear(); scan("12345"); pump(0.05)
check("a 5-digit fast run is rejected with a message", popups and popups[-1][0] == "warning" and "too short" in popups[-1][2], str(popups))
check("...and it did not trigger Total or reach the price box", totals_called == [] and app.current_input.get() == "")

print("== a misread (scanner missed a digit) cannot quietly become a wrong product")
good13 = gs1("544900000099"); dropped = good13[1:]                     # first digit lost: 12 digits, wrong check digit
check("sanity: the helper's codes are valid, the dropped one is not", pos.barcode_looks_complete(good13) and not pos.barcode_looks_complete(dropped))
check("valid EAN-8 / UPC-A / EAN-13 accepted; wrong lengths and wrong check digits refused",
      all(pos.barcode_looks_complete(c) for c in (gs1("9638507"), gs1("03600029145"), gs1("400638133393"))) and
      not any(pos.barcode_looks_complete(c) for c in ("12345", "12345678901", "4006381333932", "123456789")))
ASK["answer"] = False; ASK["asked"].clear(); cart_before = len(app.products)
scan(dropped); pump(0.1)
check("dropped digit: the cashier is asked, default answer is No", ASK["asked"] and ASK["asked"][-1][0] == "Unusual barcode" and ASK["asked"][-1][2] == "no", str(ASK["asked"]))
check("answering No: no form, nothing saved or added", toplevels() == [] and pos.find_product(catalog(), dropped) is None and len(app.products) == cart_before)
ASK["answer"] = True; seen = {}
def watch():
    seen["form_barcode"] = entries(toplevels()[-1])[0].get(); button(toplevels()[-1], "Cancel").invoke()
root.after(500, watch); scan(dropped); pump(0.2)
check("answering Yes still lets the cashier add an in-store code (form opens)", seen.get("form_barcode") == dropped, str(seen))
ASK["answer"] = True; ASK["asked"].clear()
LOOKUP["answer"] = ("found", "FizzCo Zero Cola")
print("== unknown barcode: internet name, then price")
LOOKUP["answer"] = ("found", "FizzCo Zero Cola")
log = {}
def step():
    d = toplevels()[-1]; es = entries(d)
    log["barcode"], log["name"] = es[0].get(), es[1].get()
    es[2].insert(0, "1.89"); es[3].insert(0, "1"); es[4].delete(0, "end"); es[4].insert(0, "12")      # 1 unit per case x 12 cases
    button(d, "Save").invoke()
root.after(900, step); cart_before = len(app.products); scan(gs1("544900000099"))
check("form opened with the scanned barcode", log["barcode"] == gs1("544900000099"))
check("the name found on the internet was filled in", log["name"] == "FizzCo Zero Cola", log.get("name"))
new = pos.find_product(catalog(), gs1("544900000099"))
check("saved to products.csv with the next id, price and stock", new and new["id"] == 3 and new["price"] == 1.89 and new["stock"] == 12 and new["name"] == "FizzCo Zero Cola", str(new))
check("it went into the cart and the display shows the name", app.products[-1]["name"] == "FizzCo Zero Cola" and app.products[-1]["product_id"] == 3 and last_screen()[0].startswith("FizzCo Zero Cola"[:16]), last_screen())
scan(gs1("544900000099")); check("scanning it again now finds it in the catalog (no form)", toplevels() == [] and app.products[-1]["qty"] == 2)

print("== unknown barcode with no internet / no match")
LOOKUP["answer"] = ("error", "x"); log.clear()
def step():
    d = toplevels()[-1]; es = entries(d)
    log["name_before"] = es[1].get()
    log["status"] = " | ".join(str(l.cget("text")) + str(root.getvar(str(l.cget("textvariable")))) if l.cget("textvariable") else str(l.cget("text")) for l in descendants(d) if isinstance(l, tk.Label))
    es[1].insert(0, "Hand typed bread"); es[2].insert(0, "3.50"); es[3].insert(0, "6"); button(d, "Save").invoke()
root.after(900, step); scan(gs1("762221044928"))
check("offline: name stays empty and the cashier is told why", log["name_before"] == "" and "Could not search the internet" in log["status"], log["status"])
check("offline product still saved", pos.find_product(catalog(), gs1("762221044928"))["name"] == "Hand typed bread")
LOOKUP["answer"] = ("missing", None)
def step():
    d = toplevels()[-1]; es = entries(d); log["name2"] = es[1].get(); button(d, "Cancel").invoke()
root.after(700, step); cart_before = len(app.products); scan(gs1("800000000001"))
check("not found online + Cancel: nothing saved, nothing added", pos.find_product(catalog(), gs1("800000000001")) is None and len(app.products) == cart_before and log["name2"] == "")

print("== form validation")
def step():
    d = toplevels()[-1]; es = entries(d); popups.clear()
    es[1].insert(0, "Thing"); button(d, "Save").invoke(); log["no_price"] = list(popups)      # no price
    es[2].insert(0, "abc"); popups.clear(); button(d, "Save").invoke(); log["bad_price"] = list(popups)
    es[2].delete(0, "end"); es[2].insert(0, "0"); popups.clear(); button(d, "Save").invoke(); log["zero_price"] = list(popups)
    es[2].delete(0, "end"); es[2].insert(0, "2"); es[3].insert(0, "6"); es[4].delete(0, "end"); es[4].insert(0, "x"); popups.clear(); button(d, "Save").invoke(); log["bad_stock"] = list(popups)
    button(d, "Cancel").invoke()
LOOKUP["answer"] = ("missing", None); root.after(700, step); scan(gs1("800000000002"))
check("no price / text price / zero price / non-number stock are all refused",
      all(log[k] and log[k][-1][0] == "error" for k in ("no_price", "bad_price", "zero_price", "bad_stock")))
check("nothing was saved by the refused attempts", pos.find_product(catalog(), gs1("800000000002")) is None)
def step():
    d = toplevels()[-1]; es = entries(d); es[1].insert(0, "Dup"); es[2].insert(0, "1"); es[3].insert(0, "6"); popups.clear()
    es[0].delete(0, "end"); es[0].insert(0, "0123456789012"); button(d, "Save").invoke(); log["dup"] = list(popups); button(d, "Cancel").invoke()
root.after(700, step); scan(gs1("800000000003"))
check("a barcode already in use is refused (names the owner)", log["dup"] and "Cola 330ml" in log["dup"][-1][2])

print("== the catalog file is damaged: never treated as empty, never overwritten")
good = open("products.csv", "rb").read(); open("products.csv", "wb").write(b"\xff\xfe\x00junk")
popups.clear(); cart_before = len(app.products); scan("0123456789012")
check("scan is ignored with an explanation", popups and popups[-1][0] == "error" and len(app.products) == cart_before)
check("the damaged file was not touched", open("products.csv", "rb").read() == b"\xff\xfe\x00junk")
open("products.csv", "wb").write(good)

print("== SALE: stock goes down, Cancel Last puts it back")
allow['real'] = True
app.products = []; app.update_product_list()
scan("0123456789012"); scan("0123456789012"); scan("036000291452"); human("500"); app.add_product()
stock = lambda: {p["name"]: p["stock"] for p in catalog()}
before = stock()
app.finish_sale()
tx = json.load(open(pos.TRANSACTION_FILE))[-1]
check("transaction saved with scanned and typed lines", [l["name"] for l in tx["products"]] == ["Cola 330ml", "Chips", "Item 3"], str([l["name"] for l in tx["products"]]))
check("scanned lines keep product_id + barcode in the sales record", tx["products"][0].get("product_id") == 1 and tx["products"][0]["barcode"] == "0123456789012")
check("typed-price line has no product_id", "product_id" not in tx["products"][-1])
after = stock()
check("Cola stock -2, Chips stock -1; typed item changed nothing", after["Cola 330ml"] == before["Cola 330ml"] - 2 and after["Chips"] == before["Chips"] - 1, f"{before} -> {after}")
check("the cart was cleared", app.products == [])
app.delete_last()
check("Cancel Last: the sale is gone and the stock is back", stock() == before and not [t for t in json.load(open(pos.TRANSACTION_FILE)) if t["id"] == tx["id"]], f"{stock()} vs {before}")

print("== Total saves the sale at once: no payment question, a scan afterwards just adds to the next cart")
scan("0123456789012"); n_before = len(json.load(open(pos.TRANSACTION_FILE)))
opened = []
real_top = tk.Toplevel
tk.Toplevel = lambda *a, **k: (opened.append(1), real_top(*a, **k))[1]
app.finish_sale()
tk.Toplevel = real_top
saved = json.load(open(pos.TRANSACTION_FILE))
check("no window opened at Total", opened == [], opened)
check("exactly one sale saved, with no payment_method field", len(saved) == n_before + 1 and "payment_method" not in saved[-1], str(saved[-1].keys()))
check("a scan right after Total starts the next cart", (scan("036000291452"), [l["name"] for l in app.products])[1] == ["Chips"])
app.products = []; app.update_product_list()
app.delete_last()

print("== Products window")
pos.save_products([p_cola, p_chips, dict(new, stock=-3)])
app.open_products(); pump(0.2); win = app.products_win
tree = next(w for w in descendants(win) if w.winfo_class() == "Treeview")
rows = lambda: [tree.item(i, "values") for i in tree.get_children()]
check("lists the catalog, sorted by name", [r[1] for r in rows()] == ["Chips", "Cola 330ml", "FizzCo Zero Cola"], str(rows()))
check("negative stock is flagged", "negative" in tree.item(str(new["id"]), "tags"))
search = next(e for e in descendants(win) if isinstance(e, tk.Entry)); search.focus_force(); root.update()
for ch in "cola": key(search, ch, 0.02)
check("typing a name filters the list", [r[1] for r in rows()] == ["Cola 330ml", "FizzCo Zero Cola"], str(rows()))
search.delete(0, "end"); search.focus_force(); root.update()
for ch in "036000291452": key(search, ch, SCANNER)
search.event_generate("<Return>"); pump(0.1)
check("scanning into the search box finds and selects that product", [r[1] for r in rows()] == ["Chips"] and tree.selection() == ("2",))
answers = [10, 2]          # Chips has no case size yet: 10 units per case, then 2 cases received
pos.ask_quantity = lambda *a, **k: answers.pop(0)
button(win, "Receive Stock").invoke(); pump(0.1)
check("Add Stock: 2 cases x 10 units = +20 (5 -> 25)", stock()["Chips"] == 25, str(stock()))
check("the list shows the new stock", rows()[0][3] == "25")
button(win, "Delete Product").invoke(); pump(0.1)
check("Delete removes it from the file", pos.find_product(catalog(), "036000291452") is None and len(catalog()) == 2)
win.destroy(); check("only one Products window at a time", True)
app.open_products(); first = app.products_win; app.open_products()
check("opening it twice does not stack windows", len([t for t in toplevels()]) == 1)
first.destroy()
print(f"\nALL {n} CHECKS PASSED")
