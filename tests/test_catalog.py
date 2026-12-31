import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import http.server, importlib.util, json, os, socket, tempfile, threading, time, sys
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
os.chdir(tempfile.mkdtemp())                       # all files land in a throwaway folder
errors = []; messagebox.showerror = lambda t, m, **k: errors.append(m)
ok_count = 0
def check(label, cond):
    global ok_count
    print(("  ok   " if cond else "  FAIL ") + label); ok_count += bool(cond)
    if not cond: sys.exit(1)

print("== CSV catalog")
check("missing file -> empty catalog", pos.load_products() == [])
p1 = pos.new_product([], "0123456789012", "  Cola 330ml ", "1.5", 10)
p2 = pos.new_product([p1], "036000291452", "Chips", 2.499, 0)
check("ids are generated 1, 2", (p1["id"], p2["id"]) == (1, 2))
check("name trimmed, price rounded to cents", p1["name"] == "Cola 330ml" and p2["price"] == 2.5)
check("save works", pos.save_products([p1, p2]) is True)
back = pos.load_products()
check("round trip keeps everything", back == [p1, p2])
check("leading zero of the barcode survives", back[0]["barcode"] == "0123456789012")
check("first line is a header, file starts with a BOM (Excel shows accents right)",
      open("products.csv", "rb").read().startswith(b"\xef\xbb\xbfid,barcode,name,price,stock"))
check("no .tmp file left behind", not os.path.exists("products.csv.tmp"))
check("first save: no previous version yet", not os.path.exists("products.previous.csv"))
p1["stock"] = 7; pos.save_products([p1, p2])
check("second save keeps the earlier version as products.previous.csv",
      "10" in open("products.previous.csv", encoding="utf-8-sig").read() and pos.load_products()[0]["stock"] == 7)
check("find by barcode ignores spaces/dashes", pos.find_product(back, "0123 4567-89012")["name"] == "Cola 330ml")
check("find unknown -> None", pos.find_product(back, "999") is None)

print("== damaged / hand-edited files")
open("products.csv", "w", encoding="utf-8").write(
    "id,barcode,name,price,stock\n1,111111111111,Good,1.00,5\n2,1.23457E+11,Excel-mangled,1.00,1\n"
    "3,222222222222,,1.00,1\n4,333333333333,Bad price,abc,1\n,444444444444,No id,3.00,2\n1,555555555555,Repeated id,4.00,0\n")
got = pos.load_products()
check("keeps the usable rows, skips the 3 unusable ones", [p["name"] for p in got] == ["Good", "No id", "Repeated id"])
check("missing and repeated ids get fresh unique ids", len({p["id"] for p in got}) == 3 and got[0]["id"] == 1)
open("products.csv", "wb").write(b"\xff\xfe\x00garbage\x80\x81")
try: pos.load_products(); check("unreadable file raises ProductFileError", False)
except pos.ProductFileError: check("unreadable file raises ProductFileError (never 'empty catalog')", True)
os.remove("products.csv")

print("== save failure (e.g. Excel has the file open)")
real_replace = os.replace
def boom(a, b): raise PermissionError("file is open in another program")
pos.os.replace = boom
check("save returns False", pos.save_products([p1]) is False)
check("the user is told why", errors and "NOT saved" in errors[-1] and "Excel" in errors[-1])
check("temp file cleaned up", not os.path.exists("products.csv.tmp"))
pos.os.replace = real_replace

print("== stock changes")
pos.save_products([dict(p1, stock=10), dict(p2, stock=1)])
lines = [{"name": "Cola", "price": 1.5, "qty": 3, "product_id": 1}, {"name": "Item 2", "price": 2.0, "qty": 1},
         {"name": "Chips", "price": 2.5, "qty": 2, "product_id": 2}, {"name": "Cola", "price": 1.5, "qty": 1, "product_id": 1}]
check("sale subtracts per product (Cola 3+1, Chips 2); typed-price lines ignored", pos.adjust_stock(lines, -1) is None
      and {p["id"]: p["stock"] for p in pos.load_products()} == {1: 6, 2: -1})
check("stock may go negative (a sale is never blocked by a wrong count)", pos.load_products()[1]["stock"] == -1)
check("deleting the sale puts it back", pos.adjust_stock(lines, +1) is None
      and {p["id"]: p["stock"] for p in pos.load_products()} == {1: 10, 2: 1})
check("no scanned lines -> nothing touched, no file needed", pos.adjust_stock([{"name": "Item 1", "qty": 1}], -1) is None)
open("products.csv", "wb").write(b"\xff\xfe\x00garbage")
msg = pos.adjust_stock(lines, -1)
check("unreadable catalog -> a message, file NOT overwritten", "Could not read" in msg and open("products.csv", "rb").read() == b"\xff\xfe\x00garbage")
os.remove("products.csv")

print("== internet lookup against a local stand-in server")
seen_headers = []
ANSWERS = {
  "1111": (200, {"code": "1111", "status": 1, "product": {"product_name": "Zero Cola", "brands": "FizzCo,Other"}}),
  "2222": (200, {"status": 1, "product": {"generic_name": "Salted peanuts", "brands": ""}}),
  "3333": (200, {"code": "3333", "status": 0, "status_verbose": "product not found"}),
  "4444": (404, {"status": 0}),
  "5555": (200, {"status": 1, "product": {"product_name": "FizzCo Sparkling Water", "brands": "FizzCo"}}),
  "6666": (200, {"status": 1, "product": {}}),
}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        seen_headers.append(self.headers.get("User-Agent"))
        code = self.path.split("/")[1].split(".json")[0]
        if code == "7777": body = b"<html>not json</html>"; status = 200
        elif code == "8888": time.sleep(2); body = b"{}"; status = 200
        else: status, payload = ANSWERS[code]; body = json.dumps(payload).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
pos.LOOKUP_URL = f"http://127.0.0.1:{srv.server_port}/{{barcode}}.json?fields=x"
check("found, brand added in front", pos.lookup_barcode_name("1111") == "FizzCo Zero Cola")
check("falls back to generic_name; empty brand ignored", pos.lookup_barcode_name("2222") == "Salted peanuts")
check("status 0 -> None (not found)", pos.lookup_barcode_name("3333") is None)
check("HTTP 404 -> None (not found)", pos.lookup_barcode_name("4444") is None)
check("brand already in the name is not repeated", pos.lookup_barcode_name("5555") == "FizzCo Sparkling Water")
check("product without a name -> None", pos.lookup_barcode_name("6666") is None)
try: pos.lookup_barcode_name("7777"); check("garbage answer raises ValueError", False)
except ValueError: check("garbage answer raises ValueError", True)
try: pos.lookup_barcode_name("8888", timeout=0.5); check("slow server raises OSError (timeout)", False)
except OSError: check("slow server raises OSError (timeout)", True)
s = socket.socket(); s.bind(("127.0.0.1", 0)); dead = s.getsockname()[1]; s.close()
pos.LOOKUP_URL = f"http://127.0.0.1:{dead}/{{barcode}}.json"
try: pos.lookup_barcode_name("1111", timeout=2); check("no connection raises OSError", False)
except OSError: check("no connection raises OSError", True)
check("the app identifies itself with its own User-Agent", seen_headers[0].startswith("Example-POS/"))
check("barcode is URL-escaped (no path tricks)", "%2F" in pos.LOOKUP_URL.format(barcode=pos.urllib.parse.quote("../x", safe="")))

print("== background lookup queue (what the dialog polls)")
pos.LOOKUP_URL = f"http://127.0.0.1:{srv.server_port}/{{barcode}}.json"
for code, want in (("1111", ("found", "FizzCo Zero Cola")), ("3333", ("missing", None))):
    got = pos.start_lookup(code).get(timeout=5); check(f"{code} -> {want}", got == want)
pos.LOOKUP_URL = f"http://127.0.0.1:{dead}/{{barcode}}.json"
kind, msg = pos.start_lookup("1111").get(timeout=10); check("offline -> ('error', message), never an exception", kind == "error" and msg)
print(f"\nALL {ok_count} CHECKS PASSED")
