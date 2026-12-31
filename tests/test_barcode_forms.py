import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(60, exit=True)
import http.server, importlib.util, json, os, socket, sys, tempfile, threading, time, types, tkinter as tk
from tkinter import messagebox
spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
os.chdir(tempfile.mkdtemp()); pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
popups = []; messagebox.showinfo = messagebox.showwarning = lambda *a, **k: None
messagebox.showerror = lambda t, m, **k: popups.append(m)
n = 0
def check(label, cond, detail=""):
    global n; n += 1; print(("  ok   " if cond else "  FAIL ") + label + (f"  [{detail}]" if not cond else ""))
    if not cond: sys.exit(1)
UPC12, EAN13 = "096619985012", "0096619985012"

print("== the same product written two ways")
check("the user's barcode is a valid UPC-A, and so is its 13-digit form", pos.barcode_looks_complete(UPC12) and pos.barcode_looks_complete(EAN13))
c = pos.canonical_barcode
check("12-digit UPC-A and 13-digit leading-0 EAN-13 are one barcode", c(UPC12) == c(EAN13) == EAN13)
check("spaces and dashes are ignored", c("0 96619-985012") == EAN13)
check("8-digit, other 13-digit and 14-digit codes are left alone", c("96385074") == "96385074" and c("5449000000996") == "5449000000996" and c("10096619985019") == "10096619985019")
check("different products are never merged", c("196619985012") != c(UPC12) and c("096619985013") != c(UPC12))

print("== catalog matching")
p12 = pos.new_product([], UPC12, "Kirkland Vitamin C", 9.99, 20)
p13 = pos.new_product([p12], "5449000000996", "Cola", 1.5, 5)
cat = [p12, p13]
check("stored as 12 digits, scanned as 13 -> found", pos.find_product(cat, EAN13)["name"] == "Kirkland Vitamin C")
check("stored as 12 digits, scanned as 12 -> found", pos.find_product(cat, UPC12)["name"] == "Kirkland Vitamin C")
pos.save_products([dict(p12, barcode=EAN13), p13])
check("stored as 13 digits, scanned as 12 -> found", pos.find_product(pos.load_products(), UPC12)["name"] == "Kirkland Vitamin C")
check("a barcode that is not there is still not found", pos.find_product(cat, "036000291452") is None)

print("== lookup: which forms are asked for, in which order (stand-in server records the requests)")
asked = []; KNOWS = {"set": set()}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        code = self.path.split("/")[-1].split(".json")[0]; asked.append(code)
        payload = {"status": 1, "product": {"product_name": "Vitamin C Tangy Orange Chewable Tablets", "brands": "Kirkland Signature"}} if code in KNOWS["set"] else {"status": 0}
        body = json.dumps(payload).encode(); self.send_response(200); self.end_headers(); self.wfile.write(body)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
pos.LOOKUP_URL = f"http://127.0.0.1:{srv.server_port}/{{barcode}}.json"
def ask(code, known):
    asked.clear(); KNOWS["set"] = set(known); name = pos.lookup_barcode_name(code); return name, list(asked)
want = "Kirkland Signature Vitamin C Tangy Orange Chewable Tablets"
name, req = ask(UPC12, {EAN13});  check("12-digit scan, database has the 13-digit form -> found with ONE request", name == want and req == [EAN13], str((name, req)))
name, req = ask(UPC12, {UPC12});  check("12-digit scan, database only has the 12-digit form -> found on the second try", name == want and req == [EAN13, UPC12], str((name, req)))
name, req = ask(UPC12, set());    check("unknown everywhere -> None after both forms", name is None and req == [EAN13, UPC12], str((name, req)))
name, req = ask(EAN13, {UPC12});  check("13-digit scan, database only has the 12-digit form -> found", name == want and req == [EAN13, UPC12], str((name, req)))
name, req = ask("5449000000996", {"5449000000996"}); check("an ordinary EAN-13 makes exactly one request", name == want and req == ["5449000000996"], str((name, req)))
s = socket.socket(); s.bind(("127.0.0.1", 0)); dead = s.getsockname()[1]; s.close()
pos.LOOKUP_URL = f"http://127.0.0.1:{dead}/{{barcode}}.json"
try: pos.lookup_barcode_name(UPC12, timeout=2); check("offline still raises (the form tells the cashier)", False)
except OSError: check("offline still raises (the form tells the cashier)", True)

print("== on the register: scan the other spelling of a saved product")
class Ser:
    def __init__(s): s.cur = []; s.screens = []
    def write(s, b):
        if b == b"\x0c": s.cur = []; s.screens.append(s.cur)
        else: s.cur.append(b.decode().rstrip("\r\n"))
    def flush(s): pass
    def close(s): pass
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: Ser())
pos.lookup_barcode_name = lambda code, timeout=0: (_ for _ in ()).throw(AssertionError("a known product must not be searched online"))
pos.save_products([p12, p13])                         # saved with the 12-digit spelling
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)
app.handle_barcode(EAN13)
check("scanned as 13 digits: it goes into the cart, no New Product form, no online search",
      [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)] == [] and app.products[-1]["name"] == "Kirkland Vitamin C")
app.handle_barcode(UPC12)
check("scanned as 12 digits: same line, quantity 2", len(app.products) == 1 and app.products[0]["qty"] == 2)
# adding the same product under the other spelling is refused as a duplicate
log = {}
def step():
    d = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
    es = sorted([e for e in d.winfo_children() if isinstance(e, tk.Entry)], key=lambda e: int(e.grid_info()["row"]))
    es[0].delete(0, "end"); es[0].insert(0, EAN13); es[1].insert(0, "Duplicate"); es[2].insert(0, "1"); es[3].insert(0, "6"); popups.clear()
    [b for f in d.winfo_children() if isinstance(f, tk.Frame) for b in f.winfo_children() if isinstance(b, tk.Button) and b.cget("text") == "Save"][0].invoke()
    log["popups"] = list(popups)
    [b for f in d.winfo_children() if isinstance(f, tk.Frame) for b in f.winfo_children() if isinstance(b, tk.Button) and b.cget("text") == "Cancel"][0].invoke()
root.after(500, step); app.product_form(root, barcode="")
check("typing the 13-digit form of a saved 12-digit product in the form is refused as a duplicate",
      log["popups"] and "Kirkland Vitamin C" in log["popups"][-1], str(log))
print(f"\nALL {n} CHECKS PASSED")
