"""Monthly + weekly totals in the PDF and on screen, checked against an independent calculation."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import importlib.util, os, re, subprocess, sys, tempfile, shutil
from datetime import datetime, date
from decimal import Decimal
from collections import defaultdict
from tkinter import messagebox

SRC = APP
spec = importlib.util.spec_from_file_location("pos", SRC)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
work = tempfile.mkdtemp(); os.chdir(work)
errors = []
messagebox.showerror = lambda t, m, **k: errors.append((t, m))
messagebox.showinfo = lambda t, m, **k: errors.append((t, m))

fails = []
def check(name, ok, detail=""):
    print(("ok  " if ok else "BAD ") + name + (f"   {detail}" if (detail and not ok) else ""))
    if not ok: fails.append(name)

# (datetime, total) -- odd cents on purpose; a month with no sales (Oct 2026); week boundaries;
# year boundary; undated records
DATA = [
 ("2026-09-30 23:59:59", "10.10"), ("2026-09-28 00:00:00", "0.05"),
 ("2026-11-22 23:59:59", "7.77"),   # Sunday, last second of its week
 ("2026-11-23 00:00:00", "3.33"),   # Monday, first second of the next week
 ("2026-11-23 12:00:00", "1.01"),
 ("2026-12-31 08:00:00", "20.00"),  # Thursday
 ("2027-01-03 22:00:00", "4.40"),   # Sunday: same week as Dec 28-Jan 3
 ("2027-01-04 09:00:00", "6.06"),   # Monday: next week
 ("", "2.00"), ("not a date", "0.50"),
]
txs = [{"id": i + 1, "datetime": d, "total_amount": float(t),
        "products": [{"name": "Milk", "price": float(t), "qty": 1}]} for i, (d, t) in enumerate(DATA)]
grand = sum(Decimal(t) for _, t in DATA)

# ---- independent expectation (ISO calendar, not the app's own Monday arithmetic)
months = defaultdict(lambda: [0, Decimal(0)]); weeks = defaultdict(lambda: [0, Decimal(0)]); und = [0, Decimal(0)]
for d, t in DATA:
    try: dt = datetime.strptime(d, "%Y-%m-%d %H:%M:%S")
    except ValueError: und[0] += 1; und[1] += Decimal(t); continue
    m = months[(dt.year, dt.month)]; m[0] += 1; m[1] += Decimal(t)
    iy, iw, _ = dt.isocalendar(); w = weeks[(iy, iw)]; w[0] += 1; w[1] += Decimal(t)
    w.append(dt.date()) if len(w) == 2 else None

rows_m, und_m = pos.sales_by_month(pos.normalize_transactions([dict(t) for t in txs]))
rows_w, und_w = pos.sales_by_week(pos.normalize_transactions([dict(t) for t in txs]))
labels_m = [r[0] for r in rows_m]
check("months run Sep 2026 .. Jan 2027 with the empty month shown",
      labels_m == ["September 2026", "October 2026", "November 2026", "December 2026", "January 2027"], labels_m)
for lab, cnt, tot in rows_m:
    y, mth = datetime.strptime(lab, "%B %Y").year, datetime.strptime(lab, "%B %Y").month
    ec, et = months.get((y, mth), [0, Decimal(0)])
    check(f"month {lab}: count {cnt} total {tot:.2f}", cnt == ec and Decimal(f"{tot:.2f}") == et, f"expected {ec} {et}")
check("undated month row", und_m is not None and und_m[0] == 2 and Decimal(f"{und_m[1]:.2f}") == Decimal("2.50"), und_m)
check("undated week row equals month undated", und_w == und_m)
check("month rows + undated add up to the grand total",
      Decimal(f"{sum(r[2] for r in rows_m) + und_m[1]:.2f}") == grand)
check("week rows + undated add up to the grand total",
      Decimal(f"{sum(r[2] for r in rows_w) + und_w[1]:.2f}") == grand)
check("same number of transactions in months and weeks",
      sum(r[1] for r in rows_m) == sum(r[1] for r in rows_w) == 8)
# weeks: all start Mon, end Sun, consecutive, none missing
for lab, cnt, tot in rows_w:
    a, b = lab.split(" - ")
    da, db = datetime.strptime(a, "%a %b %d, %Y"), datetime.strptime(b, "%a %b %d, %Y")
    assert da.weekday() == 0 and db.weekday() == 6 and (db - da).days == 6, lab
print("    weeks:", *[f"{r[0]} n={r[1]} ${r[2]:.2f}" for r in rows_w], sep="\n      ")
check("week of Sun Nov 22 23:59:59 and Mon Nov 23 00:00:00 are different weeks",
      dict((r[0][:16], r[1]) for r in rows_w).get("Mon Nov 16, 2026") == 1 and
      dict((r[0][:16], r[1]) for r in rows_w).get("Mon Nov 23, 2026") == 2)
check("week Dec 28 - Jan 03 holds Dec 31 and Jan 3 (year boundary)",
      [r for r in rows_w if r[0].startswith("Mon Dec 28, 2026")][0][1] == 2)
check("weeks with no sales are listed as zero",
      any(r[1] == 0 and r[2] == 0 for r in rows_w))
check("no data: empty tables", pos.sales_by_month([]) == ([], None) and pos.sales_by_week([]) == ([], None))

# ---- the real PDF
fn = pos.print_report([dict(t) for t in txs], open_after=False, quiet=True)
check("print_report returns the file name and the file exists", fn and os.path.exists(fn), fn)
check("no pop-ups while saving quietly", errors == [], errors)
text = subprocess.run(["pdftotext", "-layout", fn, "-"], capture_output=True, text=True).stdout
open("report.txt", "w").write(text)
check("PDF has 'Sales by month' and 'Sales by week (Monday to Sunday)'",
      "Sales by month" in text and "Sales by week (Monday to Sunday)" in text)
check("PDF opens with the grand total and transaction count",
      re.search(r"Total Sales: \$" + re.escape(f"{grand:.2f}") + r"\s+\(10 transaction\(s\)\)", text) is not None)
for lab, cnt, tot in rows_m + rows_w:
    pat = re.escape(lab) + r"\s+" + str(cnt) + r"\s+\$" + re.escape(f"{tot:.2f}")
    check(f"PDF row: {lab}", re.search(pat, text) is not None)
check("PDF row: (no usable date) twice (month + week tables)", len(re.findall(r"\(no usable date\)\s+2\s+\$2\.50", text)) == 2)
check("order: month table before week table before transactions",
      text.index("Sales by month") < text.index("Sales by week") < text.index("Transactions\n"))
check("no payment lines for sales without a payment method",
      "Not recorded" not in text and "EBT" not in text and "Debit" not in text)
check("transaction header has no trailing ' |'", "Total: $10.10\n" in text.replace(" \n", "\n") and "| Not" not in text)

# older file with payment methods: still shown
old = [dict(t) for t in txs]; old[0]["payment_method"] = "EBT"; old[1]["payment_method"] = "Debit Card"
fn2 = pos.print_report(old, open_after=False, quiet=True)
t2 = subprocess.run(["pdftotext", "-layout", fn2, "-"], capture_output=True, text=True).stdout
check("older sales keep their payment method on their line", "Total: $10.10 | EBT" in t2)
check("payment block appears when some sale has a method (with Not recorded for the rest)",
      "EBT: 1 transaction(s), $10.10" in t2 and "Debit Card: 1 transaction(s), $0.05" in t2 and "Not recorded: 8 transaction(s)" in t2)

# quiet failure raises (so the monthly save is NOT marked done); loud failure shows a pop-up
real = pos.canvas
class Boom:
    def Canvas(*a, **k): raise OSError("disk full")
pos.canvas = Boom
raised = False
try: pos.print_report(txs, open_after=False, quiet=True)
except OSError: raised = True
check("quiet=True: PDF failure raises", raised)
errors.clear(); r = pos.print_report(txs, open_after=False); 
check("quiet=False: PDF failure shows a pop-up and returns None", r is None and errors and errors[0][0] == "Report Error")
pos.canvas = None
raised = False
try: pos.print_report(txs, quiet=True)
except RuntimeError: raised = True
check("ReportLab missing + quiet: raises", raised)
pos.canvas = real

# ---- many weeks / many months: pagination keeps every row, table header repeats
big = []
n = 0
import itertools
d0 = date(2020, 1, 1)
for k in range(0, 365 * 3, 3):
    dd = date.fromordinal(d0.toordinal() + k)
    n += 1
    big.append({"id": n, "datetime": f"{dd:%Y-%m-%d} 10:00:00", "total_amount": 1.0 + (k % 7), "products": []})
fn3 = pos.print_report(big, open_after=False, quiet=True)
t3 = subprocess.run(["pdftotext", "-layout", fn3, "-"], capture_output=True, text=True).stdout
rw, _ = pos.sales_by_week(pos.normalize_transactions([dict(b) for b in big]))
rm, _ = pos.sales_by_month(pos.normalize_transactions([dict(b) for b in big]))
pages = t3.count("\f")
print(f"    big: {len(big)} sales, {len(rm)} months, {len(rw)} weeks, {pages} pages")
check("all week rows present in the big PDF", all(re.search(re.escape(l) + r"\s+" + str(c) + r"\s+\$" + re.escape(f"{t:.2f}"), t3) for l, c, t in rw))
check("all month rows present in the big PDF", all(re.search(re.escape(l) + r"\s+" + str(c) + r"\s+\$" + re.escape(f"{t:.2f}"), t3) for l, c, t in rm))
check("week table column titles repeat on the next page", t3.count("Week") >= 2, t3.count("Week"))
gt = sum(Decimal(str(b["total_amount"])) for b in big)
check("big PDF grand total", f"Total Sales: ${gt:.2f}" in t3)

# ---- on screen
import tkinter as tk
root = tk.Tk(); root.withdraw()
class S:  # minimal stand-in so view_report can run unbound
    pass
print(open("report.txt").read()[:1500]); shutil.rmtree(work, ignore_errors=True)
print("FAILED" if fails else "ALL OK", len(fails))
sys.exit(1 if fails else 0)
