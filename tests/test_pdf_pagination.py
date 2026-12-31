import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import importlib.util, os, re, subprocess, sys, tempfile
SRC = APP
spec = importlib.util.spec_from_file_location("pos", SRC)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.platform.system = lambda: "Windows"; pos.os.startfile = lambda f: None
PAGE_H = 792.0

def pages(txs):
    d = tempfile.mkdtemp(); cwd = os.getcwd(); os.chdir(d)
    try:
        pos.print_report(txs)
        pdf = [f for f in os.listdir(d) if f.endswith(".pdf")][0]
        subprocess.run(["pdftotext", "-bbox", pdf, "b.html"], check=True)
        html = open("b.html").read()
    finally: os.chdir(cwd)
    return [[(m.group(2), PAGE_H - float(m.group(1))) for m in re.finditer(r'yMax="([\d.]+)">([^<]*)</word>', body)]
            for body in re.split(r"<page ", html)[1:]]

def tx(i, nprod):
    return {"id": i, "datetime": "2026-11-09 08:00:00", "total_amount": 2.0 * max(nprod, 1), "payment_method": ["EBT", "Debit Card"][i % 2],
            "products": [{"name": "Item %d" % j, "price": 2.0, "qty": 1} for j in range(1, nprod + 1)]}

problems = {"in margin / off page": [], "lost transactions": [], "total split from breakdown": [], "no total": []}
def check(label, n, nprod):
    pgs = pages([tx(i, nprod) for i in range(1, n + 1)])
    flat = [(pg, w, y) for pg, ws in enumerate(pgs, 1) for w, y in ws]
    low = min(y for _, _, y in flat)
    if low < 49: problems["in margin / off page"].append(f"{label} n={n}: lowest text {low:.0f}pt")
    found = sum(1 for _, w, _ in flat if w == "Transaction")
    if found != n: problems["lost transactions"].append(f"{label} n={n}: {found} of {n} headers in PDF")
    sales = [pg for pg, w, _ in flat if w == "Sales:"]
    if not sales: problems["no total"].append(f"{label} n={n}: Total Sales line missing"); return
    pm = [pg for pg, w, _ in flat if w in ("EBT:", "Card:")]
    if any(p != sales[-1] for p in pm): problems["total split from breakdown"].append(f"{label} n={n}: Total Sales p{sales[-1]}, breakdown p{sorted(set(pm))}")

for n in range(0, 61): check("1 item each", n, 1)
for n in range(1, 31): check("3 items each", n, 3)
for n in range(1, 81): check("NO items", n, 0)

bad = False
for k, v in problems.items():
    print(f"{k:<28}: {len(v)} case(s)" + (f"   e.g. {v[0]}" if v else "")); bad |= bool(v)
print("RESULT:", "FAIL" if bad else "PASS")
sys.exit(1 if bad else 0)
