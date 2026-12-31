import tkinter as tk
from tkinter import messagebox, ttk
import csv
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, time as dtime
import atexit
import platform
import shutil

try:
    import serial
except ImportError:
    serial = None

try:
    from escpos.printer import Win32Raw
except ImportError:
    Win32Raw = None

try:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.pdfgen import canvas
except ImportError:
    canvas = None

TRANSACTION_FILE = "Ftransactions.json"

# --- Price entry -------------------------------------------------------
# With AUTO_DECIMAL on, the cashier types digits only and the decimal point
# is placed automatically: 2-4-9 -> 2.49, 5 -> 0.05, 1-2-0-0 -> 12.00.
# Set it to False to go back to typing the decimal point by hand.
AUTO_DECIMAL = True
MAX_PRICE_DIGITS = 7          # ceiling of 99999.99

# --- Payment ---------------------------------------------------------------
# The register no longer asks how a sale was paid. Sales saved by older versions may
# still carry a "payment_method"; the reports keep showing it for those sales only.
NO_PAYMENT = "Not recorded"               # internal label: this sale has no payment method

# --- Monthly save --------------------------------------------------------------
MONTHLY_CHECK_MS = 60 * 1000      # while the app is open, look once a minute whether a new month has begun
MONTHLY_RETRY_S = 10 * 60         # after a failed save, wait this long before trying again

# --- Customer display idle loop -----------------------------------------------
# While idle the pole display alternates: date/time, then the Welcome message.
IDLE_SCREEN_MS = 8000         # how long EACH idle screen (date/time, Welcome) is shown: the same for both
# The loop never covers an item or a total the customer is looking at:
#  - while there are items in the cart, the last item stays on the screen (no loop at all);
#  - after Total, the TOTAL stays for TOTAL_HOLD_MS (time for the customer to pay);
#  - after anything else (cart cancelled, item removed...), the loop starts after IDLE_START_MS.
IDLE_START_MS = 90 * 1000
STARTUP_GREETING_MS = 500     # when the app opens, the greeting appears this soon (the screen is blank until then)
TOTAL_HOLD_MS = 3 * 60 * 1000

# --- Turning the customer display off -----------------------------------------
# The display is blanked when the app closes. While the app is open it is blanked
# only between DISPLAY_OFF_START_HOUR and DISPLAY_OFF_END_HOUR (default: 12:00 am to
# 4:00 am) and only when nobody has touched the POS (no key press or tap) for
# DISPLAY_OFF_AFTER_MS. At any other time of day it stays on, showing the idle
# screens. A key press, a tap or the next item rung up brings it back at once, and
# at the end of the window (4:00 am) it comes back on by itself.
DISPLAY_OFF_START_HOUR = 0                # 0 = 12:00 am (midnight)
DISPLAY_OFF_END_HOUR = 4                  # 4 = 4:00 am (24 = no end: the whole day counts)
DISPLAY_OFF_AFTER_MS = 30 * 60 * 1000     # 30 minutes without use, inside the window
DISPLAY_STATUS_MS = 15 * 1000             # how long the Restart Display result stays on screen
# Blanking = the clear-screen byte this program already uses, which every model
# understands. If your display has a real "power off" / "brightness 0" command
# (see its manual: it depends on the emulation mode the display is set to), put
# its bytes here and they are sent right after the clear. Empty = clear only.
DISPLAY_OFF_BYTES = b""

# --- Barcode scanner and product catalog ----------------------------------------
PRODUCTS_FILE = "products.csv"                    # id, barcode (optional), name, price, stock, case_size
PRODUCTS_PREVIOUS_FILE = "products.previous.csv"  # the version before the latest save
STOCK_LOG_FILE = "stock_removed.csv"              # every removal of destroyed / lost stock
STOCK_LOG_FIELDS = ["datetime", "product_id", "barcode", "name", "units_removed", "entered_as",
                    "reason", "stock_before", "stock_after"]
REMOVAL_REASONS = ("Broken / dropped", "Expired", "Spoiled", "Other")
PRODUCT_FIELDS = ["id", "barcode", "name", "price", "stock", "case_size"]
# A USB scanner "types" a barcode's digits far faster than a person can, then presses Enter.
SCAN_MAX_GAP_S = 0.05      # digits closer together than this belong to one fast run
SCAN_TRIGGER_DIGITS = 4    # this many fast digits in a row = a scanner, not a person
SCAN_MIN_DIGITS = 6        # shortest run accepted as a barcode (EAN-8 has 8, UPC-A 12, EAN-13 13)
SCAN_IDLE_MS = 250         # a scan that sends no Enter is accepted after this much quiet
# Internet lookup for barcodes the catalog does not know yet (Open Food Facts: free, no key).
LOOKUP_URL = "https://world.openfoodfacts.org/api/v2/product/{barcode}.json?fields=product_name,generic_name,brands"
LOOKUP_USER_AGENT = "Example-POS/1.0 (https://github.com/jjiang0611/Convenience-Store-POS)"
LOOKUP_TIMEOUT_S = 6


def format_price_from_digits(digits):
    """Turn a raw run of digits into a price string with the decimal auto-placed."""
    digits = digits[:MAX_PRICE_DIGITS].lstrip("0")
    if not digits:
        return "0.00"
    cents = int(digits)
    return f"{cents // 100}.{cents % 100:02d}"

# ---------- Theme ----------
# One place to change the look of the whole app.
BG        = "#111827"   # window background
PANEL     = "#1f2937"   # cards (cart, header strip)
ROW_A     = "#1f2937"   # cart rows, even
ROW_B     = "#273244"   # cart rows, odd
LCD_BG    = "#0b1220"   # price readout
LCD_FG    = "#34d399"
TEXT      = "#f9fafb"
MUTED     = "#9ca3af"
KEY       = "#374151"   # number keys
KEY_HOVER = "#4b5563"
GREEN, GREEN_HOVER   = "#10b981", "#34d399"
BLUE, BLUE_HOVER     = "#3b82f6", "#60a5fa"
PURPLE, PURPLE_HOVER = "#8b5cf6", "#a78bfa"
TEAL, TEAL_HOVER     = "#0d9488", "#14b8a6"
AMBER, AMBER_HOVER   = "#f59e0b", "#fbbf24"
RED, RED_HOVER       = "#ef4444", "#f87171"


def styled_button(parent, text, command, bg, hover, fg=TEXT, **opts):
    """A flat, coloured button that lightens under the finger/cursor."""
    btn = tk.Button(
        parent, text=text, command=command,
        bg=bg, fg=fg, activebackground=hover, activeforeground=fg,
        relief="flat", bd=0, highlightthickness=0, cursor="hand2", **opts
    )
    btn.bind("<Enter>", lambda e: btn.config(bg=hover))
    btn.bind("<Leave>", lambda e: btn.config(bg=bg))
    return btn

# ---------- Storage ----------
def load_transactions():
    """Read the transaction file, tolerating a missing, locked, or corrupted one.
    Always returns a list of dicts so callers never have to re-check the shape."""
    if not os.path.exists(TRANSACTION_FILE):
        return []
    try:
        with open(TRANSACTION_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
        print(f"Could not read {TRANSACTION_FILE}: {e}")
        return []

    if not isinstance(data, list):
        print(f"{TRANSACTION_FILE} does not contain a list of transactions, ignoring it")
        return []
    return [tx for tx in data if isinstance(tx, dict)]


def save_transactions(transactions):
    """Write the transaction file. Returns True only if the data really landed
    on disk, so callers can avoid clearing a cart that was never saved."""
    try:
        with open(TRANSACTION_FILE, "w", encoding="utf-8") as f:
            json.dump(transactions, f, indent=4)
        return True
    except OSError as e:
        messagebox.showerror(
            "Save Failed",
            f"Could not write {TRANSACTION_FILE}:\n{e}\n\n"
            "The last change was NOT saved. Close any program holding the file and try again."
        )
        return False


def parse_tx_datetime(value):
    """Parse a stored timestamp, returning None if it is missing or malformed."""
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def normalize_transactions(transactions):
    """Fill in whatever a hand-edited or older transaction file might be missing,
    so that one bad record cannot take down a whole report."""
    clean = []
    for i, tx in enumerate(transactions):
        tx.setdefault("id", i + 1)
        tx.setdefault("datetime", "")
        if not isinstance(tx.get("datetime"), str):
            tx["datetime"] = ""
        if not isinstance(tx.get("products"), list):
            tx["products"] = []

        # Sales saved before payment methods existed simply have no such key
        method = tx.get("payment_method")
        if not isinstance(method, str) or not method.strip():
            tx["payment_method"] = NO_PAYMENT

        products = []
        for p in tx["products"]:
            if not isinstance(p, dict):
                continue
            p.setdefault("name", "Item")
            try:
                p["price"] = float(p.get("price", 0.0))
                p["qty"] = int(p.get("qty", 1))
            except (TypeError, ValueError):
                p["price"], p["qty"] = 0.0, 1
            products.append(p)
        tx["products"] = products

        try:
            tx["total_amount"] = float(tx["total_amount"])
        except (KeyError, TypeError, ValueError):
            # Rebuild the total from the line items rather than dropping the sale
            tx["total_amount"] = sum(p["price"] * p["qty"] for p in products)

        clean.append(tx)
    return clean


def payment_label(tx):
    """The payment method of an older sale, or "" when none was recorded."""
    method = tx.get("payment_method", NO_PAYMENT)
    return "" if method == NO_PAYMENT else method


def has_recorded_payments(transactions):
    """True only if some sale carries a payment method (files from older versions)."""
    return any(payment_label(tx) for tx in transactions)


def payment_summary(transactions):
    """[(method, count, total), ...] for the reports. Takes normalized transactions.
    Only methods that actually occur are listed; sales without one come last."""
    totals = {}
    for tx in transactions:
        entry = totals.setdefault(tx["payment_method"], [0, 0.0])
        entry[0] += 1
        entry[1] += tx["total_amount"]
    ordered = sorted(totals, key=lambda m: (m == NO_PAYMENT, m))
    return [(m, totals[m][0], totals[m][1]) for m in ordered]


def transaction_header(tx):
    """One line per sale in the reports: id, time, total (and payment method, if recorded)."""
    line = f"Transaction {tx['id']} | {tx['datetime']} | Total: ${tx['total_amount']:.2f}"
    label = payment_label(tx)
    return f"{line} | {label}" if label else line


def sales_by_month(transactions):
    """Sales per calendar month, from the first sale to the last, oldest first.
    Months without sales are listed as zero so a gap is visible.
    Returns (rows, undated): rows are (label, count, total); undated is
    (count, total) for sales whose date is missing or damaged, else None."""
    months = {}
    undated = [0, 0.0]
    for tx in transactions:
        dt = parse_tx_datetime(tx["datetime"])
        if dt is None:
            undated[0] += 1
            undated[1] += tx["total_amount"]
            continue
        entry = months.setdefault((dt.year, dt.month), [0, 0.0])
        entry[0] += 1
        entry[1] += tx["total_amount"]
    rows = []
    if months:
        year, month = min(months)
        last = max(months)
        while (year, month) <= last:
            count, total = months.get((year, month), (0, 0.0))
            rows.append((datetime(year, month, 1).strftime("%B %Y"), count, total))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return rows, (tuple(undated) if undated[0] else None)


def sales_by_week(transactions):
    """Sales per week, Monday to Sunday, from the first sale to the last, oldest first.
    Weeks without sales are listed as zero. Same return shape as sales_by_month."""
    weeks = {}
    undated = [0, 0.0]
    for tx in transactions:
        dt = parse_tx_datetime(tx["datetime"])
        if dt is None:
            undated[0] += 1
            undated[1] += tx["total_amount"]
            continue
        monday = dt.date() - timedelta(days=dt.weekday())
        entry = weeks.setdefault(monday, [0, 0.0])
        entry[0] += 1
        entry[1] += tx["total_amount"]
    rows = []
    if weeks:
        monday, last = min(weeks), max(weeks)
        while monday <= last:
            sunday = monday + timedelta(days=6)
            count, total = weeks.get(monday, (0, 0.0))
            rows.append((f"{monday:%a %b %d, %Y} - {sunday:%a %b %d, %Y}", count, total))
            monday += timedelta(days=7)
    return rows, (tuple(undated) if undated[0] else None)

# ---------- Product catalog (products.csv) ----------
class ProductFileError(Exception):
    """products.csv exists but cannot be read right now. Callers must NOT carry on as
    if the catalog were empty, or the next save would overwrite the real file."""


def normalize_barcode(text):
    """Keep only the digits: scanners and people may add spaces or dashes."""
    return "".join(ch for ch in str(text) if ch.isdigit())


def barcode_looks_complete(code):
    """True if the digits look like a whole product barcode: EAN-8, UPC-A, EAN-13 or ITF-14
    length, and a correct check digit. A scanner that misses a digit almost always fails
    this, so a misread cannot quietly become a wrong product."""
    code = normalize_barcode(code)
    if len(code) not in (8, 12, 13, 14):
        return False
    body, check = code[:-1], int(code[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def _parse_product_row(row):
    """One CSV row -> product dict, or None if the row is unusable."""
    raw_barcode = str(row.get("barcode") or "").strip()
    if any(c in raw_barcode for c in "eE.+"):
        return None      # Excel turned the barcode into 1.23457E+11: the real digits are gone
    barcode = normalize_barcode(raw_barcode)       # may be empty: a product does not need a barcode
    name = str(row.get("name") or "").strip()
    if not name:
        return None
    try:
        price = float(str(row.get("price") or "0").replace("$", "").strip() or 0)
        stock = int(float(str(row.get("stock") or "0").strip() or 0))
        pid = int(str(row.get("id") or "0").strip() or 0)
    except ValueError:
        return None
    try:        # units in a case; 0 = not known yet (older files have no such column)
        case_size = max(int(float(str(row.get("case_size") or "0").strip() or 0)), 0)
    except ValueError:
        case_size = 0
    return {"id": pid, "barcode": barcode, "name": name, "price": round(price, 2), "stock": stock,
            "case_size": case_size}


def load_products():
    """Read products.csv. Missing file -> []. Rows that cannot be understood are skipped
    (save_products keeps the previous version of the file, so nothing is lost for good).
    Raises ProductFileError if the file exists but cannot be read."""
    if not os.path.exists(PRODUCTS_FILE):
        return []
    try:
        with open(PRODUCTS_FILE, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        raise ProductFileError(f"Could not read {PRODUCTS_FILE}: {e}")

    products = [p for p in (_parse_product_row(r) for r in rows) if p]
    if len(products) < len(rows):
        print(f"{len(rows) - len(products)} row(s) of {PRODUCTS_FILE} could not be understood and were skipped")
    # every product needs its own id; fill in missing or repeated ones
    seen = set()
    next_id = max([p["id"] for p in products] + [0]) + 1
    for p in products:
        if p["id"] <= 0 or p["id"] in seen:
            p["id"], next_id = next_id, next_id + 1
        seen.add(p["id"])
    return products


def save_products(products):
    """Write products.csv through a temp file that is swapped in, so a power cut cannot
    leave half a file, and keep the previous version as products.previous.csv.
    Returns True only if saved; otherwise shows why and returns False."""
    tmp = PRODUCTS_FILE + ".tmp"
    try:
        with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=PRODUCT_FIELDS)
            writer.writeheader()
            for p in products:
                writer.writerow({"id": p["id"], "barcode": p["barcode"], "name": p["name"],
                                 "price": f"{p['price']:.2f}", "stock": p["stock"],
                                 "case_size": p.get("case_size") or ""})
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(PRODUCTS_FILE):
            try:
                shutil.copy2(PRODUCTS_FILE, PRODUCTS_PREVIOUS_FILE)
            except OSError:
                pass     # no spare copy is not a reason to refuse the save
        os.replace(tmp, PRODUCTS_FILE)
        return True
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        messagebox.showerror(
            "Save Failed",
            f"Could not write {PRODUCTS_FILE}:\n{e}\n\n"
            "The change was NOT saved. If the file is open in Excel, close it and try again."
        )
        return False


def canonical_barcode(code):
    """One spelling for barcodes that mean the same product. A US/Canada UPC-A has 12
    digits, and the same product is the 13-digit EAN-13 with a leading 0 (a scanner can
    be set to send either, and Open Food Facts files it under the 13-digit form), so
    096619985012 and 0096619985012 are one barcode."""
    code = normalize_barcode(code)
    return "0" + code if len(code) == 12 else code


def find_product(products, barcode):
    wanted = canonical_barcode(barcode)
    if not wanted:
        return None         # products without a barcode are never found by scanning
    return next((p for p in products if canonical_barcode(p["barcode"]) == wanted), None)


def new_product(products, barcode, name, price, stock, case_size=0):
    """A new catalog entry with the next free id (not added to the list or saved yet).
    stock is a number of single units; case_size is how many units fit in one case (0 = unknown)."""
    return {"id": max([p["id"] for p in products] + [0]) + 1, "barcode": normalize_barcode(barcode),
            "name": name.strip(), "price": round(float(price), 2), "stock": int(stock),
            "case_size": int(case_size)}


def cases_text(stock, case_size):
    """The stock written in cases for the product list, e.g. "2 cases + 4" ("" if it has no case size)."""
    if case_size <= 1 or stock < 0:
        return ""
    full, rest = divmod(stock, case_size)
    text = f"{full} case" + ("" if full == 1 else "s")
    return f"{text} + {rest}" if rest else text


def adjust_stock(lines, direction):
    """Change the stock of every scanned line of a sale: direction -1 when the sale is
    completed, +1 when a saved sale is deleted. Lines typed in by price have no
    product_id and are skipped. Returns None if all is well, else a message to show."""
    changes = {}
    for line in lines:
        pid = line.get("product_id")
        if pid:
            changes[pid] = changes.get(pid, 0) + int(line.get("qty", 1))
    if not changes:
        return None
    try:
        products = load_products()
        for p in products:
            if p["id"] in changes:
                p["stock"] += direction * changes[p["id"]]
        if not save_products(products):
            return f"{PRODUCTS_FILE} could not be saved."
    except ProductFileError as e:
        return str(e)
    return None


def log_stock_removal(product, units, entered_as, reason, before, after):
    """Append one line to stock_removed.csv. Returns None if written, else the error text."""
    try:
        new_file = not os.path.exists(STOCK_LOG_FILE) or os.path.getsize(STOCK_LOG_FILE) == 0
        with open(STOCK_LOG_FILE, "a", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=STOCK_LOG_FIELDS)
            if new_file:
                writer.writeheader()
            writer.writerow({"datetime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                             "product_id": product["id"], "barcode": product["barcode"], "name": product["name"],
                             "units_removed": units, "entered_as": entered_as, "reason": reason,
                             "stock_before": before, "stock_after": after})
        return None
    except OSError as e:
        return str(e)


# ---------- Internet lookup of a barcode (Open Food Facts) ----------
def lookup_barcode_name(barcode, timeout=LOOKUP_TIMEOUT_S):
    """Ask the internet for the name of a barcode. Returns the name, or None if the
    database has no such product. No connection or a timeout raises OSError; an answer
    that cannot be read raises ValueError.

    A 12-digit UPC-A is asked for as its 13-digit EAN-13 form first (that is how Open
    Food Facts files US products), then as scanned; a 13-digit code starting with 0 is
    also tried in its 12-digit form. The second request is only made if the first finds
    nothing."""
    code = normalize_barcode(barcode)
    if len(code) == 12:
        candidates = ["0" + code, code]
    elif len(code) == 13 and code.startswith("0"):
        candidates = [code, code[1:]]
    else:
        candidates = [code]
    for candidate in candidates:
        name = _lookup_one(candidate, timeout)
        if name:
            return name
    return None


def _lookup_one(barcode, timeout):
    """One request for exactly this barcode (see lookup_barcode_name)."""
    url = LOOKUP_URL.format(barcode=urllib.parse.quote(barcode, safe=""))
    request = urllib.request.Request(url, headers={"User-Agent": LOOKUP_USER_AGENT,
                                                   "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None          # "no such product" can come back as an HTTP 404
        raise
    data = json.loads(body.decode("utf-8"))
    product = data.get("product") if isinstance(data, dict) else None
    if not isinstance(product, dict) or data.get("status") in (0, "0"):
        return None
    name = str(product.get("product_name") or product.get("generic_name") or "").strip()
    if not name:
        return None
    brand = str(product.get("brands") or "").split(",")[0].strip()
    if brand and brand.lower() not in name.lower():
        name = f"{brand} {name}"
    return name


def start_lookup(barcode):
    """Run the lookup in a background thread so the screen never freezes. Returns a
    queue that receives exactly one of ("found", name), ("missing", None) or
    ("error", message). Poll it from the Tk thread; never touch Tk from the thread."""
    results = queue.Queue()

    def work():
        try:
            name = lookup_barcode_name(barcode)
            results.put(("found", name) if name else ("missing", None))
        except Exception as e:        # whatever goes wrong, the dialog must hear about it
            results.put(("error", str(e) or e.__class__.__name__))

    threading.Thread(target=work, daemon=True).start()
    return results


# ---------- PDF Report ----------
def print_report(transactions, open_after=True, quiet=False):
    """Write the PDF report and return its file name (None if it could not be made).
    open_after=False only saves the file (the background monthly save).
    quiet=True raises an exception instead of showing a pop-up, so the caller decides
    how to report the failure."""
    if canvas is None:
        if quiet:
            raise RuntimeError("ReportLab is not installed (pip install reportlab)")
        messagebox.showerror("Error", "ReportLab not installed. Run: pip install reportlab")
        return None

    transactions = normalize_transactions(transactions)
    filename = f"financial_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"

    try:
        c = canvas.Canvas(filename, pagesize=LETTER)
        _, height = LETTER
        c.setFont("Helvetica-Bold", 16)
        c.drawString(200, height - 50, "Financial Report")
        c.setFont("Helvetica", 12)
        BOTTOM_MARGIN = 50
        pos_y = [height - 100]      # current line position; a list so the helpers below can move it

        def new_page():
            c.showPage()
            c.setFont("Helvetica", 12)
            pos_y[0] = height - 50

        def draw_line(x, text, font="Helvetica", size=12):
            """Every line goes through here, so none can be drawn into the bottom
            margin or past the edge of the page: the page-break check comes BEFORE
            the draw, for headers, items and totals alike."""
            if pos_y[0] < BOTTOM_MARGIN:
                new_page()
            c.setFont(font, size)
            c.drawString(x, pos_y[0], text)
            c.setFont("Helvetica", 12)
            pos_y[0] -= 20

        def need_room(lines):
            """Start a new page unless `lines` more lines fit on this one."""
            if pos_y[0] - 20 * (lines - 1) < BOTTOM_MARGIN:
                new_page()

        COL_LABEL, COL_COUNT, COL_TOTAL = 50, 400, 500      # x positions of the summary tables

        def table_row(label, count, total, bold=False):
            if pos_y[0] < BOTTOM_MARGIN:
                new_page()
            c.setFont("Helvetica-Bold" if bold else "Helvetica", 12)
            c.drawString(COL_LABEL, pos_y[0], label)
            c.drawRightString(COL_COUNT, pos_y[0], count if isinstance(count, str) else str(count))
            c.drawRightString(COL_TOTAL, pos_y[0], total if isinstance(total, str) else f"${total:.2f}")
            c.setFont("Helvetica", 12)
            pos_y[0] -= 20

        def summary_table(title, first_column, rows, undated):
            """A titled table. Its heading is kept with the first rows, and the
            column titles are repeated if the table runs onto another page."""
            need_room(4)
            draw_line(50, title, "Helvetica-Bold", 13)
            table_row(first_column, "Transactions", "Total", bold=True)
            body = list(rows)
            if undated:
                body.append(("(no usable date)", undated[0], undated[1]))
            for label, count, total in body:
                if pos_y[0] < BOTTOM_MARGIN:
                    new_page()
                    table_row(first_column, "Transactions", "Total", bold=True)
                table_row(label, count, total)
            pos_y[0] -= 10

        total_sales = sum(tx['total_amount'] for tx in transactions)
        draw_line(50, f"Total Sales: ${total_sales:.2f}   ({len(transactions)} transaction(s))",
                  "Helvetica-Bold", 12)
        pos_y[0] -= 10

        month_rows, month_undated = sales_by_month(transactions)
        summary_table("Sales by month", "Month", month_rows, month_undated)
        week_rows, week_undated = sales_by_week(transactions)
        summary_table("Sales by week (Monday to Sunday)", "Week", week_rows, week_undated)

        draw_line(50, "Transactions", "Helvetica-Bold", 13)
        for tx in transactions:
            draw_line(50, transaction_header(tx))
            for p in tx['products']:
                draw_line(70, f"{p['name']}: ${p['price']:.2f} x{p['qty']}")

        # Older files only: how sales were paid. Left out when no sale has a method.
        summary = payment_summary(transactions) if has_recorded_payments(transactions) else []

        # Keep "Total Sales" and its payment breakdown together on one page
        if pos_y[0] - 20 * (len(summary) + 1) < BOTTOM_MARGIN:
            new_page()
        else:
            pos_y[0] -= 20          # blank line between the transactions and the totals
        draw_line(50, f"Total Sales: ${total_sales:.2f}")
        for method, count, amount in summary:
            draw_line(70, f"{method}: {count} transaction(s), ${amount:.2f}")
        c.save()
    except Exception as e:
        if quiet:
            raise
        messagebox.showerror("Report Error", f"Could not create the PDF report:\n{e}")
        return None

    if open_after:
        try:
            if platform.system() == "Windows":
                os.startfile(filename)
            elif platform.system() == "Darwin":
                os.system(f"open '{filename}'")
            else:
                os.system(f"xdg-open '{filename}'")
        except Exception:
            messagebox.showinfo("Report Saved", f"PDF report saved as {filename}")
    return filename

LAST_BACKUP_FILE = "last_backup.json"  # tracks the last month we backed up, to avoid duplicates

def read_last_backup():
    """last_backup.json as a dict ({} if it is missing or unreadable)."""
    try:
        with open(LAST_BACKUP_FILE, "r") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}

def get_last_backup_month():
    return read_last_backup().get("last_backup_month")

def get_last_backup_time():
    """When the last monthly save finished, as "YYYY-MM-DD HH:MM:SS" (None if unknown)."""
    return read_last_backup().get("last_backup_time")

def set_last_backup_month(month_key, when=None):
    when = when or datetime.now()
    with open(LAST_BACKUP_FILE, "w") as f:
        json.dump({"last_backup_month": month_key,
                   "last_backup_time": when.strftime("%Y-%m-%d %H:%M:%S")}, f)

def monthly_status_text():
    """The short line shown in the register header about the monthly save."""
    when = parse_tx_datetime(get_last_backup_time())
    if when:
        return f"Last monthly save: {when.strftime('%b %d, %Y')}"
    month = get_last_backup_month()
    if month:
        try:
            return f"Last monthly save: {datetime.strptime(month, '%Y-%m').strftime('%b %Y')}"
        except ValueError:
            pass
    return "Last monthly save: none yet"

def monthly_backup_and_report(quiet=False):
    """Runs the monthly save and reports how it went, so a failure never vanishes into
    the console (this runs from root.after(), where exceptions are swallowed).
    Returns ("done", text), ("skipped", None) or ("failed", reason).
    quiet=False (start-up): pop-ups, and the PDF opens in the viewer.
    quiet=True (while the register is in use): no pop-up and no viewer; the files are
    just saved and the caller shows the outcome in the header."""
    try:
        message = _run_monthly_backup(quiet)
    except Exception as e:
        if not quiet:
            messagebox.showerror(
                "Monthly Backup Failed",
                f"The monthly backup did not complete:\n{e}"
            )
        return "failed", str(e)
    if message is None:
        return "skipped", None
    if not quiet:
        messagebox.showinfo("Monthly Backup", message)
    return "done", message


def _run_monthly_backup(quiet=False):
    """If no backup has been made yet this calendar month, copies the transaction file
    (and the product list), and saves a fresh PDF report. It does not matter which day of
    the month this happens: the register checks at start-up and then every minute while it
    is open, so the first start or the first minute after midnight on the 1st does it, and
    a store that is closed on the 1st still gets its backup at the next start.
    Returns the completion message, or None if there was nothing to do."""
    today = datetime.now()
    month_key = today.strftime("%Y-%m")

    if get_last_backup_month() == month_key:
        return None  # already backed up this month

    if not os.path.exists(TRANSACTION_FILE):
        return None  # nothing to back up yet; try again later

    # 1. Back up the transaction file
    backup_name = f"transactions_backup_{month_key}.json"
    shutil.copy(TRANSACTION_FILE, backup_name)
    products_backup = None
    if os.path.exists(PRODUCTS_FILE):       # the product list and stock counts are worth keeping too
        products_backup = f"products_backup_{month_key}.csv"
        shutil.copy(PRODUCTS_FILE, products_backup)

    log_backup = None
    if os.path.exists(STOCK_LOG_FILE):      # the record of destroyed stock too
        log_backup = f"stock_removed_backup_{month_key}.csv"
        shutil.copy(STOCK_LOG_FILE, log_backup)

    # 2. Save a fresh PDF report. It raises if the PDF cannot be written, so the month is
    #    not marked as done and the save is tried again.
    report_name = None
    transactions = load_transactions()
    if transactions:
        report_name = print_report(transactions, open_after=not quiet, quiet=True)

    # Only now is the month marked as done, so a failure above (disk full,
    # file locked...) is retried instead of being skipped.
    set_last_backup_month(month_key)

    saved_files = backup_name
    if products_backup:
        saved_files += f"\n{products_backup}"
    if log_backup:
        saved_files += f"\n{log_backup}"
    if report_name:
        saved_files += f"\n{report_name}"
    return f"Monthly backup complete for {today.strftime('%B %Y')}.\nSaved: {saved_files}"

# ---------- When the display may be switched off ----------
def display_off_allowed(t):
    """True if the clock time t is inside the window in which the display may be blanked
    (12:00 am to 4:00 am unless the settings say otherwise). The end hour is not included:
    at 4:00:00 the window is over."""
    start, end = DISPLAY_OFF_START_HOUR, DISPLAY_OFF_END_HOUR
    return start <= t.hour < end if start < end else (t.hour >= start or t.hour < end)


def next_off_window_start(t):
    """The first moment at or after t at which the display may be blanked."""
    if display_off_allowed(t):
        return t
    start = datetime.combine(t.date(), dtime(0)) + timedelta(hours=DISPLAY_OFF_START_HOUR)
    return start if start > t else start + timedelta(days=1)


def next_off_window_end(t):
    """The next moment after t at which the blanking window ends (when the display comes back)."""
    end = datetime.combine(t.date(), dtime(0)) + timedelta(hours=DISPLAY_OFF_END_HOUR)
    return end if end > t else end + timedelta(days=1)


# ---------- CD-7220 Display ----------
class CD7220Display:
    def __init__(self, root, port="COM3", baudrate=9600):
        self.root = root
        self.idle_job = None
        self.welcome_job = None     # the queued "Welcome" screen, tracked so it can be cancelled too
        self.off_job = None         # timer that blanks the display after a long period of no use
        self.wake_job = None        # timer that brings it back when the off window ends
        self.last_activity = datetime.now()
        self.is_off = False
        self.last_transaction = None
        self.keep_screen = lambda: False    # the register sets this: True while the cart has items
        self.last_screen = None             # (style, line1, line2) of the last item/total shown
        self.port, self.baudrate = port, baudrate
        self.last_error = None              # why the display could not be opened, if it could not

        self.ser = None
        self._open_port()
        # Blank the display even if the program ends without a normal close
        # (an unhandled error, for instance). Does nothing if already shut down.
        atexit.register(self.shutdown)

        # Show the greeting right away instead of leaving the freshly cleared screen
        # blank for the whole idle delay (IDLE_START_MS) after the app opens
        self.reset_idle_timer(hold_ms=STARTUP_GREETING_MS)

    def _open_port(self):
        """Open the serial port and clear the screen. Returns True if the display is there."""
        try:
            if serial is None:
                raise RuntimeError("pyserial not installed. Run: pip install pyserial")
            self.ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=1)
            self.last_error = None
            self.clear()
        except Exception as e:
            print(f"Could not open display: {e}")
            self.last_error = str(e) or e.__class__.__name__
            self.ser = None
        return self.ser is not None

    def restart(self):
        """The Restart Display button: let go of the port, open it again and redraw the
        screen. Fixes a display that was unplugged and plugged back in, was switched on
        after the app started, or shows garbage. Returns True if the display answered."""
        self.cancel_idle()
        self.cancel_off()
        old, self.ser = self.ser, None
        if old is not None:
            try:
                old.close()
            except Exception:
                pass        # it may already be gone: that is why we are restarting
        if not self._open_port():
            self.is_off = False
            return False
        self.reset_off_timer()      # a restart is use: the display stays on
        self.restore_screen()       # the item of a sale in progress, or the greeting
        return self.ser is not None

    # ---------- Core Display ----------
    def _write(self, payload):
        """Send bytes to the pole display. If the device has gone away mid-shift
        (cable knocked out, USB adapter reset), drop it and carry on -- a missing
        customer display must never be able to stop a sale."""
        if not self.ser:
            return False
        try:
            self.ser.write(payload)
            return True
        except Exception as e:
            print(f"Pole display disconnected, disabling it: {e}")
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
            self.cancel_idle()
            return False

    def clear(self):
        self._write(b'\x0C')

    def show_text(self, line1="", line2="", hold_ms=None):
        # Remembered even while the display is unplugged, so Restart Display can show it
        self.last_screen = ("left", line1, line2)
        if not self.ser:
            return

        self.cancel_idle()
        self.clear()
        self._write(line1.ljust(16)[:16].encode('ascii', errors='replace') + b'\r\n')
        self._write(line2.ljust(16)[:16].encode('ascii', errors='replace') + b'\r\n')

        if self.ser:            # still alive after those writes
            self.reset_idle_timer(hold_ms)

    def center_text(self, line1="", line2="", reset_idle=True, hold_ms=None):
        if reset_idle:
            self.last_screen = ("center", line1, line2)    # the idle loop itself is not remembered
        if not self.ser:
            return

        if reset_idle:
            self.cancel_idle()

        self.clear()
        self._write(line1.center(16)[:16].encode('ascii', errors='replace') + b'\r\n')
        self._write(line2.center(16)[:16].encode('ascii', errors='replace') + b'\r\n')

        if reset_idle and self.ser:
            self.reset_idle_timer(hold_ms)

    # ---------- Idle System ----------
    def reset_idle_timer(self, hold_ms=None):
        """The idle loop may start once the screen has been left alone for hold_ms
        (default IDLE_START_MS)."""
        self.cancel_idle()
        self.idle_job = self.root.after(hold_ms or IDLE_START_MS, self.start_idle)
        # Only called for real activity (an item, a total...) and never by the
        # idle loop itself, so the loop redrawing the screen cannot keep the
        # display from ever turning off.
        self.reset_off_timer()

    def cancel_idle(self):
        # Cancel BOTH scheduled jobs. The Welcome screen is queued a few seconds
        # after the date/time screen; if it were left alive it would still fire after a
        # TOTAL (or item) had been shown and paint over it.
        for attr in ("idle_job", "welcome_job"):
            job = getattr(self, attr)
            if job:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass        # window already gone
                setattr(self, attr, None)

    def start_idle(self):
        if not self.ser:
            return

        self.cancel_idle()      # never let two idle loops (or a stale Welcome) overlap
        if self.keep_screen():
            # Items are in the cart: the customer is looking at them. Leave the screen
            # alone and look again later (the cart may be finished or cancelled by then).
            self.idle_job = self.root.after(IDLE_START_MS, self.start_idle)
            return
        now = datetime.now()
        date_str = now.strftime("%m/%d/%Y")
        time_str = now.strftime("%I:%M %p")

        self.center_text(date_str, time_str, reset_idle=False)
        if not self.ser:
            return          # display died on that write, stop the idle loop

        self.welcome_job = self.root.after(IDLE_SCREEN_MS, self.show_welcome)
        self.idle_job = self.root.after(2 * IDLE_SCREEN_MS, self.start_idle)

    def show_welcome(self):
        self.welcome_job = None
        self.center_text("Welcome To", "EXAMPLE MART", reset_idle=False)

    # ---------- Turning the display off ----------
    def reset_off_timer(self):
        """The display is in use right now: start counting the quiet time again."""
        self.is_off = False
        self.last_activity = datetime.now()
        self.schedule_off()

    def _due_to_go_off(self):
        """The moment the display may next be blanked: DISPLAY_OFF_AFTER_MS after the last
        use, but never before the off window (12:00 am to 4:00 am) has begun."""
        return next_off_window_start(self.last_activity + timedelta(milliseconds=DISPLAY_OFF_AFTER_MS))

    def schedule_off(self):
        self.cancel_off()
        if self.ser:
            delay = max(int((self._due_to_go_off() - datetime.now()).total_seconds() * 1000) + 1, 1)
            self.off_job = self.root.after(delay, self.turn_off)

    def cancel_off(self):
        for attr in ("off_job", "wake_job"):
            job = getattr(self, attr)
            if job:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass        # window already gone
                setattr(self, attr, None)

    def note_activity(self):
        """Called for every key press or tap in the app: the POS is in use.
        Postpones turning the display off, and wakes it if it was already off."""
        if not self.ser:
            return
        was_off = self.is_off
        self.reset_off_timer()
        if was_off:
            self.restore_screen()

    def restore_screen(self):
        """Bring the display back after it was off."""
        if self.keep_screen() and self.last_screen:
            style, line1, line2 = self.last_screen      # a sale is in progress: bring the item back
            (self.show_text if style == "left" else self.center_text)(line1, line2)
        else:
            self.start_idle()       # bring the greeting back

    def turn_off(self):
        """Blank the display and stop the date/time + Welcome loop, but only inside the
        off window (12:00 am to 4:00 am) and only after a quiet spell. Anywhere else the
        display stays on and the check is simply made again later."""
        self.off_job = None
        if not self.ser:
            return
        now = datetime.now()
        quiet_until = self.last_activity + timedelta(milliseconds=DISPLAY_OFF_AFTER_MS)
        if not display_off_allowed(now) or now + timedelta(milliseconds=50) < quiet_until:
            self.schedule_off()
            return
        self.cancel_idle()
        self.clear()
        if DISPLAY_OFF_BYTES:
            self._write(DISPLAY_OFF_BYTES)
        self.is_off = True
        # The window ends at 4:00 am: the display must not stay dark after that
        wake_delay = max(int((next_off_window_end(now) - now).total_seconds() * 1000) + 1, 1)
        self.wake_job = self.root.after(wake_delay, self.wake_at_end_of_window)

    def wake_at_end_of_window(self):
        """4:00 am: the off window is over, so the display comes back by itself."""
        self.wake_job = None
        if not self.ser or not self.is_off:
            return
        self.reset_off_timer()      # counts as "in use" now: it will not go off again until tonight
        self.restore_screen()

    def shutdown(self):
        """Blank the display and release the port. Safe to call more than once."""
        if not self.ser:
            return
        self.cancel_idle()
        self.cancel_off()
        self.clear()
        if DISPLAY_OFF_BYTES:
            self._write(DISPLAY_OFF_BYTES)
        ser = self.ser              # _write sets it to None if the cable turned out to be unplugged
        if ser:
            try:
                ser.flush()         # make sure the clear actually leaves before the port closes
            except Exception:
                pass
            try:
                ser.close()
            except Exception:
                pass
        self.ser = None
        self.is_off = True

# ---------- A number box that always says what is being counted ----------
def ask_quantity(parent, title, message, unit, limit=None, choices=None, reasons=None,
                 preview=None, ok_text="OK"):
    """Modal box with a whole-number entry and the UNIT written right next to it, so nobody
    has to guess whether "5" means cases or single units.
      unit     the unit shown next to the box ("cases", "units in a case"...)
      choices  e.g. ["units", "cases"]: radio buttons next to the box replace the fixed unit
      reasons  a list of reasons to pick from (shown as radio buttons)
      limit    limit(unit) -> (largest allowed number, message shown if it is exceeded)
      preview  preview(number, unit) -> a line shown under the box as the number is typed,
               e.g. "= 48 units: stock 96 -> 48 units"
    Returns the number; or (number, unit, reason) when choices or reasons are used;
    None if cancelled."""
    result = {"value": None}
    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.configure(bg=BG, padx=26, pady=20)
    dlg.transient(parent)
    dlg.resizable(False, False)

    tk.Label(dlg, text=message, font=("Arial", 14), bg=BG, fg=TEXT, justify="left",
             wraplength=480).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))

    amount_var = tk.StringVar()
    unit_var = tk.StringVar(value=(choices or [unit])[0])
    reason_var = tk.StringVar(value=(reasons or [""])[0])
    entry = tk.Entry(dlg, textvariable=amount_var, font=("Arial", 22, "bold"), width=8, justify="right",
                     bg=LCD_BG, fg=TEXT, insertbackground=TEXT, relief="flat", highlightthickness=2,
                     highlightbackground=KEY, highlightcolor=GREEN)
    entry.grid(row=1, column=0, sticky="w", ipady=6)
    if choices:
        unit_box = tk.Frame(dlg, bg=BG)
        unit_box.grid(row=1, column=1, sticky="w", padx=(12, 0))
        for c in choices:
            tk.Radiobutton(unit_box, text=c, value=c, variable=unit_var, font=("Arial", 16, "bold"),
                           bg=BG, fg=TEXT, selectcolor=KEY, activebackground=BG, activeforeground=TEXT,
                           highlightthickness=0).pack(side="left", padx=4)
    else:
        tk.Label(dlg, text=unit, font=("Arial", 18, "bold"), bg=BG, fg=GREEN).grid(
            row=1, column=1, sticky="w", padx=(12, 0))

    row = 2
    if reasons:
        tk.Label(dlg, text="Reason", font=("Arial", 13), bg=BG, fg=MUTED).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(14, 0))
        reason_box = tk.Frame(dlg, bg=BG)
        reason_box.grid(row=row + 1, column=0, columnspan=2, sticky="w")
        for i, r in enumerate(reasons):
            tk.Radiobutton(reason_box, text=r, value=r, variable=reason_var, font=("Arial", 14),
                           bg=BG, fg=TEXT, selectcolor=KEY, activebackground=BG, activeforeground=TEXT,
                           highlightthickness=0).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 18))
        row += 2

    info_var = tk.StringVar()
    info_label = tk.Label(dlg, textvariable=info_var, font=("Arial", 13), bg=BG, fg=MUTED, wraplength=480,
                          justify="left", height=2, anchor="nw")
    info_label.grid(row=row, column=0, columnspan=2, sticky="w", pady=(12, 4))

    def check():
        """-> (number or None, text to show, is_error)"""
        text, u = amount_var.get().strip(), unit_var.get()
        if not text:
            return None, f"Type a whole number of {u}.", False
        if not text.isdigit() or int(text) < 1:
            return None, f"The amount must be a whole number of {u}, 1 or more.", True
        n = int(text)
        if limit:
            top, why = limit(u)
            if n > top:
                return None, why, True
        return n, (preview(n, u) if preview else ""), False

    def refresh(*_):
        n, text, is_error = check()
        info_var.set(text)
        info_label.config(fg=RED_HOVER if is_error else (GREEN if n else MUTED))

    def close():
        dlg.grab_release()
        dlg.destroy()

    def ok():
        n, text, is_error = check()
        if n is None:
            info_var.set(text)
            info_label.config(fg=RED_HOVER)
            return
        result["value"] = (n, unit_var.get(), reason_var.get()) if (choices or reasons) else n
        close()

    buttons = tk.Frame(dlg, bg=BG)
    buttons.grid(row=row + 1, column=0, columnspan=2, pady=(10, 0))
    styled_button(buttons, ok_text, ok, GREEN, GREEN_HOVER, width=10, height=2,
                  font=("Arial", 14, "bold")).pack(side="left", padx=6)
    styled_button(buttons, "Cancel", close, KEY, KEY_HOVER, width=10, height=2,
                  font=("Arial", 14, "bold")).pack(side="left", padx=6)

    amount_var.trace_add("write", refresh)
    unit_var.trace_add("write", refresh)
    entry.bind("<Return>", lambda e: ok())
    dlg.bind("<Escape>", lambda e: close())
    dlg.protocol("WM_DELETE_WINDOW", close)
    refresh()

    dlg.update_idletasks()
    x = parent.winfo_rootx() + max((parent.winfo_width() - dlg.winfo_reqwidth()) // 2, 0)
    y = parent.winfo_rooty() + max((parent.winfo_height() - dlg.winfo_reqheight()) // 2, 0)
    dlg.geometry(f"+{x}+{y}")
    dlg.wait_visibility()
    dlg.grab_set()
    dlg.focus_force()
    entry.focus_set()
    parent.wait_window(dlg)
    return result["value"]


# ---------- POS App ----------
class POSApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Convenience Store POS")
        self.current_input = tk.StringVar()
        self.products = []
        self.last_transaction = None
        self.digit_buffer = ""     # raw digits behind the formatted price

        # Barcode scanner detection (see on_digit)
        self.scan_digits = []      # digits of the fast run being read
        self.scan_taken = 0        # how many of them already reached the price box
        self.scan_last_time = 0.0
        self.scan_active = False   # True once the run is fast enough to be a scanner
        self.scan_job = None
        self.products_win = None   # the Products window, while it is open

        # Initialize display
        self.display = CD7220Display(self.root, port="COM3")
        self.display.keep_screen = lambda: bool(self.products)      # items in the cart stay on the display
        self.root.configure(bg=BG)
        # Configure grid to shift layout to the right in full screen
        self.root.columnconfigure(0, weight=1)  # Empty column on the left takes extra space
        self.root.columnconfigure(1, weight=0)
        self.root.columnconfigure(2, weight=0)
        self.root.rowconfigure(2, weight=1)     # content row grows, so the cart always fits the screen

        # --- Header: store name + live clock ---
        header = tk.Frame(root, bg=PANEL)
        header.grid(row=0, column=0, columnspan=3, sticky="ew")
        tk.Label(header, text="EXAMPLE MART", font=("Arial", 22, "bold"),
                 bg=PANEL, fg=TEXT).pack(side="left", padx=20, pady=10)
        self.clock_label = tk.Label(header, font=("Arial", 16), bg=PANEL, fg=MUTED)
        self.clock_label.pack(side="right", padx=20)
        # Small status line for the automatic monthly save (never a pop-up while the register is in use)
        self.monthly_label = tk.Label(header, font=("Arial", 11), bg=PANEL, fg=MUTED)
        self.monthly_label.pack(side="right", padx=10)
        self.monthly_retry_at = 0.0     # after a failed save: do not retry before this time
        self.show_monthly_status()
        tk.Frame(root, bg=GREEN, height=3).grid(row=1, column=0, columnspan=3, sticky="ew")
        self.tick_clock()

        # --- Layout ---
        left_frame = tk.Frame(root, bg=BG)
        left_frame.grid(row=2, column=1, padx=10, pady=10, sticky="n")
        right_frame = tk.Frame(root, bg=PANEL, padx=10, pady=8)
        right_frame.grid(row=2, column=2, padx=10, pady=10, sticky="ns")

        # Input field. Read-only on purpose: every keystroke is routed through
        # button_press, so the text on screen and the digit buffer behind it
        # can never drift apart.
        price_row = tk.Frame(left_frame, bg=BG)
        price_row.grid(row=0, column=0, columnspan=4, padx=5, pady=(5, 10), sticky="ew")
        tk.Label(price_row, text="$", font=("Arial", 28, "bold"), bg=BG, fg=GREEN).pack(side="left", padx=(0, 8))
        self.entry = tk.Entry(
            price_row,
            textvariable=self.current_input,
            font=("Arial", 28, "bold"),
            justify="right",
            state="readonly",
            readonlybackground=LCD_BG,
            fg=LCD_FG,
            relief="flat",
            highlightthickness=2,
            highlightbackground=KEY,
            highlightcolor=GREEN
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=8)     # the "$" before it says the unit
        self.entry.focus_set()

        # Digits from the number row and the numeric keypad
        # (on_digit tells a person typing from a barcode scanner typing)
        for d in "0123456789":
            self.entry.bind(d, lambda e, t=d: self.on_digit(t))
            self.entry.bind(f"<KP_{d}>", lambda e, t=d: self.on_digit(t))
        self.entry.bind("<KeyPress-period>", lambda e: self.button_press("."))
        self.entry.bind("<KP_Decimal>", lambda e: self.button_press("."))
        self.entry.bind("<BackSpace>", lambda e: self.backspace())

        self.entry.bind("<KeyPress-plus>", lambda e: self.add_product())
        self.entry.bind("<KP_Add>", lambda e: self.add_product())
        self.entry.bind("<KeyPress-equal>", lambda e: self.print_last_receipt())
        self.entry.bind("<Escape>", lambda _: self.clear_input())
        self.entry.bind("<KP_Enter>", lambda e: self.on_enter())
        self.entry.bind("<Return>", lambda e: self.on_enter())
        buttons = [
            ("0", 4, 0), ("7", 1, 0), ("8", 1, 1), 
            ("9", 1, 2), ("4", 2, 0), ("5", 2, 1), 
            ("6", 2, 2), ("1", 3, 0), ("2", 3, 1), 
            ("3", 3, 2), (".", 4, 1), ("C", 4, 2)
        ]

        for text, r, c in buttons:
            if text == "C":
                bg, hover = RED, RED_HOVER
            else:
                bg, hover = KEY, KEY_HOVER
            styled_button(left_frame, text, lambda t=text: self.button_press(t), bg, hover,
                          width=8, height=3, font=("Arial", 18, "bold")
                          ).grid(row=r, column=c, padx=3, pady=3)

        # Action buttons frame (right side of number pad) - built once, not per key
        action_frame = tk.Frame(left_frame, bg=BG)
        action_frame.grid(row=1, column=3, rowspan=4, padx=10)

        action_font = ("Arial", 14, "bold")
        styled_button(action_frame, "+", self.add_product, BLUE, BLUE_HOVER,
                      width=6, height=2, font=("Arial", 20, "bold")).pack(pady=3, fill="x")
        styled_button(action_frame, "Total", self.finish_sale, GREEN, GREEN_HOVER,
                      width=8, height=3, font=action_font).pack(pady=3)
        # Total is the main button, so it is the tallest; the rest are 2 lines high so that six
        # buttons are no taller than the keypad
        styled_button(action_frame, "View\nReport", self.view_report, PURPLE, PURPLE_HOVER,
                      width=8, height=2, font=action_font).pack(pady=3)
        styled_button(action_frame, "Print\nReceipt", self.print_last_receipt, TEAL, TEAL_HOVER,
                      width=8, height=2, font=action_font).pack(pady=3)
        styled_button(action_frame, "Cancel\nLast", self.delete_last, AMBER, AMBER_HOVER,
                      fg=BG, width=8, height=2, font=action_font).pack(pady=3)
        styled_button(action_frame, "Products\n& Stock", self.open_products, KEY, KEY_HOVER,
                      width=8, height=2, font=action_font).pack(pady=3)

        # Right side cart
        tk.Label(right_frame, text="Cart / Items", font=("Arial", 16, "bold"),
                 bg=PANEL, fg=TEXT).pack(pady=5)

        # The total and the two buttons are packed to the bottom FIRST, then the
        # list takes whatever height is left -- so they can never be pushed
        # off the bottom of a small screen.
        self.total_label = tk.Label(right_frame, text="Total: $0.00", font=("Arial", 26, "bold"),
                                    bg=PANEL, fg=GREEN)
        self.total_label.pack(side="bottom", pady=10)

        styled_button(right_frame, "Cancel Sale (Clear Cart)", self.cancel_sale,
                      RED, RED_HOVER, width=30, height=2,
                      font=("Arial", 12, "bold")).pack(side="bottom", pady=2)
        styled_button(right_frame, "Delete Selected Item", self.remove_selected_item,
                      AMBER, AMBER_HOVER, fg=BG, width=30, height=2,
                      font=("Arial", 12, "bold")).pack(side="bottom", pady=(8, 4))

        cart_frame = tk.Frame(right_frame, bg=PANEL)
        cart_frame.pack(fill="both", expand=True)
        cart_scrollbar = tk.Scrollbar(cart_frame, orient="vertical")
        self.product_list = tk.Listbox(cart_frame, width=40, height=10, font=("Arial", 14),
                                       bg=ROW_A, fg=TEXT, relief="flat", bd=0,
                                       highlightthickness=0, activestyle="none",
                                       selectbackground=BLUE, selectforeground=TEXT,
                                       yscrollcommand=cart_scrollbar.set)
        cart_scrollbar.config(command=self.product_list.yview)
        cart_scrollbar.pack(side="right", fill="y")
        self.product_list.pack(side="left", fill="both", expand=True)

        # --- Restart Display: lower left corner of the register ---
        restart_box = tk.Frame(root, bg=BG)
        restart_box.place(relx=0.0, rely=1.0, x=14, y=-14, anchor="sw")
        self.restart_display_button = styled_button(
            restart_box, "Restart Display", self.restart_display, KEY, KEY_HOVER,
            width=15, height=2, font=("Arial", 12, "bold"))
        self.restart_display_button.pack(side="left")
        self.display_status = tk.Label(restart_box, text="", font=("Arial", 11), bg=BG, fg=MUTED,
                                       justify="left", wraplength=560)
        self.display_status.pack(side="left", padx=(10, 0))
        self.display_status_job = None

        # Run the monthly backup check shortly after the window is up, then keep checking
        # while the register stays open (it may be left on past midnight on the 1st)
        self.root.after(500, self.monthly_startup_check)

        # Closing the window blanks the customer display first
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        # Any key press or tap anywhere in the app means the POS is in use
        # (add="+" keeps all the existing key bindings working)
        self.root.bind_all("<KeyPress>", self.on_user_activity, add="+")
        self.root.bind_all("<ButtonPress>", self.on_user_activity, add="+")

    def on_user_activity(self, event=None):
        self.display.note_activity()

    def on_close(self):
        self.display.shutdown()
        self.root.destroy()

    # --- Customer display ---
    def restart_display(self):
        """Restart Display button: reconnect the customer display and redraw it."""
        ok = self.display.restart()
        if ok:
            text, colour = f"Display restarted ({self.display.port})", GREEN
        else:
            text, colour = (f"Display not found on {self.display.port}: {self.display.last_error}\n"
                            "Check the cable and power, then press again."), RED_HOVER
        self.display_status.config(text=text, fg=colour)
        if self.display_status_job:
            self.root.after_cancel(self.display_status_job)
        self.display_status_job = self.root.after(DISPLAY_STATUS_MS, self._clear_display_status)
        self.entry.focus_force()        # so the next scan's digits go to the price box

    def _clear_display_status(self):
        self.display_status_job = None
        self.display_status.config(text="")

    # --- Monthly save ---
    def show_monthly_status(self, failed=False):
        if failed:
            self.monthly_label.config(text="Monthly save FAILED - will retry", fg=RED)
        else:
            self.monthly_label.config(text=monthly_status_text(), fg=MUTED)

    def monthly_startup_check(self):
        """At start-up the save keeps its pop-up (and opens the PDF), as always."""
        try:
            status, _ = monthly_backup_and_report(quiet=False)
            if status == "failed":
                self.monthly_retry_at = time.time() + MONTHLY_RETRY_S
            self.show_monthly_status(failed=(status == "failed"))
        finally:
            self.root.after(MONTHLY_CHECK_MS, self.monthly_tick)

    def monthly_tick(self):
        """While the register is open: once a minute, quietly save if a new month has begun."""
        try:
            if time.time() >= self.monthly_retry_at:
                status, _ = monthly_backup_and_report(quiet=True)
                if status == "failed":
                    self.monthly_retry_at = time.time() + MONTHLY_RETRY_S
                    self.show_monthly_status(failed=True)
                elif status == "done":
                    self.show_monthly_status()
        finally:
            self.root.after(MONTHLY_CHECK_MS, self.monthly_tick)

    def tick_clock(self):
        self.clock_label.config(text=datetime.now().strftime("%a %b %d, %Y   %I:%M:%S %p"))
        self.root.after(1000, self.tick_clock)

    # --- Barcode scanner ---
    def _price_len(self):
        return len(self.digit_buffer) if AUTO_DECIMAL else len(self.current_input.get())

    def reset_scan(self):
        self.scan_digits = []
        self.scan_taken = 0
        self.scan_active = False
        if self.scan_job:
            try:
                self.root.after_cancel(self.scan_job)
            except tk.TclError:
                pass        # window already gone
            self.scan_job = None

    def _arm_scan_timer(self):
        """A scanner that sends no Enter is accepted once it has been quiet for a moment."""
        if self.scan_job:
            self.root.after_cancel(self.scan_job)
        self.scan_job = self.root.after(SCAN_IDLE_MS, self._scan_idle)

    def _scan_idle(self):
        self.scan_job = None
        if self.scan_active:
            self.finish_scan()

    def on_digit(self, ch):
        """Every digit key from the keyboard or keypad comes through here.

        A person presses digits well over 50 ms apart; a USB scanner "types" a whole
        barcode in a few milliseconds. The first digits of a run are treated as normal
        typing (they cannot be told apart yet), but as soon as SCAN_TRIGGER_DIGITS digits
        arrive in a fast run it is a scanner: the digits of this run that already reached
        the price box are taken back, and the rest are collected as a barcode instead."""
        now = time.monotonic()
        continuing = bool(self.scan_digits) and (now - self.scan_last_time) <= SCAN_MAX_GAP_S
        self.scan_last_time = now

        if not continuing:
            if self.scan_active:
                self.finish_scan()          # the previous run was a scan that sent no Enter
            self.scan_digits = [ch]
            before = self._price_len()
            self.button_press(ch)
            self.scan_taken = self._price_len() - before
            return

        self.scan_digits.append(ch)
        if self.scan_active:
            self._arm_scan_timer()          # a scanner is typing: keep it out of the price box
        elif len(self.scan_digits) >= SCAN_TRIGGER_DIGITS:
            for _ in range(self.scan_taken):
                self.backspace()            # take back what this run put into the price box
            self.scan_taken = 0
            self.scan_active = True
            self._arm_scan_timer()
        else:
            before = self._price_len()
            self.button_press(ch)
            self.scan_taken += self._price_len() - before

    def on_enter(self):
        """Enter ends a scan; otherwise it is the Total key, as before."""
        if self.scan_active:
            self.finish_scan()
            return "break"
        self.reset_scan()
        self.finish_sale()

    def finish_scan(self):
        barcode = "".join(self.scan_digits)
        self.reset_scan()
        if len(barcode) < SCAN_MIN_DIGITS:
            messagebox.showwarning("Scan", f"That barcode ({barcode}) is too short to be right.\nTry scanning it again.")
            return
        self.handle_barcode(barcode)

    def handle_barcode(self, barcode):
        """A barcode was scanned: known product -> into the cart; unknown -> add it first."""
        try:
            product = find_product(load_products(), barcode)
        except ProductFileError as e:
            messagebox.showerror("Products file", f"{e}\n\nThe scan was ignored and nothing was changed.")
            return
        if product is None:
            if barcode_looks_complete(barcode) or messagebox.askyesno(
                    "Unusual barcode",
                    f"{barcode} does not look like a complete product barcode (wrong length or "
                    "check digit).\nThe scanner may have missed a digit.\n\nAdd it as a new product anyway?",
                    default="no"):
                product = self.product_form(self.root, barcode=barcode)     # None if cancelled
        if product is not None:
            self.add_scanned_product(product)
        self.entry.focus_force()    # after any pop-up, so the next scan's FIRST digit is not lost

    def add_scanned_product(self, product):
        for line in self.products:          # already in the cart: one more of it
            if line.get("product_id") == product["id"]:
                line["qty"] += 1
                break
        else:
            line = {"name": product["name"], "price": product["price"], "qty": 1,
                    "product_id": product["id"], "barcode": product["barcode"]}
            self.products.append(line)
        self.update_product_list()
        # Customer display: the product name on line 1, the price on line 2
        price = f"${line['price']:.2f}"
        self.display.show_text(product["name"], price if line["qty"] == 1 else f"x{line['qty']}  {price}")

    # --- Button / Input ---
    def button_press(self, char):
        if char == "C":
            self.clear_input()
        elif char == "+":
            self.add_product()
        elif char == "=":
            self.print_last_receipt()
        elif char == "/":
            self.remove_last_item()
        elif char == ".":
            self.press_decimal()
        elif char.isdigit():
            self.press_digit(char)

    # Handles a digit, sliding the decimal point along as digits arrive
    def press_digit(self, char):
        if not AUTO_DECIMAL:
            self.current_input.set(self.current_input.get() + char)
            return
        if len(self.digit_buffer) >= MAX_PRICE_DIGITS:
            return  # already at the price ceiling, ignore extra digits
        self.digit_buffer += char
        self.current_input.set(format_price_from_digits(self.digit_buffer))

    # The "." key has nothing to do in auto-decimal mode, so it is ignored there
    def press_decimal(self):
        if AUTO_DECIMAL:
            return
        if "." not in self.current_input.get():
            self.current_input.set(self.current_input.get() + ".")

    # Removes the digit entered most recently
    def backspace(self):
        if not AUTO_DECIMAL:
            self.current_input.set(self.current_input.get()[:-1])
            return
        self.digit_buffer = self.digit_buffer[:-1]
        self.current_input.set(
            format_price_from_digits(self.digit_buffer) if self.digit_buffer else ""
        )

    # Clears input
    def clear_input(self):
        self.digit_buffer = ""
        self.current_input.set("")
    
    # Clears last transaction
    def delete_last(self):
        transactions = load_transactions()
        if not transactions:
            messagebox.showinfo("No Transactions", "No transactions to delete.")
            return

        last_txn = transactions[-1]

        confirm = messagebox.askyesno(
            "Confirm Delete",
             f"Delete Transaction #{last_txn['id']} from {last_txn['datetime']} totaling ${last_txn['total_amount']:.2f}?")
        if not confirm:
            return
        transactions.pop()
        if not save_transactions(transactions):
            return

        # Scanned items go back into stock
        problem = adjust_stock(last_txn.get("products") or [], +1)
        if problem:
            messagebox.showwarning("Stock not updated",
                                   f"The sale was deleted, but its items could not be put back in stock:\n{problem}")

        self.display.show_text("Transaction", "Deleted")
        messagebox.showinfo("Deleted", f"Transaction #{last_txn['id']} has been deleted.")
        self.entry.focus_force()
    # Cancels the entire current sale / clears the cart
    def cancel_sale(self):
        if not self.products:
            messagebox.showinfo("Empty Cart", "Cart is already empty.")
            return
        confirm = messagebox.askyesno(
            "Cancel Sale",
            "Cancel the current sale and clear all items in the cart?"
        )
        if confirm:
            self.products = []
            self.update_product_list()
            self.clear_input()
            self.display.show_text("SALE", "CANCELLED")

    # Removes last item in cart
    def remove_last_item(self):
        if not self.products:
            messagebox.showinfo("Empty Cart", "No items to remove.")
            return

        removed_item = self.products.pop()

        self.update_product_list()

        self.display.show_text(
            "REMOVED",
            removed_item["name"][:16]
        )

    # Removes a selected item from the cart listbox
    def remove_selected_item(self):
        selection = self.product_list.curselection()
        if not selection:
            messagebox.showinfo("No Selection", "Please select an item in the cart to delete.")
            return
        index = selection[0]
        removed_item = self.products[index]
        confirm = messagebox.askyesno(
            "Delete Item",
            f"Remove '{removed_item['name']} - ${removed_item['price']:.2f}' from the cart?"
        )
        if confirm:
            self.products.pop(index)
            self.update_product_list()
            self.display.show_text("REMOVED", removed_item["name"][:16])

    # --- Product management ---
    def add_product(self):
        text = self.current_input.get().strip()

        if not text:
            if self.products:
                self.products[-1]["qty"] += 1
                self.update_product_list()
                # Scroll updated quantity on display
                self.display.show_text(
                    f"{self.products[-1]['name']} x{self.products[-1]['qty']}",
                    f"${self.products[-1]['price']:.2f}"
                )
            return

        try:
            price = float(text)
        except ValueError:
            messagebox.showerror("Invalid", "Enter a valid number")
            return

        item_index = len(self.products) + 1
        self.products.append({"name": f"Item {item_index}", "price": price, "qty": 1})
        self.update_product_list()
        self.clear_input()

        # Display item name and quantity on line 0, price on line 1
        self.display.show_text(
            f"{self.products[-1]['name']} x{self.products[-1]['qty']}",
            f"${self.products[-1]['price']:.2f}"
        )

    def update_product_list(self):
        self.product_list.delete(0, tk.END)
        for i, item in enumerate(self.products):
            self.product_list.insert(tk.END, f"{item['name']} - ${item['price']:.2f} x{item['qty']}")
            self.product_list.itemconfig(i, bg=ROW_A if i % 2 == 0 else ROW_B)   # zebra rows
        total = sum(p["price"]*p["qty"] for p in self.products)
        self.total_label.config(text=f"Total: ${total:.2f}")

    # --- Transactions ---
    def finish_sale(self):
        if not self.products:
            messagebox.showwarning("Empty", "No products in cart")
            return

        for p in self.products:
            p.setdefault("qty", 1)

        total_amount = sum(p["price"]*p["qty"] for p in self.products)
        
        # The customer sees the amount
        self.display.center_text("TOTAL", f"${total_amount:.2f}")

        # Total saves the sale straight away: there is no payment-method question
        # (cancel a saved sale afterwards with Cancel Last)
        transactions = load_transactions()
        transaction = {
            "id": len(transactions)+1,
            "datetime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "products": self.products,
            "total_amount": total_amount
        }
        transactions.append(transaction)
        if not save_transactions(transactions):
            return      # leave the cart intact so the sale can be retried
        self.last_transaction = transaction

        # Show the total again so it stays up (TOTAL_HOLD_MS) while the customer pays
        self.display.center_text("TOTAL", f"${total_amount:.2f}", hold_ms=TOTAL_HOLD_MS)

        # The sale is saved first (it matters most); then the scanned items leave stock
        problem = adjust_stock(transaction["products"], -1)
        if problem:
            messagebox.showwarning("Stock not updated",
                                   f"The sale was saved, but the stock counts could not be updated:\n{problem}")

        messagebox.showinfo(
            "Saved",
            f"Transaction #{transaction['id']} saved\nTotal: ${total_amount:.2f}"
        )
        self.products = []
        self.update_product_list()
        self.entry.focus_force()        # so the next scan's first digit is not lost

    # --- Products and stock ---
    def product_form(self, parent, barcode="", product=None):
        """Modal form to add a product (product=None) or edit one. When there is a barcode and
        no name yet it searches the internet for the name in the background (you can edit it).
        Saves to products.csv itself. Returns the saved product, or None if cancelled."""
        editing = product is not None
        result = {"product": None}
        lookup = {"queue": None, "job": None}

        dlg = tk.Toplevel(parent)
        dlg.title("Edit Product" if editing else "New Product")
        dlg.configure(bg=BG, padx=26, pady=20)
        dlg.transient(parent)
        dlg.resizable(False, False)

        barcode_var = tk.StringVar(value=product["barcode"] if editing else normalize_barcode(barcode))
        name_var = tk.StringVar(value=product["name"] if editing else "")
        price_var = tk.StringVar(value=f"{product['price']:.2f}" if editing else "")
        case_var = tk.StringVar(value=str(product.get("case_size") or "") if editing else "")
        stock_var = tk.StringVar(value=str(product["stock"]) if editing else "0")
        status_var = tk.StringVar()

        tk.Label(dlg, text="Edit product" if editing else "New product", font=("Arial", 20, "bold"),
                 bg=BG, fg=TEXT).grid(row=0, column=0, columnspan=3, sticky="w")
        tk.Label(dlg, textvariable=status_var, font=("Arial", 12), bg=BG, fg=MUTED, wraplength=440,
                 justify="left", height=3, anchor="nw").grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 8))

        def field(row, label, var, unit=None, unit_var=None):
            """A labelled entry. Numbers always get their unit written to the right of the box."""
            tk.Label(dlg, text=label, font=("Arial", 13), bg=BG, fg=TEXT).grid(row=row, column=0, sticky="e", padx=(0, 12), pady=5)
            width = 28 if unit is None and unit_var is None else 12
            entry = tk.Entry(dlg, textvariable=var, font=("Arial", 16), width=width, bg=LCD_BG, fg=TEXT,
                             insertbackground=TEXT, relief="flat", highlightthickness=2,
                             highlightbackground=KEY, highlightcolor=GREEN)
            entry.grid(row=row, column=1, sticky="w", pady=5, ipady=4)
            if unit is not None or unit_var is not None:
                tk.Label(dlg, text=unit or "", textvariable=unit_var, font=("Arial", 14, "bold"), bg=BG,
                         fg=GREEN, anchor="w").grid(row=row, column=2, sticky="w", padx=(10, 0))
            return entry

        stock_unit_var = tk.StringVar(value="units" if editing else "cases")
        barcode_entry = field(2, "Barcode (optional)", barcode_var)
        name_entry = field(3, "Name", name_var)
        price_entry = field(4, "Price", price_var, "$ per unit")
        case_entry = field(5, "Units in a case", case_var, "units per case")
        # New products are counted in CASES (the program multiplies by the units in a case);
        # an existing product's count is shown and corrected in single units.
        stock_entry = field(6, "Stock now" if editing else "In stock", stock_var, unit_var=stock_unit_var)

        def show_units(*_):
            """New product: say what the cases come to in single units, as it is typed."""
            if editing:
                return
            try:
                stock_unit_var.set(f"cases  (= {int(case_var.get()) * int(stock_var.get())} units)")
            except ValueError:
                stock_unit_var.set("cases")
        case_var.trace_add("write", show_units)
        stock_var.trace_add("write", show_units)
        show_units()

        def close():
            if lookup["job"]:
                dlg.after_cancel(lookup["job"])
                lookup["job"] = None
            dlg.grab_release()
            dlg.destroy()

        def poll():
            """Collect the internet answer without freezing the screen."""
            lookup["job"] = None
            if not dlg.winfo_exists():
                return
            try:
                kind, value = lookup["queue"].get_nowait()
            except queue.Empty:
                lookup["job"] = dlg.after(100, poll)
                return
            if kind == "found":
                if not name_var.get().strip():
                    name_var.set(value)
                status_var.set(f"Found on the internet: {value}\nCheck the name, type the price, then Save.")
            elif kind == "missing":
                status_var.set("Not found on the internet.\nType the name yourself.")
            else:
                status_var.set(f"Could not search the internet ({value}).\nType the name yourself.")

        def search():
            code = normalize_barcode(barcode_var.get())
            if len(code) < SCAN_MIN_DIGITS:
                status_var.set("Type or scan the whole barcode first (it is only needed for the internet search).")
                return
            status_var.set("Searching the internet for this barcode...")
            if lookup["job"]:
                dlg.after_cancel(lookup["job"])
            lookup["queue"] = start_lookup(code)
            lookup["job"] = dlg.after(100, poll)

        def save():
            code = normalize_barcode(barcode_var.get())
            name = name_var.get().strip()
            if code and len(code) < SCAN_MIN_DIGITS:
                messagebox.showerror("Barcode", f"The barcode needs at least {SCAN_MIN_DIGITS} digits, "
                                                "or leave it empty if the product has none.", parent=dlg)
                return
            if not name:
                messagebox.showerror("Name", "Please type the product name.", parent=dlg)
                return
            try:
                price = float(price_var.get().replace("$", "").strip())
                if price <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Price", "Please type the price, for example 2.49.", parent=dlg)
                return
            try:
                case_size = int(case_var.get().strip() or 0)
                if case_size < 0:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Units in a case", "Units in a case must be a whole number.", parent=dlg)
                return
            if case_size == 0 and (not editing or product.get("case_size")):
                messagebox.showerror("Units in a case", "Please type how many units fit in one case "
                                                        "(type 1 if it does not come in cases).", parent=dlg)
                return
            try:
                count = int(stock_var.get().strip() or 0)
            except ValueError:
                messagebox.showerror("Stock", ("Stock" if editing else "Cases") + " must be a whole number.", parent=dlg)
                return
            if not editing and count < 0:
                messagebox.showerror("Stock", "Cases cannot be negative.", parent=dlg)
                return
            stock = count if editing else count * case_size      # the file keeps single units
            try:
                catalog = load_products()
            except ProductFileError as e:
                messagebox.showerror("Products file", str(e), parent=dlg)
                return
            clash = next((p for p in catalog if code and canonical_barcode(p["barcode"]) == canonical_barcode(code)
                          and (not editing or p["id"] != product["id"])), None)
            if clash:
                messagebox.showerror("Barcode in use", f"That barcode already belongs to '{clash['name']}'.", parent=dlg)
                return
            if editing:
                saved = next((p for p in catalog if p["id"] == product["id"]), None)
                if saved is None:
                    messagebox.showerror("Product", "This product no longer exists in the products file.", parent=dlg)
                    return
                saved.update(barcode=code, name=name, price=round(price, 2), stock=stock, case_size=case_size)
            else:
                saved = new_product(catalog, code, name, price, stock, case_size)
                catalog.append(saved)
            if not save_products(catalog):
                return      # the reason was shown; the form stays open so it can be tried again
            result["product"] = saved
            close()

        buttons = tk.Frame(dlg, bg=BG)
        buttons.grid(row=7, column=0, columnspan=3, pady=(16, 0))
        styled_button(buttons, "Save", save, GREEN, GREEN_HOVER, width=10, height=2,
                      font=("Arial", 14, "bold")).pack(side="left", padx=6)
        styled_button(buttons, "Search internet", search, BLUE, BLUE_HOVER, width=15, height=2,
                      font=("Arial", 14, "bold")).pack(side="left", padx=6)
        styled_button(buttons, "Cancel", close, KEY, KEY_HOVER, width=10, height=2,
                      font=("Arial", 14, "bold")).pack(side="left", padx=6)

        # A scanner ends with Enter: in the barcode box that starts the search
        barcode_entry.bind("<Return>", lambda e: search() if barcode_var.get().strip() else name_entry.focus_set())
        name_entry.bind("<Return>", lambda e: price_entry.focus_set())
        price_entry.bind("<Return>", lambda e: case_entry.focus_set())
        case_entry.bind("<Return>", lambda e: stock_entry.focus_set())
        stock_entry.bind("<Return>", lambda e: save())
        dlg.bind("<Escape>", lambda e: close())
        dlg.protocol("WM_DELETE_WINDOW", close)

        if not editing and len(barcode_var.get()) >= SCAN_MIN_DIGITS:
            status_var.set(f"Barcode {barcode_var.get()} is not in the products file yet.\nSearching the internet for its name...")
            lookup["queue"] = start_lookup(barcode_var.get())
            lookup["job"] = dlg.after(100, poll)
        elif not editing:
            status_var.set("Scan or type the barcode, then Enter, to find its name.\n"
                           "No barcode? Leave it empty and press Enter.")

        dlg.update_idletasks()
        x = parent.winfo_rootx() + max((parent.winfo_width() - dlg.winfo_reqwidth()) // 2, 0)
        y = parent.winfo_rooty() + max((parent.winfo_height() - dlg.winfo_reqheight()) // 2, 0)
        dlg.geometry(f"+{x}+{y}")
        dlg.wait_visibility()
        dlg.grab_set()
        dlg.focus_force()
        # Barcode known: the cashier's next job is the price. Otherwise the scanner can fill the barcode box.
        (price_entry if barcode_var.get() and not editing else barcode_entry if not editing else name_entry).focus_set()
        parent.wait_window(dlg)
        return result["product"]

    def open_products(self):
        """The Products & Stock window: search, add, edit, receive stock, delete."""
        if self.products_win is not None and self.products_win.winfo_exists():
            self.products_win.lift()
            return
        win = tk.Toplevel(self.root)
        self.products_win = win
        win.title("Products & Stock")
        win.configure(bg=BG)
        win.geometry("1200x620")

        style = ttk.Style(win)
        style.theme_use("clam")         # the default Windows theme ignores colours
        style.configure("Products.Treeview", background=ROW_A, fieldbackground=ROW_A, foreground=TEXT,
                        rowheight=32, font=("Arial", 13), borderwidth=0)
        style.configure("Products.Treeview.Heading", background=KEY, foreground=TEXT,
                        font=("Arial", 12, "bold"), relief="flat")
        style.map("Products.Treeview", background=[("selected", BLUE)], foreground=[("selected", TEXT)])
        style.map("Products.Treeview.Heading", background=[("active", KEY_HOVER)])

        top = tk.Frame(win, bg=BG)
        top.pack(fill="x", padx=14, pady=(14, 6))
        tk.Label(top, text="Search", font=("Arial", 13), bg=BG, fg=TEXT).pack(side="left")
        search_var = tk.StringVar()
        search_entry = tk.Entry(top, textvariable=search_var, font=("Arial", 15), bg=LCD_BG, fg=TEXT,
                                insertbackground=TEXT, relief="flat", highlightthickness=2,
                                highlightbackground=KEY, highlightcolor=GREEN)
        search_entry.pack(side="left", fill="x", expand=True, padx=10, ipady=4)
        count_label = tk.Label(top, text="", font=("Arial", 12), bg=BG, fg=MUTED)
        count_label.pack(side="right")
        tk.Label(win, text="Type a name, or scan a barcode, to find a product. Select it and press Add to Cart to sell it without scanning.", font=("Arial", 11),
                 bg=BG, fg=MUTED).pack(anchor="w", padx=16)

        table = tk.Frame(win, bg=BG)
        table.pack(fill="both", expand=True, padx=14, pady=8)
        scroll = tk.Scrollbar(table, orient="vertical")
        tree = ttk.Treeview(table, columns=("barcode", "name", "price", "stock", "case", "cases"), show="headings",
                            style="Products.Treeview", selectmode="browse", yscrollcommand=scroll.set)
        scroll.config(command=tree.yview)
        for col, text, width, anchor in (("barcode", "Barcode", 160, "w"), ("name", "Name", 380, "w"),
                                         ("price", "Price ($)", 100, "e"), ("stock", "Stock (units)", 120, "e"),
                                         ("case", "Per case (units)", 140, "e"), ("cases", "In cases", 160, "e")):
            tree.heading(col, text=text, anchor=anchor)
            tree.column(col, width=width, anchor=anchor)
        tree.tag_configure("negative", foreground=RED_HOVER)     # sold more than was counted
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)

        def load():
            try:
                return load_products()
            except ProductFileError as e:
                messagebox.showerror("Products file", str(e), parent=win)
                return []

        def refresh(select_id=None):
            catalog = load()
            term = search_var.get().strip().lower()
            digits = normalize_barcode(search_var.get())
            shown = [p for p in catalog if not term or term in p["name"].lower() or (digits and digits in p["barcode"])]
            tree.delete(*tree.get_children())
            for p in sorted(shown, key=lambda p: p["name"].lower()):
                tree.insert("", "end", iid=str(p["id"]),
                            values=(p["barcode"], p["name"], f"${p['price']:.2f}", p["stock"],
                                    p["case_size"] or "", cases_text(p["stock"], p["case_size"])),
                            tags=("negative",) if p["stock"] < 0 else ())
            count_label.config(text=f"{len(shown)} of {len(catalog)} products")
            if select_id is not None and tree.exists(str(select_id)):
                tree.selection_set(str(select_id))
                tree.see(str(select_id))

        def selected():
            sel = tree.selection()
            if not sel:
                messagebox.showinfo("Products", "Click a product in the list first.", parent=win)
                return None
            return next((p for p in load() if str(p["id"]) == sel[0]), None)

        def add():
            saved = self.product_form(win)
            refresh(saved["id"] if saved else None)

        def edit():
            p = selected()
            if p:
                saved = self.product_form(win, product=p)
                refresh(saved["id"] if saved else p["id"])

        def add_stock():
            p = selected()
            if not p:
                return
            case_size = p.get("case_size") or 0
            if case_size <= 0:
                # First time for this product: ask how many fit in a case, and keep the answer
                case_size = ask_quantity(
                    win, "Units in a case", f"How many units of\n{p['name']}\nfit in one case?\n"
                    "(Type 1 if it does not come in cases.)", "units in a case")
                if not case_size:
                    return
                catalog = load()
                for q in catalog:
                    if q["id"] == p["id"]:
                        q["case_size"] = case_size
                if not save_products(catalog):
                    return
                refresh(p["id"])
            now = next((q["stock"] for q in load() if q["id"] == p["id"]), p["stock"])
            cases = ask_quantity(
                win, "Add stock", f"How many CASES of\n{p['name']}\nwere received?\n"
                f"({case_size} units in a case; {now} units in stock now)", "cases", ok_text="Add",
                preview=lambda n, u: f"= {n * case_size} units added:  stock {now} \u2192 {now + n * case_size} units")
            if cases:
                catalog = load()
                for q in catalog:
                    if q["id"] == p["id"]:
                        q["stock"] += cases * case_size
                if save_products(catalog):
                    refresh(p["id"])
                    note_label.config(text=f"Added {cases} case(s) = {cases * case_size} units to {p['name']}.  "
                                           f"Stock: {now + cases * case_size} units")

        def remove_stock():
            """Take destroyed or lost units out of stock, keeping a record of why."""
            p = selected()
            if not p:
                return
            case_size = p.get("case_size") or 0
            stock = p["stock"]
            if stock <= 0:
                messagebox.showinfo("Remove stock", f"{p['name']} has {stock} units in stock: there is nothing to remove.",
                                    parent=win)
                return
            in_cases = cases_text(stock, case_size)
            choices = ["units"] + (["cases"] if case_size > 1 else [])

            def limit(u):
                top = stock if u == "units" else stock // case_size
                return top, (f"Only {stock} units in stock" + (f" ({in_cases})" if in_cases else "") + ".")

            def preview(n, u):
                units = n if u == "units" else n * case_size
                return f"= {units} units destroyed:  stock {stock} \u2192 {stock - units} units"

            answer = ask_quantity(
                win, "Remove stock", f"How much of\n{p['name']}\nwas destroyed or lost?\n"
                f"({stock} units in stock now" + (f", {case_size} units in a case)" if case_size > 1 else ")"),
                "units", limit=limit, choices=choices, reasons=REMOVAL_REASONS, preview=preview, ok_text="Remove")
            if not answer:
                return
            n, unit, reason = answer
            units = n if unit == "units" else n * case_size
            catalog = load()
            target = next((q for q in catalog if q["id"] == p["id"]), None)
            if target is None or units > target["stock"]:
                messagebox.showerror("Remove stock", "The stock changed in the meantime: nothing was removed. "
                                     "Please try again.", parent=win)
                refresh()
                return
            before = target["stock"]
            target["stock"] = before - units
            if not save_products(catalog):
                return
            problem = log_stock_removal(p, units, f"{n} {unit}", reason, before, before - units)
            refresh(p["id"])
            note_label.config(text=f"Removed {units} units ({reason}) from {p['name']}.  Stock: {before - units} units")
            if problem:
                messagebox.showwarning("Removal record", f"The stock was reduced, but the record could not be written "
                                       f"to {STOCK_LOG_FILE}:\n{problem}", parent=win)

        def add_to_cart():
            """Put the selected product in the cart without scanning anything."""
            p = selected()
            if p:
                self.add_scanned_product(p)
                in_cart = sum(l.get("qty", 1) for l in self.products)
                cart_total = sum(l["price"] * l.get("qty", 1) for l in self.products)
                note_label.config(text=f"Added {p['name']}.  Cart: {in_cart} item(s), ${cart_total:.2f}")

        def delete():
            p = selected()
            if p and messagebox.askyesno("Delete product",
                                         f"Delete '{p['name']}' from the products file?\n"
                                         "Past sales are not changed.", parent=win):
                if save_products([q for q in load() if q["id"] != p["id"]]):
                    refresh()

        def on_search_enter(event):
            kids = tree.get_children()
            if len(kids) == 1:
                tree.selection_set(kids[0])
            search_entry.select_range(0, "end")      # ready for the next scan

        note_label = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=GREEN)
        note_label.pack(pady=(0, 4))
        buttons = tk.Frame(win, bg=BG)
        buttons.pack(pady=(0, 14))
        for text, cmd, bg, hover in (("Add to Cart", add_to_cart, AMBER, AMBER_HOVER),
                                     ("Add Product", add, GREEN, GREEN_HOVER), ("Edit", edit, BLUE, BLUE_HOVER),
                                     ("Add Stock", add_stock, TEAL, TEAL_HOVER),
                                     ("Remove Stock", remove_stock, PURPLE, PURPLE_HOVER), ("Delete", delete, RED, RED_HOVER),
                                     ("Close", win.destroy, KEY, KEY_HOVER)):
            styled_button(buttons, text, cmd, bg, hover, width=12, height=2,
                          font=("Arial", 13, "bold")).pack(side="left", padx=5)

        search_var.trace_add("write", lambda *a: refresh())
        search_entry.bind("<Return>", on_search_enter)
        tree.bind("<Double-1>", lambda e: edit() if tree.identify_row(e.y) else None)
        tree.bind("<Return>", lambda e: add_to_cart())
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Destroy>", lambda e: self.entry.focus_force() if e.widget is win else None)
        refresh()
        search_entry.focus_set()

    # --- Financial report ---
    def view_report(self):
        transactions = normalize_transactions(load_transactions())
        if not transactions:
            messagebox.showinfo("No Data", "No transactions recorded yet.")
            return

        total_sales = sum(tx["total_amount"] for tx in transactions)
        win = tk.Toplevel(self.root)
        win.title("Financial Report")
        win.geometry("700x550")
        win.configure(bg=BG)

        # Frame to hold text + scrollbar
        report_frame = tk.Frame(win, bg=BG)
        report_frame.pack(padx=10, pady=10, fill="both", expand=True)

        # Scrollbar
        scrollbar = tk.Scrollbar(report_frame, orient="vertical")

        # Report text box
        text = tk.Text(
            report_frame,
            width=70,
            height=10,      # minimum only; fill/expand stretches it to the window, leaving room for the buttons
            font=("Courier", 11),
            yscrollcommand=scrollbar.set,
            wrap="none",
            bg=LCD_BG, fg=TEXT, relief="flat", highlightthickness=0, padx=10, pady=8
        )

        # Horizontal scrollbar
        h_scrollbar = tk.Scrollbar(report_frame, orient="horizontal", command=text.xview)
        text.config(xscrollcommand=h_scrollbar.set)

        # Configure vertical scrollbar
        scrollbar.config(command=text.yview)

        # Pack widgets
        scrollbar.pack(side="right", fill="y")
        text.pack(side="top", fill="both", expand=True)
        h_scrollbar.pack(side="bottom", fill="x")

        # Mousewheel scrolling (Windows + Linux + Mac)
        def _on_mousewheel(event):
            text.yview_scroll(int(-1 * (event.delta / 120)), "units")
        def _on_mousewheel_linux(event):
            if event.num == 4:
                text.yview_scroll(-1, "units")
            elif event.num == 5:
                text.yview_scroll(1, "units")
        text.bind("<MouseWheel>", _on_mousewheel)
        text.bind("<Button-4>", _on_mousewheel_linux)
        text.bind("<Button-5>", _on_mousewheel_linux)

        # --- Transaction listing ---
        for tx in transactions:
            text.insert(tk.END, transaction_header(tx) + "\n")
            for p in tx["products"]:
                text.insert(tk.END, f"   - {p['name']}: ${p['price']:.2f} x{p['qty']}\n")
            text.insert(tk.END, "\n")

        # --- Overall totals ---
        text.insert(tk.END, "=" * 50 + "\n")
        text.insert(tk.END, f"Total Sales:         ${total_sales:.2f}\n")

        today = datetime.now()
        today_str = today.strftime("%Y-%m-%d")
        daily_total = sum(tx['total_amount'] for tx in transactions if tx['datetime'].startswith(today_str))
        text.insert(tk.END, f"Today's Sales:       ${daily_total:.2f}\n")

        week_start = today - timedelta(days=7)
        week_total = sum(
            tx['total_amount'] for tx in transactions
            if (dt := parse_tx_datetime(tx['datetime'])) and week_start <= dt <= today
        )
        text.insert(tk.END, f"This Week's Sales:   ${week_total:.2f}\n")

        month_total = sum(
            tx['total_amount'] for tx in transactions
            if (dt := parse_tx_datetime(tx['datetime']))
            and dt.month == today.month and dt.year == today.year
        )
        text.insert(tk.END, f"This Month's Sales:  ${month_total:.2f}\n")

        # --- Monthly breakdown ---
        text.insert(tk.END, "\n" + "=" * 50 + "\n")
        text.insert(tk.END, "MONTHLY TOTALS BREAKDOWN\n")
        text.insert(tk.END, "=" * 50 + "\n")

        month_rows, month_undated = sales_by_month(transactions)
        for label, count, amount in month_rows:
            text.insert(tk.END, f"{label:<20} {count:>4} transaction(s)   ${amount:.2f}\n")
        if month_undated:
            text.insert(tk.END, f"{'(no usable date)':<20} {month_undated[0]:>4} transaction(s)   ${month_undated[1]:.2f}\n")

        text.insert(tk.END, "=" * 50 + "\n")

        # --- Weekly breakdown (Monday to Sunday) ---
        text.insert(tk.END, "\n" + "=" * 50 + "\n")
        text.insert(tk.END, "WEEKLY TOTALS (MONDAY TO SUNDAY)\n")
        text.insert(tk.END, "=" * 50 + "\n")
        week_rows, week_undated = sales_by_week(transactions)
        for label, count, amount in week_rows:
            text.insert(tk.END, f"{label}\n{'':<8}{count:>4} transaction(s)   ${amount:.2f}\n")
        if week_undated:
            text.insert(tk.END, f"{'(no usable date)':<20} {week_undated[0]:>4} transaction(s)   ${week_undated[1]:.2f}\n")
        text.insert(tk.END, "=" * 50 + "\n")

        # --- Payment method breakdown: only for older sales that recorded one ---
        if has_recorded_payments(transactions):
            text.insert(tk.END, "\n" + "=" * 50 + "\n")
            text.insert(tk.END, "SALES BY PAYMENT METHOD\n")
            text.insert(tk.END, "=" * 50 + "\n")
            for method, count, amount in payment_summary(transactions):
                text.insert(tk.END, f"{method:<20} {count:>4} transaction(s)   ${amount:.2f}\n")
            text.insert(tk.END, "=" * 50 + "\n")

        text.config(state="disabled")   # make read-only

        # Buttons
        btn_frame = tk.Frame(win, bg=BG)
        btn_frame.pack(pady=8)
        report_btn = dict(font=("Arial", 12, "bold"), width=14, height=2)
        styled_button(btn_frame, "Print Report", lambda: print_report(transactions),
                      TEAL, TEAL_HOVER, **report_btn).grid(row=0, column=0, padx=5)

        def clear_all():
            if messagebox.askyesno("Confirm", "This will delete all transactions permanently. Continue?"):
                text.config(state="normal")
                text.delete("1.0", tk.END)
                text.config(state="disabled")
                if not save_transactions([]):
                    return
                transactions.clear()
                messagebox.showinfo("Cleared", "All transactions cleared and IDs reset.")

        styled_button(btn_frame, "Clear Report", clear_all,
                      RED, RED_HOVER, **report_btn).grid(row=0, column=1, padx=5)
        styled_button(btn_frame, "Confirm", win.destroy,
                      GREEN, GREEN_HOVER, **report_btn).grid(row=0, column=2, padx=5)

    def print_receipt(self, transaction):
        if Win32Raw is None:
            messagebox.showerror("Printer Error",
                                 "python-escpos not installed. Run: pip install python-escpos")
            return

        p = None
        try:
            p = Win32Raw("EPSON PRINTER100")

            p.text("EXAMPLE MART\n")
            p.text("123 Main Street\n")
            p.text("Anytown, NY, 12345\n")
            p.text("(555) 555-0100\n")
            p.text("----------------------\n")      
            p.text("Time of Transaction:\n" + datetime.now().strftime("%m-%d-%Y %H:%M:%S") + "\n\n")

            for item in transaction["products"]:
                p.text(f"{item['qty']} {item['name']}  ${item['price'] * item['qty']:.2f}\n")
                p.text(f"${item['price']:.2f} each\n")

            p.text("----------------------\n")
            p.text(f"TOTAL: ${transaction['total_amount']:.2f}\n\n")
            p.text("All Purchases are final and cannot be subject to returns or refunds\n")
            p.text("Thank you for shopping with us!\n")

            p.cut()
            p.cashdraw(2)

        except Exception as e:
            messagebox.showerror("Printer Error", str(e))
        finally:
            if p is not None:
                try:
                    p.close()
                except Exception:
                    pass

    def print_last_receipt(self):
        if not self.last_transaction:
            messagebox.showinfo("No Transaction", "No transaction to print.")
            return
        self.print_receipt(self.last_transaction)

# ---------- Single instance ----------
# Two copies would fight over COM3 (the pole display) and over the transaction
# file, so only the first one to start is allowed to run. The lock is owned by
# the operating system and vanishes the moment the process dies, even in a
# crash or a power cut, so it can never leave the register locked out.
def acquire_single_instance_lock():
    """Returns a handle that must stay referenced for the life of the program,
    or None if another copy of the POS is already running."""
    if platform.system() == "Windows":
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        handle = kernel32.CreateMutexW(None, False, "Global\\Example_POS_SingleInstance")
        if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
            return None
        return handle or None
    else:
        import fcntl
        import tempfile
        lock_file = open(os.path.join(tempfile.gettempdir(), "example_pos.lock"), "w")
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_file.close()
            return None
        return lock_file


# ---------- Run App ----------
if __name__ == "__main__":
    instance_lock = acquire_single_instance_lock()
    if instance_lock is None:
        # Must happen before POSApp is built: that is what opens COM3.
        warn_root = tk.Tk()
        warn_root.withdraw()
        messagebox.showwarning(
            "Already Running",
            "The POS is already running on this computer.\n\n"
            "Switch to the open window instead of starting a second copy."
        )
        warn_root.destroy()
        raise SystemExit(0)

    root = tk.Tk()
    app = POSApp(root)
    root.state('zoomed')
    root.mainloop()