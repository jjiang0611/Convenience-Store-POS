import tkinter as tk
from tkinter import messagebox as _tk_messagebox, ttk
import collections
import csv
import gc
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
import gc
import platform
import shutil
import logging
import logging.handlers
import sys

try:
    import serial
except ImportError:
    serial = None

try:
    from serial.tools import list_ports
except ImportError:
    list_ports = None

try:
    from escpos.printer import Win32Raw
except ImportError:
    Win32Raw = None

try:
    import winsound             # the key click (Windows)
except ImportError:
    winsound = None

try:
    import win32print           # lists the printers installed in Windows
except ImportError:
    win32print = None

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
HARDWARE_CHECK_MS = 60 * 1000             # how often the register checks its devices (and reconnects them)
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
# ---------- Error log (pos_errors.log) ----------
# What went wrong, and when, written next to the sales file: every error or warning box, every
# device problem the header shows (once per outage, and when it works again), and anything
# that goes wrong unexpectedly (a button that did not finish). The app is a windowed .exe:
# without this file such errors vanish. Hardware Setup > Error log > Open shows it.
ERROR_LOG_FILE = "pos_errors.log"
ERROR_LOG_MAX_BYTES = 1_000_000     # when full it becomes pos_errors.log.1 (and .1 becomes .2)...
ERROR_LOG_KEEP = 2                  # ...so the log never takes more than about 3 MB
log = logging.getLogger("example_pos")
log.addHandler(logging.NullHandler())   # nothing is written until start_error_log() (the app, not the tests)
log.propagate = False
log.setLevel(logging.INFO)
_open_problems = {}                     # device -> what is wrong with it now (written once per outage)


def start_error_log(root=None):
    """The app (not the tests): write the log to ERROR_LOG_FILE, and catch what goes wrong
    unexpectedly in the window (root), in background work and at the top. Writing the log can
    never stop the register: a log that cannot be written (disk full) is skipped."""
    if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in log.handlers):
        handler = logging.handlers.RotatingFileHandler(ERROR_LOG_FILE, maxBytes=ERROR_LOG_MAX_BYTES,
                                                       backupCount=ERROR_LOG_KEEP, encoding="utf-8",
                                                       delay=True)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(handler)
    previous_hook = sys.excepthook

    def stopped(*exc):
        log.critical("The register stopped because of an error", exc_info=exc)
        previous_hook(*exc)
    sys.excepthook = stopped
    previous_thread_hook = threading.excepthook

    def thread_error(args):
        if args.exc_type is not SystemExit:
            name = args.thread.name if args.thread is not None else "?"
            log.error(f"Error in background work ({name})", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        previous_thread_hook(args)
    threading.excepthook = thread_error
    if root is not None:
        previous_report = root.report_callback_exception

        def window_error(*exc):
            log.error("Error in the window (what was pressed did not finish)", exc_info=exc)
            previous_report(*exc)
        root.report_callback_exception = window_error
    log.info(f"Register started (Python {platform.python_version()}, {platform.platform()})")


def log_problem(device, why):
    """A device stopped working: written once, until it works again (log_fixed)."""
    if device in _open_problems:
        return
    _open_problems[device] = why
    log.warning(f"{device}: {why}")


def log_fixed(device, how="working again"):
    """The device works again: written only if its problem was written."""
    if _open_problems.pop(device, None) is not None:
        log.info(f"{device}: {how}")


def error_log_summary():
    """For Hardware Setup: (problems written, the latest one's line) in the current log file."""
    count, latest = 0, None
    try:
        with open(ERROR_LOG_FILE, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split(" ", 3)
                if len(parts) == 4 and parts[2] in ("WARNING", "ERROR", "CRITICAL"):
                    count += 1
                    latest = line.rstrip()
    except OSError:
        pass
    return count, latest


def open_file(path):
    """Open a file in Windows' own program for it (the PDF viewer, Notepad). False if it could not."""
    try:
        if platform.system() == "Windows":
            os.startfile(path)
        elif platform.system() == "Darwin":
            os.system(f"open '{path}'")
        else:
            os.system(f"xdg-open '{path}'")
        return True
    except Exception:
        return False


class _CountedMessagebox:
    """tkinter.messagebox, counting the boxes that are open. On Windows they are Windows' own
    dialogs, with no Tk grab, and the window's timers keep running under them: a barcode from a
    COM-port scanner waits (in its queue) until no box is open."""
    open_boxes = 0

    def __getattr__(self, name):
        value = getattr(_tk_messagebox, name)
        if name.startswith("_") or not callable(value):
            return value

        def ask(*args, **kwargs):
            if name in ("showerror", "showwarning"):    # every error and warning goes in the error log
                title = args[0] if args else kwargs.get("title", "")
                text = args[1] if len(args) > 1 else kwargs.get("message", "")
                (log.error if name == "showerror" else log.warning)(
                    f"Message \"{title}\": " + " / ".join(line for line in str(text).splitlines() if line.strip()))
            _CountedMessagebox.open_boxes += 1
            try:
                return value(*args, **kwargs)
            finally:
                _CountedMessagebox.open_boxes -= 1
        return ask


messagebox = _CountedMessagebox()


def message_box_open():
    return _CountedMessagebox.open_boxes > 0


REMOVAL_REASONS = ("Broken / dropped", "Expired", "Spoiled", "Other")
PRODUCT_FIELDS = ["id", "barcode", "name", "price", "stock", "case_size"]
# A USB scanner "types" a barcode's digits far faster than a person can, then presses Enter.
# Wired scanners send a key every 1-10 ms; wireless (2.4 GHz / Bluetooth) ones every 20-40 ms,
# with an occasional 60-70 ms stall of the radio link. A person needs about 100 ms per key, but
# can tap one key (0-0-0) in 60-80 ms. So a run counts as a scanner after SCAN_TRIGGER_DIGITS
# digits only if every gap was under SCAN_FAST_GAP_S (no person is that fast), or after
# SCAN_MIN_DIGITS digits if most gaps (the median) were under it (a wireless stall).
SCAN_MAX_GAP_S = 0.08      # digits closer together than this belong to one fast run
SCAN_FAST_GAP_S = 0.05     # a scanner's typical gap: faster than any person
SCAN_TRIGGER_DIGITS = 4    # this many very fast digits in a row = a scanner, not a person
# A run that is mostly slower than that is typing, whatever key follows it: a person can roll
# onto Enter as quickly as a scanner sends it, so Enter after slow digits is always Total.
SCAN_MIN_DIGITS = 6        # shortest run accepted as a barcode (EAN-8 has 8, UPC-A 12, EAN-13 13)
SCAN_IDLE_MS = 250         # a scan that sends no Enter is accepted after this much quiet
# A scanner on a COM port (USB serial emulation, or RS-232 through a USB adapter)
SERIAL_SCAN_ENDS = b"\r\n\x03\x04\t"   # CR, LF, ETX, EOT or Tab ends a barcode (and so does a pause, see SerialScanner)
SERIAL_SCAN_START = b"\x02"           # STX: a scanner set up for STX/ETX framing starts each barcode with it
SCANNER_BAUD_TRIES = (9600, 115200, 19200, 38400, 4800, 2400)   # Auto-detect: RS-232 speeds, most common first
SCANNER_RETRY_MS = 2000               # an unplugged serial scanner is looked for again this often
SCANNER_PORT_CHECK_S = 3              # how often a quiet serial scanner's port is checked to still be there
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
PRESSED_BG, PRESSED_FG = "#e5e7eb", "#111827"   # a key lights up like this when it is pressed

# ---------- Key feedback ----------
# The click is switched on and off in Hardware Setup > Key sound (settings "sound": "keys")
KEY_FLASH_MS = 120          # how long a pressed key stays lit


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
class TransactionFileError(Exception):
    """Ftransactions.json exists but cannot be read right now. Callers must NOT carry on
    as if there were no sales, or the next save would overwrite every earlier sale."""


TRANSACTION_FILE_HELP = (
    "Nothing was saved and the file was not changed.\n\n"
    "If another program has the file open, close it and try again. If the file is damaged, "
    "restore it from the latest transactions_backup_YYYY-MM.json in the same folder (sales "
    "made since that backup are only in the damaged file), or move it out of the folder to "
    "start a new one.")


def load_transactions():
    """Read the transaction file. A missing or empty file means "no sales yet". A file
    that exists but cannot be read (damaged, cut off, not a list, locked) raises
    TransactionFileError: it is never treated as empty, so it can never be overwritten.
    Returns a list of dicts so callers never have to re-check the shape."""
    if not os.path.exists(TRANSACTION_FILE):
        return []
    try:
        # utf-8-sig also accepts a file that an editor saved with a byte-order mark
        with open(TRANSACTION_FILE, "r", encoding="utf-8-sig") as f:
            text = f.read()
        if not text.strip():
            return []           # an empty file holds no sales: nothing to protect
        data = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
        raise TransactionFileError(f"{TRANSACTION_FILE} could not be read: {e}")

    if not isinstance(data, list):
        raise TransactionFileError(f"{TRANSACTION_FILE} does not contain a list of sales.")
    return [tx for tx in data if isinstance(tx, dict)]


def save_transactions(transactions):
    """Write the transaction file. Returns True only if the data really landed
    on disk, so callers can avoid clearing a cart that was never saved.
    It is written to a temporary file that replaces the real one only once it is
    complete, so a power cut or crash mid-save leaves the previous file intact."""
    tmp = TRANSACTION_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(transactions, f, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, TRANSACTION_FILE)
        return True
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        messagebox.showerror(
            "Save Failed",
            f"Could not write {TRANSACTION_FILE}:\n{e}\n\n"
            "The last change was NOT saved. Close any program holding the file and try again."
        )
        return False


def show_transaction_file_error(e):
    messagebox.showerror("Sales file cannot be read", f"{e}\n\n{TRANSACTION_FILE_HELP}")


def parse_tx_datetime(value):
    """Parse a stored timestamp, returning None if it is missing or malformed.
    The app always writes "YYYY-MM-DD HH:MM:SS"; that exact shape is read directly,
    which is several times faster than strptime (it matters for reports over many
    thousands of sales). Anything else goes through strptime, exactly as before."""
    if (isinstance(value, str) and len(value) == 19 and value[4] == "-" and value[7] == "-"
            and value[10] == " " and value[13] == ":" and value[16] == ":"):
        digits = value[0:4] + value[5:7] + value[8:10] + value[11:13] + value[14:16] + value[17:19]
        if digits.isascii() and digits.isdigit():
            try:
                return datetime(int(value[0:4]), int(value[5:7]), int(value[8:10]),
                                int(value[11:13]), int(value[14:16]), int(value[17:19]))
            except ValueError:
                pass        # e.g. month 13: let strptime decide, as it always did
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


def _group_sales(transactions, key):
    """Count and add up the sales per key(date), e.g. per month or per week.
    Returns ({key: [count, total]}, [count, total] of sales with no usable date)."""
    groups = {}
    undated = [0, 0.0]
    for tx in transactions:
        dt = parse_tx_datetime(tx["datetime"])
        entry = undated if dt is None else groups.setdefault(key(dt), [0, 0.0])
        entry[0] += 1
        entry[1] += tx["total_amount"]
    return groups, undated


def sales_by_month(transactions):
    """Sales per calendar month, from the first sale to the last, oldest first.
    Months without sales are listed as zero so a gap is visible.
    Returns (rows, undated): rows are (label, count, total); undated is
    (count, total) for sales whose date is missing or damaged, else None."""
    months, undated = _group_sales(transactions, lambda dt: (dt.year, dt.month))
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
    weeks, undated = _group_sales(transactions, lambda dt: dt.date() - timedelta(days=dt.weekday()))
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
        log.warning(f"{len(rows) - len(products)} row(s) of {PRODUCTS_FILE} could not be understood and were skipped")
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
    # Leftover Tk variables (from closed forms) must be freed on this, the window's thread:
    # if the garbage collector ran in the worker thread it would have to wait for the window
    # thread to delete them, and the answer would come late.
    gc.collect()

    def work():
        try:
            name = lookup_barcode_name(barcode)
            results.put(("found", name) if name else ("missing", None))
        except Exception as e:        # whatever goes wrong, the dialog must hear about it
            results.put(("error", str(e) or e.__class__.__name__))

    # Free leftover Tk objects (variables of closed dialogs) here, on the Tk thread: if the
    # garbage collector ran inside the thread instead, they would call Tk from the wrong thread
    gc.collect()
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

    if open_after and not open_file(filename):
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
        log.error("Monthly save failed (it is tried again)", exc_info=True)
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

    # A sales file that cannot be read must not become this month's backup (it is what
    # would be restored from): stop here; the save is reported as failed and retried.
    transactions = load_transactions()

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

# ---------- Hardware settings (pos_settings.json) ----------
# Which customer display, receipt printer, cash drawer and scanner this register has.
# Chosen in Hardware Setup (Auto-detect & Test, or Advanced Setup) and saved next to the
# app. Without the file the defaults are used, and they are exactly how the app worked
# before: CD-7220 display on COM3, printer "EPSON PRINTER100", drawer on pin 2.
SETTINGS_FILE = "pos_settings.json"

DISPLAY_KINDS = {               # what kind of customer display the register has
    "pole": "Pole display on a COM / USB port",
    "screen": "Second screen (a monitor facing the customer)",
    "printer": "Pole display plugged into the receipt printer",
}
DISPLAY_PROTOCOLS = {           # how the two lines are sent; set by switches inside the display
    "plain": "Standard (clear the screen, then two lines)",
    "cd5220": "CD5220 commands",
    "epson": "Epson ESC/POS display commands",
    "aedex": "AEDEX commands",
}
BAUD_RATES = (9600, 19200, 4800, 2400, 38400, 115200)
DISPLAY_WIDTHS = (16, 20)
DISPLAY_TRY_BAUDS = (9600, 19200, 4800, 38400, 2400, 115200)    # the order Auto-detect tries the speeds: most common first
DISPLAY_TRY_ORDER = ("plain", "cd5220", "epson", "aedex")       # ...and the command sets on each port and speed
DISPLAY_TEST_HOLD_MS = 10 * 60 * 1000   # a Hardware Setup test screen stays this long while the person looks at it
PRINTER_MODES = {
    "receipt": "Receipt printer commands (ESC/POS: cuts the paper, can open the cash drawer)",
    "text": "Normal Windows printing (any printer, through its Windows driver)",
}
PAPER_WIDTHS = {80: 42, 58: 32}     # paper width in mm -> characters per line that fit
LINE_LENGTHS = (48, 42, 40, 35, 32, 30, 28, 24, 20, 16)   # common characters per line, widest first
DRAWER_CONNECTIONS = {
    "printer": "Plugged into the receipt printer",
    "serial": "Its own USB or COM port",
}
DRAWER_PINS = (2, 5)
SCANNER_MODES = {
    "keyboard": "Types like a keyboard (USB, most scanners)",
    "serial": "Sends barcodes to a COM port (USB serial / RS-232)",
}

DEFAULT_GREETING = ("Welcome To", "EXAMPLE MART")   # the idle greeting until it is changed
GREETING_MAX_CHARS = max(DISPLAY_WIDTHS)                    # the widest customer display line


def greeting_problem(line, device="customer displays"):
    """Why this text cannot be shown on a customer display (or printed), or None."""
    bad = sorted({c for c in line if not (32 <= ord(c) < 127)})
    if bad:
        return (f"{device} can only show plain letters, numbers and common symbols, not "
                + " ".join(repr(c) for c in bad))
    return None


DEFAULT_STORE_NAME = "EXAMPLE MART"       # the store's name until it is changed
RECEIPT_STORE_NAME = "EXAMPLE MART"      # how the receipt has always spelled that standard name
STORE_NAME_MAX_CHARS = 32                         # fits one line of a 58 mm receipt
RECEIPT_LINE_MAX_CHARS = 120                      # longer lines are broken to the paper's width
# The store's details on the receipt (Hardware Setup > Store & receipt), as they have always been printed.
# An empty line is left off the receipt.
RECEIPT_FIELDS = (("name", "Store name"), ("address1", "Address"), ("address2", "City, state, ZIP"),
                  ("phone", "Phone"), ("footer1", "Bottom line 1"), ("footer2", "Bottom line 2"))
DEFAULT_STORE = {"name": "EXAMPLE MART", "address1": "123 Main Street",
                 "address2": "Anytown, NY, 12345", "phone": "(555) 555-0100",
                 "footer1": "All Purchases are final and cannot be subject to returns or refunds",
                 "footer2": "Thank you for shopping with us!"}


def store_line_problem(key, value):
    """Why this store / receipt line cannot be used, or None (empty is fine, except the name)."""
    value = " ".join(value.split())
    if key == "name" and not value:
        return "Type the store's name."
    longest = STORE_NAME_MAX_CHARS if key == "name" else RECEIPT_LINE_MAX_CHARS
    if len(value) > longest:
        return f"It has {len(value)} characters; at most {longest} fit. Make it shorter."
    return greeting_problem(value, device="Receipt printers")


def receipt_store_name(name):
    """The name at the top of the receipt: unchanged (RECEIPT_STORE_NAME) until the name is changed."""
    return RECEIPT_STORE_NAME if name == DEFAULT_STORE_NAME else name


DEFAULT_SETTINGS = {
    "store": dict(DEFAULT_STORE),
    "display": {"enabled": True, "kind": "pole", "port": "COM3", "baudrate": 9600, "protocol": "plain", "width": 16,
                "screen": 2, "greeting1": DEFAULT_GREETING[0], "greeting2": DEFAULT_GREETING[1]},
    "printer": {"enabled": True, "name": "EPSON PRINTER100", "mode": "receipt", "paper": 80,
                "chars": PAPER_WIDTHS[80]},
    "drawer": {"enabled": True, "connection": "printer", "pin": 2, "port": "", "baudrate": 9600, "code": "7"},
    "scanner": {"mode": "keyboard", "port": "", "baudrate": 9600},
    "sound": {"keys": True},        # a click for every button pressed and key typed
}
_SETTING_CHOICES = {
    ("display", "baudrate"): BAUD_RATES, ("display", "protocol"): tuple(DISPLAY_PROTOCOLS),
    ("display", "width"): DISPLAY_WIDTHS, ("display", "kind"): tuple(DISPLAY_KINDS),
    ("display", "screen"): tuple(range(1, 17)), ("printer", "mode"): tuple(PRINTER_MODES),
    ("printer", "paper"): tuple(PAPER_WIDTHS), ("printer", "chars"): tuple(range(16, 81)),
    ("drawer", "connection"): tuple(DRAWER_CONNECTIONS), ("drawer", "pin"): DRAWER_PINS,
    ("drawer", "baudrate"): BAUD_RATES, ("scanner", "mode"): tuple(SCANNER_MODES),
    ("scanner", "baudrate"): BAUD_RATES,
}


def parse_drawer_code(text):
    """'7' or '27,112,0,25,250' -> bytes to send to a drawer on its own port; None if not valid."""
    try:
        values = [int(part) for part in str(text).replace(" ", "").split(",") if part != ""]
    except ValueError:
        return None
    if not values or any(v < 0 or v > 255 for v in values):
        return None
    return bytes(values)


def default_settings():
    return json.loads(json.dumps(DEFAULT_SETTINGS))     # a fresh copy, safe to change


def normal_port(port):
    """A COM port name as Windows lists it: 'com5' typed by hand becomes 'COM5' (Windows itself
    does not mind the case, but the app compares the name with the ports Windows lists)."""
    port = port.strip()
    if port[:3].lower() == "com" and port[3:].isdigit():
        return "COM" + port[3:]
    return port


def load_settings():
    """The saved hardware settings over the defaults. Returns (settings, problem).
    A missing file gives the defaults with no problem. A file that cannot be read gives
    the defaults and says why (it is not overwritten until settings are saved again).
    A single value that makes no sense falls back to its default."""
    settings = default_settings()
    if not os.path.exists(SETTINGS_FILE):
        return settings, None
    try:
        with open(SETTINGS_FILE, encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("it does not contain settings")
    except (OSError, ValueError) as e:
        return settings, f"{SETTINGS_FILE} could not be read ({e}). The standard hardware settings are used."
    for section, values in settings.items():
        given = data.get(section)
        if not isinstance(given, dict):
            continue
        for key, default in values.items():
            value = given.get(key, default)
            if isinstance(default, bool):
                ok = isinstance(value, bool)
            elif isinstance(default, int):
                ok = isinstance(value, int) and not isinstance(value, bool)
            else:
                ok = isinstance(value, str)
            if ok and (section, key) in _SETTING_CHOICES:
                ok = value in _SETTING_CHOICES[(section, key)]
            if ok and (section, key) == ("drawer", "code"):
                ok = parse_drawer_code(value) is not None
            if ok and section == "display" and key.startswith("greeting"):
                ok = len(value.strip()) <= GREETING_MAX_CHARS and greeting_problem(value) is None
            if ok and section == "store":
                ok = store_line_problem(key, value) is None
            if ok:
                values[key] = value.strip() if isinstance(value, str) else value
                if key == "port":
                    values[key] = normal_port(value)
    return settings, None


def keep_store_text(settings, current):
    """A copy of these hardware settings with the store's details and the idle greeting taken
    from `current`: only their own editors (Store & receipt, Idle greeting) change them, so a
    hardware save, cancel or test never puts back older text."""
    out = json.loads(json.dumps(settings))
    out["store"] = dict(current["store"])
    out["display"]["greeting1"] = current["display"]["greeting1"]
    out["display"]["greeting2"] = current["display"]["greeting2"]
    out["sound"] = dict(current["sound"])       # Hardware Setup > Key sound saves it itself
    return out


def looks_scanned(times):
    """Would the register take these digit key times (time.monotonic()) as a scan? The same rules
    as POSApp.on_digit: the last run of digits (gaps up to SCAN_MAX_GAP_S), and
    SCAN_TRIGGER_DIGITS of them all within SCAN_FAST_GAP_S, or SCAN_MIN_DIGITS of them mostly
    within it."""
    start = 0
    for i in range(1, len(times)):
        if times[i] - times[i - 1] > SCAN_MAX_GAP_S:
            start = i
    run = times[start:]
    gaps = []
    for i in range(1, len(run)):
        gaps.append(run[i] - run[i - 1])
        n, middle = i + 1, sorted(gaps)[len(gaps) // 2]
        if n >= SCAN_TRIGGER_DIGITS and max(gaps) <= SCAN_FAST_GAP_S or n >= SCAN_MIN_DIGITS and middle <= SCAN_FAST_GAP_S:
            return True
    return False


def hardware_problems(s, printer_failed=None):
    """What is wrong with the receipt printer and the cash drawer, as {device: why}. Asks
    Windows only (no Tk): safe in a worker thread."""
    problems = {}
    pr = s["printer"]
    if pr["enabled"]:
        installed = list_printers() if win32print is not None else None
        if installed is not None and pr["name"].strip().lower() not in [n.lower() for n in installed]:
            problems["Receipt printer"] = f"'{pr['name']}' is not installed in Windows"
        else:
            why = printer_problem(installed_printer_name(pr["name"])) if installed is not None else None
            if why:
                problems["Receipt printer"] = why
            elif printer_failed:
                problems["Receipt printer"] = printer_failed
    if s["drawer"]["enabled"]:
        why = drawer_problem(s)
        if why is None and s["drawer"]["connection"] == "serial" and list_ports is not None:
            if not any(same_port(s["drawer"]["port"], p) for p, _ in list_serial_ports()):
                why = f"{s['drawer']['port']} not found"
        if why:
            problems["Cash drawer"] = why
    return problems


def save_settings(settings):
    """Write pos_settings.json safely (temporary file, then replace). Returns None, or why not."""
    tmp = SETTINGS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, SETTINGS_FILE)
        return None
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return str(e)


def describe_display(d, printer_name=""):
    if not d["enabled"]:
        return "None (switched off)"
    if d["kind"] == "screen":
        return f"Second screen: Screen {d['screen']} ({d['width']} characters per line)"
    if d["kind"] == "printer":
        return f"Plugged into the receipt printer {printer_name} ({d['width']} characters, Epson commands)"
    return f"{d['port']}, {d['baudrate']} baud, {DISPLAY_PROTOCOLS[d['protocol']].split(' (')[0]}, {d['width']} characters"


def describe_printer(pr):
    if not pr["enabled"]:
        return "None (switched off)"
    kind = "receipt printer commands" if pr["mode"] == "receipt" else "normal Windows printing"
    return f"{pr['name']} ({kind}, {pr['paper']} mm paper, {pr['chars']} characters per line)"


DRAWER_BY_DRIVER_HELP = ("turn on the cash drawer option in the printer's Windows driver "
                         "(Printing preferences), and the drawer opens with every receipt")


def drawer_by_driver(settings):
    """True if the drawer is plugged into a printer that is printed to through its Windows
    driver: only that driver can open it (if it is set to), the app cannot."""
    dr, pr = settings["drawer"], settings["printer"]
    return dr["connection"] == "printer" and pr["enabled"] and pr["mode"] != "receipt"


def drawer_problem(settings):
    """Why the cash drawer cannot be opened with these settings (None if it can)."""
    dr, pr = settings["drawer"], settings["printer"]
    if dr["connection"] == "serial":
        return None if dr["port"] else "no COM port chosen for the drawer"
    if not pr["enabled"]:
        return "it is plugged into the printer, but no printer is set up"
    if pr["mode"] != "receipt":
        return ("it is plugged into the printer, and the printer uses normal Windows printing, so "
                f"the app cannot open it: {DRAWER_BY_DRIVER_HELP}")
    return None


def describe_drawer(settings):
    dr = settings["drawer"]
    if not dr["enabled"]:
        return "None (switched off)"
    if drawer_by_driver(settings):
        return f"Plugged into the printer, opened by the printer's Windows driver ({DRAWER_BY_DRIVER_HELP})"
    problem = drawer_problem(settings)
    if problem:
        return f"Not available: {problem}"
    if dr["connection"] == "serial":
        return f"Own port {dr['port']}, {dr['baudrate']} baud, open code {dr['code']}"
    return f"Through the receipt printer (pin {dr['pin']})"


def describe_scanner(sc):
    if sc["mode"] == "serial":
        return f"{sc['port'] or '(no port chosen)'}, {sc['baudrate']} baud"
    return "Types like a keyboard"


# ---------- Finding the devices ----------
USB_SERIAL_HINTS = ("usb", "serial", "prolific", "pl2303", "ch340", "ch341", "ftdi", "cp210", "silicon labs")
RECEIPT_PRINTER_HINTS = ("receipt", "tm-", "epson", "star tsp", "tsp1", "tsp6", "bixolon", "srp-", "citizen",
                         "ct-s", "xprinter", "xp-", "rongta", "munbyn", "hprt", "sewoo", "sam4s", "80mm", "58mm",
                         "thermal", "pos-", "pos58", "pos80", "pos printer", " pos")
# Printers that make a file or a fax instead of paper (they open a "Save as" or Fax window)
PAPERLESS_PRINTER_HINTS = ("print to pdf", "pdf", "xps", "onenote", "fax", "send to", "snagit", "document writer")


def is_paperless_printer(name):
    low = name.lower()
    return any(h in low for h in PAPERLESS_PRINTER_HINTS)


def list_serial_ports():
    """[(port, description)] for the COM ports Windows has right now, the likely
    USB-serial adapters (how most displays and serial scanners connect) first."""
    if list_ports is None:
        return []
    try:
        found = list(list_ports.comports())
    except Exception:
        return []

    def likely(p):
        text = f"{p.description or ''} {p.hwid or ''}".lower()
        number = "".join(ch for ch in p.device if ch.isdigit())
        return (0 if any(h in text for h in USB_SERIAL_HINTS) else 1, int(number or 0), p.device)
    return [(p.device, p.description or p.device) for p in sorted(found, key=likely)]


def is_bluetooth_port(description):
    """A COM port of a Bluetooth link ("Standard Serial over Bluetooth link"): opening it makes
    Windows try to reach the paired device, which takes many seconds if it is switched off."""
    return "bluetooth" in (description or "").lower()


def list_printers():
    """Names of the printers installed in Windows: the likely receipt printers first, then
    the Windows default printer, then the rest, and last the ones that only make files
    (PDF, XPS, OneNote, Fax). Empty where printers cannot be listed."""
    if win32print is None:
        return []
    try:
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        names = [entry[2] for entry in win32print.EnumPrinters(flags)]
    except Exception:
        return []
    try:
        default = win32print.GetDefaultPrinter()
    except Exception:
        default = None

    def likely(name):
        low = name.lower()
        if is_paperless_printer(name):
            return (3, low)
        return (0 if any(h in low for h in RECEIPT_PRINTER_HINTS) else 1 if name == default else 2, low)
    return sorted(dict.fromkeys(names), key=likely)


def installed_printer_name(name):
    """The printer's name exactly as Windows spells it (Windows ignores upper/lower case in
    printer names, but receipt-printer commands only find the exact spelling)."""
    name = name.strip()
    for installed in list_printers():
        if installed.lower() == name.lower():
            return installed
    return name


# What Windows reports about a printer (GetPrinter level 2): Status bits and the
# "Use Printer Offline" attribute. A job sent while one of these is set waits in the
# Windows queue and nothing comes out, so the person is told instead.
PRINTER_STATUS_PROBLEMS = (
    (0x00000080, "is offline. Check that it is switched on and its cable is plugged in"),
    (0x00000010, "is out of paper"),
    (0x00000008, "has a paper jam"),
    (0x00400000, "has its cover open"),
    (0x00001000, "is not available"),
    (0x00000001, "is paused in Windows (open Printers & scanners, open its queue and resume it)"),
    (0x00000002, "reports an error. Check the printer"),
)
PRINTER_ATTRIBUTE_WORK_OFFLINE = 0x00000400


def printer_problem(printer_name):
    """Why Windows cannot print on this printer right now, or None (also when it cannot tell)."""
    if win32print is None:
        return None
    try:
        handle = win32print.OpenPrinter(printer_name)
    except Exception as e:
        if getattr(e, "winerror", None) == 1801 or (getattr(e, "args", None) or [None])[0] == 1801:
            return f"{printer_name} is not installed in Windows under this name"
        return None
    try:
        info = win32print.GetPrinter(handle, 2)
    except Exception:
        return None
    finally:
        try:
            win32print.ClosePrinter(handle)
        except Exception:
            pass
    if info.get("Attributes", 0) & PRINTER_ATTRIBUTE_WORK_OFFLINE:
        return f"{printer_name} is set to 'Use Printer Offline' in Windows (open its queue in Printers & scanners and untick it)"
    status = info.get("Status", 0)
    port = str(info.get("pPortName") or "").upper()
    if port.startswith(("IP_", "WSD", "HTTP")) or port.count(".") == 3:
        status &= ~0x00000080   # a network printer can show "Offline" while it prints (SNMP status): let Windows try
    for bit, text in PRINTER_STATUS_PROBLEMS:
        if status & bit:
            return f"{printer_name} {text}"
    return None


def check_printer(printer_name):
    problem = printer_problem(printer_name)
    if problem:
        raise RuntimeError(problem + ".")


# What Windows reports about one print job in a printer's queue (JOB_INFO_1 Status). A receipt
# is watched until it has left the queue, i.e. Windows has sent it to the printer: see
# watch_print_job. Printer Status bits (winspool.h) are named for Hardware Setup > Status.
JOB_STATUS_PAUSED, JOB_STATUS_ERROR, JOB_STATUS_DELETING = 0x1, 0x2, 0x4
JOB_STATUS_PRINTING, JOB_STATUS_OFFLINE, JOB_STATUS_PAPEROUT = 0x10, 0x20, 0x40
JOB_STATUS_PRINTED, JOB_STATUS_DELETED, JOB_STATUS_BLOCKED_DEVQ = 0x80, 0x100, 0x200
JOB_STATUS_USER_INTERVENTION, JOB_STATUS_COMPLETE = 0x400, 0x1000
JOB_STATUS_PROBLEMS = (
    (JOB_STATUS_PAPEROUT, "is out of paper"),
    (JOB_STATUS_OFFLINE, "is offline. Check that it is switched on and its cable is plugged in"),
    (JOB_STATUS_USER_INTERVENTION, "needs attention (paper, its cover or a paper jam)"),
    (JOB_STATUS_BLOCKED_DEVQ, "could not take it (its Windows driver reported a problem)"),
    (JOB_STATUS_ERROR, "reports an error. Check that it is on, has paper and its cover is closed"),
    (JOB_STATUS_PAUSED, "has it paused in its Windows queue"),
)
JOB_STATUS_NAMES = (
    (0x1, "paused"), (0x2, "error"), (0x4, "being deleted"), (0x8, "being handed to Windows"),
    (0x10, "printing"), (0x20, "printer offline"), (0x40, "out of paper"), (0x80, "printed"),
    (0x100, "deleted"), (0x200, "blocked by the driver"), (0x400, "needs attention"), (0x800, "restarting"),
    (0x1000, "complete"), (0x2000, "kept in the queue"),
)
PRINTER_STATUS_NAMES = (
    (0x1, "Paused"), (0x2, "Error"), (0x4, "Deleting a job"), (0x8, "Paper jam"), (0x10, "Out of paper"),
    (0x20, "Waiting for paper to be fed by hand"), (0x40, "Paper problem"), (0x80, "Offline"),
    (0x100, "Sending data"), (0x200, "Busy"), (0x400, "Printing"), (0x800, "Output tray full"),
    (0x1000, "Not available"), (0x2000, "Waiting"), (0x4000, "Processing"), (0x8000, "Starting up"),
    (0x10000, "Warming up"), (0x20000, "Toner or ink low"), (0x40000, "Out of toner or ink"),
    (0x80000, "Page too complex"), (0x100000, "Needs attention"), (0x200000, "Out of memory"),
    (0x400000, "Cover open"), (0x800000, "Status unknown"), (0x1000000, "Power saving"),
)
JOB_CONTROL_DELETE = 5          # SetJob: take the job out of the queue
PRINT_QUEUE_WAIT_S = 15         # a job still in the Windows queue after this long is taken out of it
PRINT_QUEUE_POLL_S = 0.25
RAW_JOB_NAME = "python-escpos"  # the document name of a receipt sent with receipt-printer commands
TEXT_JOB_NAME = "Example POS"        # ... and with normal Windows printing


def _close_printer(handle):
    try:
        win32print.ClosePrinter(handle)
    except Exception:
        pass


def _job_ids(handle, document):
    try:
        jobs = win32print.EnumJobs(handle, 0, 999, 1)
    except Exception:
        return set()
    return {j.get("JobId") for j in jobs if j.get("pDocument") == document}


def queued_jobs(printer_name, document):
    """The ids of this printer's jobs named `document` in its Windows queue now (empty when
    Windows cannot be asked)."""
    if win32print is None:
        return set()
    try:
        handle = win32print.OpenPrinter(printer_name)
    except Exception:
        return set()
    try:
        return _job_ids(handle, document)
    finally:
        _close_printer(handle)


def job_problem(printer_name, status, driver_text=None):
    """Why Windows is holding a job back, from its Status (the printer's own report, if it has
    one, is more exact), or None."""
    for bit, text in JOB_STATUS_PROBLEMS:
        if status & bit:
            why = printer_problem(printer_name) or f"{printer_name} {text}"
            return why + (f" (Windows says: {driver_text})" if driver_text else "")
    return None


def _take_out_of_queue(handle, job_id, reason):
    """The job will not print now: take it out of the queue, so it does not print (and open the
    cash drawer) later, by surprise, once the printer is fixed. Raises with the reason."""
    try:
        win32print.SetJob(handle, job_id, 0, None, getattr(win32print, "JOB_CONTROL_DELETE", JOB_CONTROL_DELETE))
        gone = True
    except Exception:
        gone = False
    raise RuntimeError(reason + (". It was taken out of the Windows queue, so it will not print later." if gone else
                                 ". It is still in the Windows queue and may print later: open the printer's queue "
                                 "in Printers & scanners and cancel it."))


def watch_print_job(printer_name, job_id=None, document=None, known=(), kick_deadline=None, what="receipt"):
    """After a job was handed to Windows: wait (on the printer's lane) until it has left the
    Windows queue, i.e. Windows has sent it to the printer. Raises RuntimeError with the reason
    if Windows reports a problem with it, or it is still waiting after PRINT_QUEUE_WAIT_S, or,
    with a drawer kick in it, after the drawer's deadline while it has not started printing
    (the drawer must not pop open later). The job is then taken out of the queue. job_id: its id,
    if known; else the newest job named `document` that was not in `known` before it was sent.
    Nothing happens if Windows cannot be asked (then it counts as printed, as before)."""
    if win32print is None:
        return
    try:
        handle = win32print.OpenPrinter(printer_name)
    except Exception:
        return
    try:
        if not (isinstance(job_id, int) and job_id > 0):
            new = _job_ids(handle, document) - set(known) if document else set()
            if not new:
                return              # not in the queue: already sent to the printer
            job_id = max(new)
        give_up = time.monotonic() + PRINT_QUEUE_WAIT_S
        last = None
        while True:
            try:
                info = win32print.GetJob(handle, job_id, 1)
            except Exception:
                return              # no longer in the queue: Windows has sent it to the printer
            status = info.get("Status") or 0
            if status & (JOB_STATUS_PRINTED | JOB_STATUS_COMPLETE):
                return
            if status & (JOB_STATUS_DELETING | JOB_STATUS_DELETED):
                raise RuntimeError(f"The {what} was taken out of {printer_name}'s Windows queue before it printed.")
            problem = job_problem(printer_name, status, info.get("pStatus"))
            if problem is not None and problem == last:     # twice in a row: not a passing moment
                _take_out_of_queue(handle, job_id, f"{problem}; the {what} did not print")
            last = problem
            now = time.monotonic()
            if kick_deadline is not None and now > kick_deadline and not status & JOB_STATUS_PRINTING:
                _take_out_of_queue(handle, job_id, f"{printer_name} did not take the {what} within {DRAWER_MAX_WAIT_S} "
                                   "seconds (it was still waiting in the Windows queue), so the cash drawer stays shut. "
                                   "Check that the printer is on, has paper and its cover is closed")
            if now > give_up:
                _take_out_of_queue(handle, job_id, f"{printer_name} has not taken the {what} for {PRINT_QUEUE_WAIT_S} "
                                   "seconds (it was still waiting in the Windows queue). Check that it is on, has paper "
                                   "and its cover is closed")
            time.sleep(PRINT_QUEUE_POLL_S)
    finally:
        _close_printer(handle)


def printer_report(printer_name):
    """Hardware Setup > Status: what Windows knows about this printer and what waits in its
    queue, in plain words (asked on a lane: Windows can be slow to answer)."""
    if win32print is None:
        return "Windows' printer information cannot be read on this computer (pywin32 is not installed)."
    name = installed_printer_name(printer_name)
    try:
        handle = win32print.OpenPrinter(name)
    except Exception as e:
        if getattr(e, "winerror", None) == 1801 or (getattr(e, "args", None) or [None])[0] == 1801:
            return (f"{name} is not installed in Windows under this name.\n\n"
                    f"Printers installed in Windows: {', '.join(list_printers()) or 'none'}")
        return f"Windows could not open {name}: {e}"
    try:
        info = win32print.GetPrinter(handle, 2)
        try:
            jobs = list(win32print.EnumJobs(handle, 0, 999, 1))
        except Exception:
            jobs = None
    except Exception as e:
        return f"Windows could not tell anything about {name}: {e}"
    finally:
        _close_printer(handle)
    status = info.get("Status") or 0
    driver = str(info.get("pDriverName") or "")
    said = [text for bit, text in PRINTER_STATUS_NAMES if status & bit]
    lines = [f"Printer: {name}", f"Driver: {driver or 'unknown'}", f"Port: {info.get('pPortName') or 'unknown'}",
             "What Windows says about it: " + (", ".join(said) if said else "Ready (no problem reported)"),
             "'Use Printer Offline': " + ("ON (nothing prints until it is turned off)"
                                          if (info.get("Attributes") or 0) & PRINTER_ATTRIBUTE_WORK_OFFLINE else "off")]
    if jobs is None:
        lines.append("Its Windows queue could not be read.")
    elif not jobs:
        lines.append("Waiting in its Windows queue: nothing")
    else:
        lines.append(f"Waiting in its Windows queue: {len(jobs)}")
        for j in jobs[:10]:
            st = [text for bit, text in JOB_STATUS_NAMES if (j.get("Status") or 0) & bit]
            doc = j.get("pDocument") or "(no name)"
            if doc in (RAW_JOB_NAME, TEXT_JOB_NAME):
                doc = "From this register (a receipt or test slip)"
            lines.append(f"  - {doc}: " + (", ".join(st) if st else "waiting")
                         + (f" (Windows says: {j['pStatus']})" if j.get("pStatus") else ""))
        if len(jobs) > 10:
            lines.append(f"  ... and {len(jobs) - 10} more")
    lines.append("")
    problem = printer_problem(name)
    if problem:
        lines.append(f"Receipts cannot print now: {problem}.")
    elif jobs:
        lines.append("Something is waiting in the queue although Windows reports no problem: the printer is "
                     "probably not taking it (switched off, no paper, cover open, cable). Fix the printer, or "
                     "cancel what is waiting in Printers & scanners.")
    else:
        lines.append("Windows sees no problem. If the paper is out or the cover is open and this still says "
                     "Ready, the printer's driver does not tell Windows about it: the register then finds out "
                     f"when a receipt stays in the queue for {PRINT_QUEUE_WAIT_S} seconds, and says so.")
    if "generic" in driver.lower() or "text only" in driver.lower():
        lines.append("This is Windows' generic driver: it does not report paper or cover problems. The printer "
                     "maker's own driver usually does.")
    return "\n".join(lines)


# ---------- Printing ----------
def receipt_chunks(transaction, store=None):
    """The receipt, piece by piece, exactly as it has always been printed, with the store's
    details from Hardware Setup > Store & receipt (an empty line is left off)."""
    store = {**DEFAULT_STORE, **(store or {})}
    top = [receipt_store_name(store["name"]), store["address1"], store["address2"], store["phone"]]
    chunks = [line + "\n" for line in top if line]
    chunks += ["----------------------\n",
               "Time of Transaction:\n" + datetime.now().strftime("%m-%d-%Y %H:%M:%S") + "\n\n"]
    for item in transaction["products"]:
        chunks.append(f"{item['qty']} {item['name']}  ${item['price'] * item['qty']:.2f}\n")
        chunks.append(f"${item['price']:.2f} each\n")
    chunks += ["----------------------\n", f"TOTAL: ${transaction['total_amount']:.2f}\n\n"]
    chunks += [store[k] + "\n" for k in ("footer1", "footer2") if store[k]]
    return chunks


def fit_to_width(chunks, width):
    """The same receipt, with every line that is wider than the paper broken at spaces
    (a word longer than the line is cut). Lines that fit are not changed."""
    out = []
    for chunk in chunks:
        lines = chunk.split("\n")
        fitted = []
        for line in lines:
            while len(line) > width:
                cut = line.rfind(" ", 0, width + 1)
                if cut <= 0:
                    cut = width
                fitted.append(line[:cut].rstrip())
                line = line[cut:].lstrip()
            fitted.append(line)
        out.append("\n".join(fitted))
    return out


def print_raw_receipt(printer_name, chunks, drawer_pin=None, drawer_deadline=None, what="receipt"):
    """Receipt-printer commands (ESC/POS): the cash drawer, the text and a paper cut. The drawer
    is kicked first, so it opens while the receipt prints; it is left shut if Windows answered
    only after drawer_deadline (time.monotonic()). Then waits until the job has left the
    Windows queue (watch_print_job). Returns True if the drawer was kicked, False if it was too
    late, None without a drawer."""
    if Win32Raw is None:
        raise RuntimeError("python-escpos not installed. Run: pip install python-escpos")
    printer_name = installed_printer_name(printer_name)
    check_printer(printer_name)
    p = None
    kicked = None
    job_id = None
    try:
        p = Win32Raw(printer_name)
        if drawer_pin:
            p.open()                # OpenPrinter and StartDoc first: the deadline is checked after them
            kicked = drawer_deadline is None or time.monotonic() <= drawer_deadline
            if kicked:
                p.cashdraw(drawer_pin)
        for chunk in chunks:
            p.text(chunk)
        p.cut()
        job_id = getattr(p, "current_job", None)     # StartDocPrinter's job id (python-escpos 3)
    finally:
        if p is not None:
            try:
                p.close()
            except Exception:
                pass
    # Handed to Windows: it counts as printed once Windows has sent it to the printer
    watch_print_job(printer_name, job_id, kick_deadline=drawer_deadline if kicked else None, what=what)
    return kicked


def print_text_lines(printer_name, lines, output_file=None, chars=None, what="receipt"):
    """Normal Windows printing of plain text lines, for a printer that does not understand
    receipt-printer commands (an office printer, or a receipt printer through its Windows
    driver). Windows does not wrap text: whatever is wider than the paper is cut off. So the
    text is made small enough that `chars` characters (and every line) fit across the paper,
    never bigger than 10 points. No paper cut or cash drawer from the app (the driver may cut)."""
    import win32con
    import win32ui
    check_printer(printer_name)
    known = set() if output_file else queued_jobs(printer_name, TEXT_JOB_NAME)  # to find ours afterwards
    columns = max([chars or 0] + [len(line) for line in lines] + [1])
    dc = win32ui.CreateDC()
    started = False
    try:
        dc.CreatePrinterDC(printer_name)
        if output_file:
            dc.StartDoc(TEXT_JOB_NAME, output_file)
        else:
            dc.StartDoc(TEXT_JOB_NAME)
        started = True
        dpi = dc.GetDeviceCaps(win32con.LOGPIXELSY)
        page_width = dc.GetDeviceCaps(win32con.HORZRES)
        # a quarter of an inch on office paper; on a receipt only a sliver (its driver keeps its own margins)
        left = min(dc.GetDeviceCaps(win32con.LOGPIXELSX) // 4, page_width // 40)
        room = max(page_width - 2 * left, 1)
        smallest = max(dpi * 7 // 72, 8)                    # never smaller than 7-point lines

        def make_font(h):
            f = win32ui.CreateFont({"name": "Courier New", "height": h, "weight": 400})
            dc.SelectObject(f)
            return f
        height = max(dpi * 10 // 72, 10)                    # 10-point lines, or smaller to fit
        font = make_font(height)
        while height > smallest:
            needed = dc.GetTextExtent("0" * columns)[0]
            if needed <= room:
                break
            height = max(smallest, min(height - 1, height * room // max(needed, 1)))
            font = make_font(height)
        step = height * 5 // 4
        bottom = dc.GetDeviceCaps(win32con.VERTRES) - height * 2
        dc.StartPage()
        dc.SelectObject(font)
        y = height
        for line in lines:
            if y + step > bottom:
                dc.EndPage()
                dc.StartPage()
                dc.SelectObject(font)
                y = height
            dc.TextOut(left, y, line)
            y += step
        dc.EndPage()
        dc.EndDoc()
        started = False
    finally:
        if started:
            try:
                dc.AbortDoc()
            except Exception:
                pass
        try:
            dc.DeleteDC()
        except Exception:       # e.g. no printer DC was created: keep the real error
            pass
    if not output_file:         # win32ui's StartDoc gives no job id: ours is the new job of that name
        watch_print_job(printer_name, document=TEXT_JOB_NAME, known=known, what=what)


def open_serial_drawer(port, baudrate, code, deadline=None):
    """A cash drawer on its own USB/COM port: send its open code (not after deadline)."""
    if serial is None:
        raise RuntimeError("pyserial not installed. Run: pip install pyserial")
    data = parse_drawer_code(code)
    if data is None:
        raise ValueError(f"the open code '{code}' is not valid (numbers 0-255, separated by commas)")
    try:
        ser = serial.Serial(port, baudrate=baudrate, timeout=1, write_timeout=DRAWER_WRITE_TIMEOUT_S)
    except Exception as e:
        raise RuntimeError(f"{port} could not be opened ({e}). Check that the drawer's USB cable is "
                           "plugged in and that no other program is using the port.") from e
    try:
        check_deadline(deadline, "the cash drawer")
        ser.write(data)
        ser.flush()
    finally:
        ser.close()


def open_drawer(settings, deadline=None):
    """Open the cash drawer the way the settings say. Raises with the reason if it cannot
    (LaneTooLate if Windows answered only after deadline: then it stays shut)."""
    dr, pr = settings["drawer"], settings["printer"]
    problem = drawer_problem(settings)
    if problem:
        raise RuntimeError(f"The cash drawer cannot be opened: {problem}.")
    if dr["connection"] == "serial":
        open_serial_drawer(dr["port"], dr["baudrate"], dr["code"], deadline)
    else:
        open_cash_drawer(pr["name"], dr["pin"], deadline)


def same_port(a, b):
    return bool(a) and bool(b) and str(a).strip().upper() == str(b).strip().upper()


def free_port_for_drawer(app, port, then):
    """Before a drawer is tried on its own port: if the register's customer display or COM-port
    scanner is still holding that port (from the settings in use until now), let go of it, then
    call then() (once a port still being opened for the display is closed again, on its lane).
    Saving or cancelling the setup puts the display and the scanner back as the settings say."""
    display_had_it = (app.display.ser is not None or app.display.connecting) and same_port(app.display.port, port)
    if display_had_it:
        app.display.configure(enabled=False)
    if app.serial_scanner is not None and same_port(app.serial_scanner.port, port):
        app.serial_scanner.stop()
        app.serial_scanner = None
    sc = app.settings["scanner"]
    if sc["mode"] == "serial" and same_port(sc["port"], port):
        app.pause_serial_scanner()      # also stops it trying to reopen that port every few seconds
    if display_had_it:
        app.display.lane.run(lambda: None, done=lambda result, error: then())   # after its jobs
    else:
        then()


def open_cash_drawer(printer_name, pin, deadline=None):
    if Win32Raw is None:
        raise RuntimeError("python-escpos not installed. Run: pip install python-escpos")
    printer_name = installed_printer_name(printer_name)
    # not while the printer is offline / out of paper: the kick would wait in the Windows
    # queue and open the drawer later, when nobody expects it
    check_printer(printer_name)
    p = Win32Raw(printer_name)
    try:
        p.open()                    # OpenPrinter and StartDoc: Windows may take its time here too
        check_deadline(deadline, "the cash drawer")     # too late now: the job ends empty
        p.cashdraw(pin)
    finally:
        try:
            p.close()
        except Exception:
            pass


def printer_test_lines(printer_name, mode, chars):
    ruler = ("1234567890" * 8)[:chars]
    return ["Example POS - printer test", f"Printer: {printer_name}",
            f"Mode: {'receipt printer commands' if mode == 'receipt' else 'normal Windows printing'}",
            datetime.now().strftime("%m-%d-%Y %H:%M:%S"), "",
            f"The next line has {chars} characters;", "it should fit on ONE line:", ruler, "",
            "If you can read this,", "the printer works."]


def print_test_slip(printer_name, mode, chars=42):
    # long lines (a long printer name) are broken like a receipt; the ruler is exactly `chars` long
    lines = "\n".join(fit_to_width(printer_test_lines(printer_name, mode, chars), chars)).split("\n")
    if mode == "text":
        print_text_lines(printer_name, lines, chars=chars, what="test slip")
    else:
        print_raw_receipt(printer_name, [line + "\n" for line in lines], what="test slip")


# ---------- A scanner on a COM port ----------
def serial_port_exists(port):
    """True or False: does Windows list this COM port right now? None if it cannot tell."""
    if list_ports is None:
        return None
    try:
        return any(same_port(p.device, port) for p in list_ports.comports())
    except Exception:
        return None


class SerialScanner:
    """A barcode scanner that sends its barcodes over a COM port instead of typing them.
    A background thread reads the port; barcodes are collected in a queue that the
    register reads from the window's own thread.

    Scanners end a barcode differently (CR, CR LF, LF, Tab, STX ... ETX, or nothing but a
    pause), and the port may hand over one barcode in pieces or two at once: all of that is
    read. Data that is not text (an RS-232 scanner at another speed sends garbage) is counted
    in `noise` and never taken for a barcode. If the port fails or disappears (unplugged),
    the thread stops (`running` becomes False) and `error` says why."""

    def __init__(self, port, baudrate=9600):
        self.port, self.baudrate = port, baudrate
        self.codes = queue.Queue()
        self.error = None
        self.noise = 0              # pieces of unreadable data received (wrong speed?)
        self.ser = None
        self._stop = threading.Event()
        self._thread = None
        self._ends_seen = False     # this scanner ends its barcodes with a character, not a pause
        self._listed = False        # Windows listed the port when it was opened
        self.opened = threading.Event()     # the try to open the port is over (see begin)

    def begin(self):
        """Open the port and listen, both in a worker thread: opening a port can take Windows
        many seconds (a Bluetooth serial port whose scanner is switched off), and the register
        must not wait. `opened` is set once the try is over: then `ser` is None if it failed."""
        self.opened = threading.Event()
        gc.collect()        # see start_lookup: free leftover Tk variables on the window's thread first
        self._thread = threading.Thread(target=self._open_and_read, daemon=True)
        self._thread.start()

    def start(self, timeout=5.0):
        """Open the port and start listening, waiting for the port. Returns True if it is open."""
        self.begin()
        self.opened.wait(timeout)
        return self.ser is not None

    def _open_and_read(self):
        try:
            if serial is None:
                raise RuntimeError("pyserial not installed. Run: pip install pyserial")
            ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=0.2)
        except Exception as e:
            self.error = str(e) or e.__class__.__name__
            self.opened.set()
            return
        if self._stop.is_set():         # stopped while Windows was opening it
            try:
                ser.close()
            except Exception:
                pass
            self.opened.set()
            return
        self._listed = serial_port_exists(self.port) is True
        self.ser = ser
        self.opened.set()
        try:
            self._read()
        finally:
            if self._stop.is_set():     # stop() may have run before self.ser was set: close it here
                try:
                    ser.close()
                except Exception:
                    pass

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def _read(self):
        buffer = b""
        last_data = last_check = time.monotonic()
        while not self._stop.is_set():
            try:
                chunk = self.ser.read(1)        # waits up to the timeout for data, then takes what is there
                if chunk and self.ser.in_waiting:
                    chunk += self.ser.read(self.ser.in_waiting)
            except Exception as e:
                if not self._stop.is_set():
                    self.error = str(e) or e.__class__.__name__
                return
            now = time.monotonic()
            if not chunk:
                if buffer and not self._ends_seen:
                    self._take(buffer)          # a scanner that sends no end character: the pause ends it
                    buffer = b""
                elif buffer and now - last_data > 1:
                    buffer = b""                # half a barcode that never ended: drop it
                if self._listed and now - last_check >= SCANNER_PORT_CHECK_S:
                    last_check = now            # some adapters just go quiet when unplugged
                    if serial_port_exists(self.port) is False and not self._stop.is_set():
                        self.error = f"{self.port} is no longer there (unplugged?)"
                        return
                continue
            buffer += chunk
            last_data = now
            while True:
                cut = next((i for i, b in enumerate(buffer) if b in SERIAL_SCAN_ENDS), -1)
                if cut < 0:
                    break
                self._ends_seen = True
                self._take(buffer[:cut])
                buffer = buffer[cut + 1:]
            if len(buffer) > 256:               # endless data with no end: not a scanner talking
                self.noise += 1
                buffer = b""

    def _take(self, raw):
        """One barcode as it came from the port (without its end character)."""
        raw = raw.split(SERIAL_SCAN_START)[-1]          # STX framing: the barcode starts after it
        if not raw.strip():
            return
        if any(b < 0x20 or b > 0x7E for b in raw):
            self.noise += 1                             # not text: garbage, never a barcode
            return
        code = normalize_barcode(raw.decode("ascii"))
        if code:
            self.codes.put(code)

    def stop(self):
        self._stop.set()
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None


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


# ---------- Other kinds of customer display ----------
def enum_screens():
    """[(x, y, width, height, primary)] of every screen Windows has (EnumDisplayMonitors),
    or None where that cannot be asked (not Windows, or it failed)."""
    if platform.system() != "Windows":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        user32 = ctypes.windll.user32
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
        found = []

        def one(monitor, dc, rect, data):
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                r = info.rcMonitor
                found.append((r.left, r.top, r.right - r.left, r.bottom - r.top, bool(info.dwFlags & 1)))
            return 1
        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)(one)
        if not user32.EnumDisplayMonitors(None, None, callback, 0):
            return None
        return found or None
    except Exception:
        return None


def list_screens(root):
    """The screens, numbered from 1 in this order: the main screen first, then left to right.
    Where Windows cannot be asked, the one screen Tk knows."""
    screens = enum_screens()
    if not screens:
        screens = [(0, 0, root.winfo_screenwidth(), root.winfo_screenheight(), True)]
    return sorted(screens, key=lambda s: (not s[4], s[0], s[1]))


def describe_screen(number, s):
    return f"Screen {number}: {s[2]} x {s[3]} at {s[0]:+d}{s[1]:+d}"


def register_screen(root, screens):
    """The number of the screen the register window is on (the main screen if it is not shown yet)."""
    try:
        if root.winfo_viewable() and root.winfo_width() > 1:
            cx, cy = root.winfo_rootx() + root.winfo_width() // 2, root.winfo_rooty() + root.winfo_height() // 2
            for i, (x, y, w, h, _) in enumerate(screens, 1):
                if x <= cx < x + w and y <= cy < y + h:
                    return i
    except tk.TclError:
        pass
    return 1


def send_raw_to_printer(printer_name, data, title="Example POS display"):
    """One raw job (bytes the printer receives as they are) through the printer's Windows queue."""
    if win32print is None:
        raise RuntimeError("printing through Windows is not available (pywin32 not installed)")
    handle = win32print.OpenPrinter(printer_name)
    try:
        win32print.StartDocPrinter(handle, 1, (title, None, "RAW"))
        try:
            win32print.StartPagePrinter(handle)
            win32print.WritePrinter(handle, data)
            win32print.EndPagePrinter(handle)
        finally:
            win32print.EndDocPrinter(handle)
    finally:
        win32print.ClosePrinter(handle)


DISPLAY_VIA_PRINTER_ON = b"\x1b=\x02"    # ESC = 2: what follows goes to the display plugged into the printer
DISPLAY_VIA_PRINTER_OFF = b"\x1b=\x01"   # ESC = 1: back to the printer (receipts print normally)


# ---------- Device lanes: Windows and the devices are asked in the background ----------
LANE_POLL_MS = 20           # how often the window collects the answers of the lanes
LANE_STUCK_S = 10           # a job still running after this long: "Waiting for Windows" is shown
DRAWER_MAX_WAIT_S = 15      # a cash drawer that could not be opened within this time is left shut
DRAWER_WRITE_TIMEOUT_S = 2  # a drawer port that takes longer than this to take its open code is stalled


class LaneTooLate(Exception):
    """A job that waited longer than its max_age before it could start (it was not run)."""


def click_sound_file():
    """A short click (30 ms, 2 kHz, fading out), written once as a .wav in the temp folder."""
    global _CLICK_FILE
    if _CLICK_FILE is None:
        import math, struct, tempfile, wave
        path = os.path.join(tempfile.gettempdir(), "example_pos_click.wav")
        rate, n = 44100, 1323
        frames = b"".join(struct.pack("<h", int(9000 * math.exp(-i / 220) * math.sin(2 * math.pi * 2000 * i / rate)))
                          for i in range(n))
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(frames)
        _CLICK_FILE = path
    return _CLICK_FILE


_CLICK_FILE = None


def play_click():
    """On its own lane (see PressFeedback). Windows plays it in the background (SND_ASYNC), and a
    new click cuts off the one before, so fast typing never queues clicks up."""
    if winsound is None:
        return
    winsound.PlaySound(click_sound_file(), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


class PressFeedback:
    """So the person knows a press was taken: every button, choice and tick box on the screen
    clicks when touched, and a key lights up for a moment (also the matching on-screen key when
    a key is typed on the keyboard or keypad). The sound is played on its own lane: a sound card
    or Bluetooth speaker that hangs cannot freeze the register."""

    def __init__(self):
        self.lane = None
        self.sound_on = True        # Hardware Setup > Key sound
        self.lit = {}               # button -> (its colours before, the job that puts them back)

    def attach(self, root):
        """Once the window exists: the sound lane, and a click for every button of every kind."""
        if self.lane is not None:
            self.lane.close()
        self.lane = DeviceLane(root, "key sound")
        for kind in ("Button", "Radiobutton", "Checkbutton", "TCombobox"):
            root.bind_class(kind, "<ButtonPress-1>", self.touched, add="+")

    def close(self):
        if self.lane is not None:
            self.lane.close()
            self.lane = None

    def touched(self, event):
        widget = event.widget
        try:
            if str(widget.cget("state")) == "disabled":
                return
        except (tk.TclError, AttributeError):
            pass
        if isinstance(widget, tk.Button):
            self.flash(widget)
        self.click()

    def press(self, button=None):
        """A key typed on the keyboard or keypad: the click, and its key on the screen lights up."""
        if button is not None:
            self.flash(button)
        self.click()

    def click(self):
        if self.sound_on and self.lane is not None:
            self.lane.run(play_click, replace="click", max_age=0.3)

    def flash(self, button):
        names = ("bg", "fg", "activebackground", "activeforeground")
        try:
            if button in self.lit:          # pressed again while lit: keep its real colours
                before, job = self.lit.pop(button)
                button.after_cancel(job)
            else:
                before = {k: button.cget(k) for k in names}
            button.config(bg=PRESSED_BG, fg=PRESSED_FG, activebackground=PRESSED_BG, activeforeground=PRESSED_FG)
            self.lit[button] = (before, button.after(KEY_FLASH_MS, lambda: self.unflash(button)))
        except tk.TclError:
            self.lit.pop(button, None)      # the button is gone (its window closed)

    def unflash(self, button):
        before, _job = self.lit.pop(button, (None, None))
        if before:
            try:
                button.config(**before)
            except tk.TclError:
                pass


FEEDBACK = PressFeedback()


def check_deadline(deadline, what="it"):
    """Raise LaneTooLate once time.monotonic() is past deadline (None: no deadline)."""
    if deadline is not None and time.monotonic() > deadline:
        raise LaneTooLate(f"{what} waited more than {DRAWER_MAX_WAIT_S} seconds for Windows")


class DeviceLane:
    """One device's background worker. A call that can make Windows wait (a shared printer
    whose computer is off, a Bluetooth port whose device is off, a stalled USB adapter) runs
    here, never on the window's thread, so the register keeps answering keys and scans.

    Jobs run one at a time, in the order given, so one device's jobs never overtake each other
    (a receipt, then the drawer kick). Every device has its own lane: a device that hangs only
    holds up its own jobs. The answer comes back on the window's thread:
    done(result, error), error being the exception the job raised (None if it worked).

    replace=key: a job with this key that is still waiting is dropped for the new one (a
    display screen: only the newest matters). max_age=seconds: a job that could not start
    within this time is not run (done gets LaneTooLate): a cash drawer must not pop open a
    minute after the sale. The job function must not touch Tk."""

    def __init__(self, root, name):
        self.root, self.name = root, name
        self.jobs = collections.deque()     # (fn, args, done, key, deadline)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.answers = queue.Queue()        # (done, result, error) for the window's thread
        self.started_at = None              # time.monotonic() when the running job started
        self.thread = None
        self.closed = False
        self.poll_job = None

    def run(self, fn, *args, done=None, replace=None, max_age=None):
        """Queue fn(*args) on this lane (window's thread only)."""
        if self.closed:
            return
        deadline = time.monotonic() + max_age if max_age is not None else None
        with self.lock:
            if replace is not None and self.jobs:       # one pass: keep the others, tell the replaced
                kept = collections.deque()
                for job in self.jobs:
                    if job[3] != replace:
                        kept.append(job)
                    elif job[2] is not None:
                        self.answers.put((job[2], None, LaneTooLate("replaced by a newer one")))
                self.jobs = kept
            self.jobs.append((fn, args, done, replace, deadline))
        if self.thread is None or not self.thread.is_alive():
            gc.collect()        # leftover Tk objects are freed here, on the window's thread, not in the lane
            self.thread = threading.Thread(target=self._work, name=f"lane-{self.name}", daemon=True)
            self.thread.start()
        self.wake.set()
        self._poll_soon()

    def _work(self):
        while not self.closed:
            self.wake.wait()
            self.wake.clear()
            while not self.closed:
                with self.lock:
                    if not self.jobs:
                        break
                    self.started_at = time.monotonic()     # before the job leaves the queue: see busy()
                    fn, args, done, _key, deadline = self.jobs.popleft()
                try:
                    if deadline is not None and time.monotonic() > deadline:
                        raise LaneTooLate("it could not start in time")
                    result, error = fn(*args), None
                except Exception as e:
                    result, error = None, e
                if done is not None:
                    self.answers.put((done, result, error))     # before "not running": see _poll
                # Let go of the job here: its last reference must be dropped on the window's thread
                # (a closure may hold a window's Tk variables, which must not be freed on this one)
                del fn, args, done, result, error
                with self.lock:
                    self.started_at = None

    def _poll_soon(self):
        if self.poll_job is None:
            try:
                self.poll_job = self.root.after(LANE_POLL_MS, self._poll)
            except (tk.TclError, RuntimeError):
                self.poll_job = None

    def _poll(self):
        """The window's thread: hand the answers to their callbacks."""
        self.poll_job = None
        while True:
            try:
                done, result, error = self.answers.get_nowait()
            except queue.Empty:
                break
            try:
                done(result, error)
            except Exception as e:      # one callback going wrong must not stop the others
                print(f"{self.name}: answer could not be used: {e}")
                log.error(f"{self.name}: answer could not be used", exc_info=True)
        if not self.idle():
            self._poll_soon()

    def busy(self):
        """Jobs waiting or running (answers not yet handed back do not count). Reading the two
        fields needs no lock: each read is atomic, and the worker clears started_at only after
        it has put the answer (see _work), so a job is never missed between the two reads."""
        return bool(self.jobs) or self.started_at is not None

    def idle(self):
        return self.answers.empty() and not self.busy()

    def stuck_for(self):
        """How long the running job has been running (0 if none)."""
        started = self.started_at
        return 0.0 if started is None else time.monotonic() - started

    def waiting(self):
        return len(self.jobs)

    def wait_idle(self, timeout=10.0):
        """Run the window until this lane has nothing left (tests, closing). True if it got there."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.idle():
                return True
            try:
                self.root.update()
            except tk.TclError:
                return False
            time.sleep(0.005)
        return self.idle()

    def settle(self, timeout):
        """The window's thread: wait for the jobs, handing over their answers (which may queue
        more), without running the window. True if the lane got idle in time."""
        end = time.monotonic() + timeout
        while True:
            self.drain(max(0.0, end - time.monotonic()))
            self._poll()
            if self.idle() or time.monotonic() >= end:
                return self.idle()

    def drain(self, timeout):
        """Wait (without running the window: it may be gone) until the jobs are done. True if they were."""
        end = time.monotonic() + timeout
        while self.busy() and time.monotonic() < end:
            time.sleep(0.01)
        return not self.busy()

    def close(self):
        self.closed = True
        self.wake.set()


DISPLAY_CLOSE_WAIT_S = 2    # closing the app waits this long for the display's last clear
DISPLAY_WRITE_TIMEOUT_S = 2  # a pole display port that takes longer to take bytes is stalled


PRINTER_READY_S = 10      # a display behind the printer asks Windows if the printer is ready at most this often


PRINTER_DISPLAY_QUEUE_MAX = 4096     # bytes of display screens waiting for the printer; beyond it only the newest


class PrinterDisplayLink:
    """An Epson-type pole display (DM-D) plugged into the receipt printer's display socket.
    Each screen is one raw job through the printer queue: ESC = 2, the display commands, ESC = 1.
    The jobs are sent by a worker thread: Windows can take seconds to accept a print job (a
    printer that is busy or shared), and the register must not wait for the customer display.
    A job that fails is reported by the next write, which drops the display like an unplugged one."""

    def __init__(self, printer_name):
        if win32print is None:
            raise RuntimeError("printing through Windows is not available (pywin32 not installed)")
        if not printer_name:
            raise RuntimeError("no receipt printer is set up")
        win32print.ClosePrinter(win32print.OpenPrinter(printer_name))     # is it installed?
        problem = printer_problem(printer_name)
        if problem:
            raise RuntimeError(f"the receipt printer it is plugged into cannot be used: {problem}")
        self.printer_name = printer_name
        self.ready_at = None    # when the worker last found the printer ready (asked at most every PRINTER_READY_S)
        self.error = None                   # why the last job failed (the next write raises it)
        self.pending = b""                  # screens not sent yet
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.sent = threading.Event()
        self.sent.set()
        self.closed = False
        self.thread = None

    def write(self, data):
        if self.error:
            raise OSError(self.error)
        with self.lock:
            if len(self.pending) + len(data) > PRINTER_DISPLAY_QUEUE_MAX:
                self.pending = b""      # the printer is far behind: only the newest screen matters
            self.pending += data
            self.sent.clear()
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        self.wake.set()

    def _run(self):
        """The worker: no Tk calls here."""
        while not self.closed:
            self.wake.wait()
            self.wake.clear()
            while not self.closed:
                with self.lock:
                    data, self.pending = self.pending, b""
                    if not data:
                        self.sent.set()
                        break
                try:
                    # while the printer is not ready a job would only wait in the Windows queue (and
                    # receipts behind it): the display counts as not connected until it is ready again
                    now = time.monotonic()
                    if self.ready_at is None or now - self.ready_at > PRINTER_READY_S:
                        problem = printer_problem(self.printer_name)
                        if problem:
                            raise OSError(f"the receipt printer it is plugged into cannot be used: {problem}")
                        self.ready_at = now
                    send_raw_to_printer(self.printer_name, DISPLAY_VIA_PRINTER_ON + data + DISPLAY_VIA_PRINTER_OFF)
                except Exception as e:
                    self.error = str(e) or e.__class__.__name__
                    with self.lock:
                        self.pending = b""
                    self.sent.set()
                    return
        self.sent.set()

    def wait_sent(self, timeout=5.0):
        """Wait until every screen written so far has been sent (or failed). True if it has."""
        return self.sent.wait(timeout)

    def flush(self):
        self.wait_sent(2.0)     # closing the app: let the last screen (blank) reach the display

    def close(self):
        self.closed = True
        self.wake.set()


class CustomerScreen:
    """A second monitor facing the customer: a borderless window filling that screen, with
    the display's two lines in large letters (black when the display is switched off)."""

    def __init__(self, root, area, width):
        x, y, w, h = area
        try:
            before = root.focus_get()       # where the cashier's keys (and a keyboard scanner) go
        except (KeyError, tk.TclError):
            before = None
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)            # no title bar or borders
        self.win.configure(bg="black")
        try:
            self.win.configure(cursor="none")      # no mouse pointer in front of the customer
        except tk.TclError:
            pass
        # "+-1280": x = -1280 (a screen left of the main one); "-1280" would mean 1280 from the right
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self.area = (x, y, w, h)
        self.placed = False         # True once the window is seen on its screen
        self.moved = False          # True once Windows moved it off that screen (the screen went away)
        self.win.bind("<Configure>", self._on_configure)
        size = max(12, int(min(w * 0.9 / (width * 0.62), h * 0.8 / 2.6)))   # pixels: 2 lines of `width` letters fit
        box = tk.Frame(self.win, bg="black")
        box.place(relx=0.5, rely=0.5, anchor="center")
        self.labels = [tk.Label(box, text="", font=("Courier New", -size, "bold"), bg="black", fg=LCD_FG)
                       for _ in range(2)]
        for label in self.labels:
            label.pack()
        self.win.deiconify()
        try:
            self.win.attributes("-topmost", True)
        except tk.TclError:
            pass
        if before is None:
            before = root           # at start-up nothing has the keyboard yet: the register gets it
        if before is not None:
            # Windows makes a newly shown window the active one: give the keyboard back
            def give_back():
                try:
                    if before.winfo_exists():
                        before.focus_force()
                except tk.TclError:
                    pass
            give_back()
            self.win.after(100, give_back)

    def _on_configure(self, event):
        """Unplugging the customer's monitor makes Windows move this window onto a screen that is
        still there, usually the register's: it is hidden at once (it has no title bar and no
        pointer, the cashier could not move it away) and the display counts as unplugged."""
        if event.widget is not self.win or self.moved:
            return
        x, y, w, h = self.area
        try:
            cx = self.win.winfo_rootx() + self.win.winfo_width() // 2
            cy = self.win.winfo_rooty() + self.win.winfo_height() // 2
        except tk.TclError:
            return
        inside = x <= cx < x + w and y <= cy < y + h
        if inside:
            self.placed = True
        elif self.placed:
            self.moved = True
            try:
                self.win.withdraw()
            except tk.TclError:
                pass

    def show(self, line1, line2):
        if self.moved:
            raise RuntimeError("the customer screen was disconnected")
        for label, text in zip(self.labels, (line1, line2)):
            label.config(text=text)

    def lines(self):
        return [label.cget("text") for label in self.labels]

    def write(self, data):
        pass        # nothing is sent as bytes to a screen

    def flush(self):
        pass

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass


# ---------- CD-7220 Display ----------
class CD7220Display:
    """The customer display. Named after the CD-7220 pole display this app was written for,
    but it drives any kind (Hardware Setup): a 2-line pole display on a COM/USB port (any
    port, speed, command set and line width), a second screen facing the customer, or an
    Epson-type pole display plugged into the receipt printer."""

    def __init__(self, root, port="COM3", baudrate=9600, protocol="plain", width=16, enabled=True,
                 kind="pole", screen=2, printer=""):
        self.root = root
        self.protocol, self.width, self.enabled = protocol, width, enabled
        self.kind, self.screen, self.printer = kind, screen, printer
        self.idle_job = None
        self.welcome_job = None     # the queued "Welcome" screen, tracked so it can be cancelled too
        self.off_job = None         # timer that blanks the display after a long period of no use
        self.wake_job = None        # timer that brings it back when the off window ends
        self.last_activity = datetime.now()
        self.is_off = False
        self.keep_screen = lambda: False    # the register sets this: True while the cart has items
        self.greeting = DEFAULT_GREETING    # the idle greeting (Hardware Setup > Idle greeting)
        self.last_screen = None             # (style, line1, line2) of the last item/total shown
        self.port, self.baudrate = port, baudrate
        self.last_error = None              # why the display could not be opened, if it could not
        # Hardware Setup tries settings that may be wrong. A try at the wrong speed reaches the
        # display as random bytes, which can leave it half-way through a command or in another
        # mode. While trying (probing), and once more afterwards, the display is reset on opening.
        self.probing = False
        self.unsettled = False
        # Everything sent to a pole display, and opening its port (or the printer it is plugged
        # into), happens on its lane: a port that does not answer cannot freeze the register.
        self.lane = DeviceLane(root, "customer display")
        self.generation = 0         # changes with every (re)connect: a slower, older answer is dropped
        self.connecting = False     # a connection is being opened on the lane
        self.on_state = lambda: None    # the register sets this: the display was found or lost

        self.ser = None             # the connection: a serial port, a printer link or a screen window
        # Blank the display even if the program ends without a normal close
        # (an unhandled error, for instance). Does nothing if already shut down.
        atexit.register(self.shutdown)
        # Show the greeting right away instead of leaving the freshly cleared screen
        # blank for the whole idle delay (IDLE_START_MS) after the app opens
        self.reconnect(startup=True)

    def screen_gone(self):
        """A customer screen whose monitor was unplugged (its window was moved off it, or Windows
        no longer lists that screen): stop using it, like an unplugged display. True if so."""
        if self.kind != "screen" or self.ser is None:
            return False
        gone = getattr(self.ser, "moved", False)
        if not gone:
            try:
                gone = self.screen > len(list_screens(self.root))
            except Exception:
                gone = False
        if gone:
            self.last_error = f"screen {self.screen} is not connected"
            self.cancel_idle()
            self._drop()
        return gone

    def _proto(self):
        """The command set in use: a display behind the printer always takes Epson commands."""
        return "epson" if self.kind == "printer" else self.protocol

    def where(self):
        """Where the display is, for messages: COM3 / Screen 2 / the printer's name."""
        if self.kind == "screen":
            return f"Screen {self.screen}"
        if self.kind == "printer":
            return f"the receipt printer {self.printer}" if self.printer else "the receipt printer"
        return self.port

    def _connect(self):
        if self.kind == "screen":
            screens = list_screens(self.root)
            if not 1 <= self.screen <= len(screens):
                raise RuntimeError(f"there is no screen {self.screen} (this computer has {len(screens)})")
            if self.screen == register_screen(self.root, screens):
                raise RuntimeError(f"screen {self.screen} is the one the register is on; the customer "
                                   "screen would cover it. Choose another screen")
            x, y, w, h, _ = screens[self.screen - 1]
            return CustomerScreen(self.root, (x, y, w, h), self.width)
        if self.kind == "printer":
            return PrinterDisplayLink(self.printer)
        if serial is None:
            raise RuntimeError("pyserial not installed. Run: pip install pyserial")
        return serial.Serial(self.port, baudrate=self.baudrate, timeout=1, write_timeout=DISPLAY_WRITE_TIMEOUT_S)

    def _first_parts(self):
        """What a newly opened display is sent first: after tries at other settings, CR ends any
        unfinished command (ESC Q A..., US $.., !#1...) and ESC @ puts the display back to how it
        starts (AEDEX has no ESC @); then ESC @ (a known state) where the command set has it, and
        a clear screen. One piece for a display behind the printer (one print job)."""
        parts = []
        if self.unsettled and self.kind == "pole":
            parts.append(b"\r\r\r" + (b"" if self.protocol == "aedex" else b"\x1b@"))
        parts += ([b"\x1b@"] if self._proto() in ("epson", "cd5220") else []) + self._clear_parts()
        return [b"".join(parts)] if self.kind == "printer" else parts

    def _open_port(self, link=None, sent=False):
        """Open the connection (or use `link`, already open) and clear the screen. Returns True
        if the display is there. sent: `link` was already sent _first_parts (on the lane)."""
        if not self.enabled:
            self.last_error = "it is switched off in Hardware Setup"
            self.ser = None
            return False
        try:
            self.ser = link if link is not None else self._connect()
            self.last_error = None
            if sent:
                if self.unsettled and self.kind == "pole":
                    self.unsettled = self.probing
                self._log_fixed()
                return True
            if self.unsettled and self.kind == "pole":
                # After tries at other settings: CR ends any unfinished command (ESC Q A..., US $..,
                # !#1...), ESC @ puts the display back to how it starts (AEDEX has no ESC @)
                if self._write(b"\r\r\r" + (b"" if self.protocol == "aedex" else b"\x1b@")):
                    self.unsettled = self.probing
            reset = [b"\x1b@"] if self._proto() in ("epson", "cd5220") else []   # ESC @: a known state
            self._send(reset + self._clear_parts(), key=None)       # never replaced by a later screen
            if self.ser is None:
                raise RuntimeError(self.last_error or "the display stopped answering")
        except Exception as e:
            print(f"Could not open display: {e}")
            self.last_error = str(e) or e.__class__.__name__
            self._drop()
            self._log_problem(f"could not be opened on {self.where()}: {self.last_error}")
        if self.ser is not None:
            self._log_fixed()
        return self.ser is not None

    def _log_fixed(self):
        if not self.probing:
            log_fixed("Customer display", f"connected on {self.where()}")

    def _log_problem(self, why):
        """In the error log, unless Hardware Setup is trying settings (failures are expected then)."""
        if not self.probing:
            log_problem("Customer display", why)

    def _drop(self):
        old, self.ser = self.ser, None
        if old is not None:
            try:
                old.close()
            except Exception:
                pass

    def configure(self, port=None, baudrate=None, protocol=None, width=None, enabled=None,
                  kind=None, screen=None, printer=None, probe=False):
        """Use other display settings (Hardware Setup) and reconnect. Returns True if it answered.
        probe=True: these settings are only being tried (they may be wrong)."""
        self.probing = probe
        if probe:
            self.unsettled = True
        for name, value in (("port", port), ("baudrate", baudrate), ("protocol", protocol), ("width", width),
                            ("enabled", enabled), ("kind", kind), ("screen", screen), ("printer", printer)):
            if value is not None:
                setattr(self, name, value)
        return self.restart()

    def restart(self, link=None, sent=False):
        """The Restart Display button: let go of the port, open it again and redraw the
        screen. Fixes a display that was unplugged and plugged back in, was switched on
        after the app started, or shows garbage. Returns True if the display answered.
        link: a connection already opened (in a worker thread) to use instead of opening one."""
        self.generation += 1        # a connection still being opened on the lane is not used
        self.connecting = False
        self.cancel_idle()
        self.cancel_off()
        old, self.ser = self.ser, None
        if old is not None:
            try:
                old.close()
            except Exception:
                pass        # it may already be gone: that is why we are restarting
        if not self._open_port(link, sent):
            self.is_off = False
            return False
        self.reset_off_timer()      # a restart is use: the display stays on
        self.restore_screen()       # the item of a sale in progress, or the greeting
        return self.ser is not None

    def configure_async(self, done=None, probe=False, **values):
        """configure(), with the port opened on the display's lane: done(ok) on the window's thread."""
        self.probing = probe
        if probe:
            self.unsettled = True
        for name, value in values.items():
            if value is not None:
                setattr(self, name, value)
        self.reconnect(done=done)

    def reconnect(self, done=None, startup=False, released=None):
        """Restart in the background: the port (or the printer the display is plugged into) is
        opened on the display's lane, so one that does not answer cannot freeze the register.
        done(ok) is called on the window's thread. A customer screen is a window: it is opened
        here at once. startup: the first connection (the greeting comes after STARTUP_GREETING_MS)."""
        if released is None:
            released = lambda: None

        def finish(ok):
            if startup and ok:
                self.reset_idle_timer(hold_ms=STARTUP_GREETING_MS)
            self.on_state()
            if done is not None:
                done(ok)
        if not self.enabled or self.kind == "screen":
            ok = self._open_port() if startup else self.restart()
            released()
            finish(ok)
            return
        self.cancel_idle()
        self.cancel_off()
        old, self.ser = self.ser, None
        self.generation += 1
        generation, self.connecting = self.generation, True

        def let_go():
            try:
                old.close()
            except Exception:
                pass        # it may already be gone: that is why we are reconnecting
        if isinstance(old, CustomerScreen):
            let_go()                    # a window: closed here, on the window's thread
            released()
        elif old is not None:
            self.lane.run(let_go, done=lambda result, error: released())   # after its last writes
        else:
            released()

        def connect():
            link = self._connect()
            if generation != self.generation:      # other settings since: let go of the port at once
                try:
                    link.close()
                except Exception:
                    pass
                return None
            try:
                for part in first_parts:            # a display that does not take them is not found
                    link.write(part)
            except Exception:
                try:
                    link.close()
                except Exception:
                    pass
                raise
            return link

        def answer(link, error):
            if generation != self.generation:       # settings changed meanwhile: not this one
                if link is not None:
                    self.lane.run(link.close)
                return
            self.connecting = False
            if error is not None:
                print(f"Could not open display: {error}")
                self.last_error = str(error) or error.__class__.__name__
                self._log_problem(f"could not be opened on {self.where()}: {self.last_error}")
                self.is_off = False
                finish(False)
            elif startup:
                finish(self._open_port(link, sent=True))
            else:
                finish(self.restart(link=link, sent=True))
        first_parts = self._first_parts()
        self.lane.run(connect, done=answer)

    # ---------- Core Display ----------
    def _write(self, payload):
        """Send bytes to the pole display (on its lane). False if it is not connected."""
        return self._send([payload], key=None)

    def _send(self, parts, key="screen"):
        """Send these pieces on the display's lane: one by one to a pole display on a port (as
        always), as a single job through the printer (one job per screen, not one per line).
        A screen still waiting is replaced by a newer one (key): if the port is slow, only the
        newest screen is worth showing. False if the display is not connected."""
        ser = self.ser
        if not ser:
            return False
        if self.kind == "printer" and parts:
            parts = [b"".join(parts)]

        def send():
            for part in parts:
                ser.write(part)
        self.lane.run(send, replace=key, done=lambda result, error: self._sent(ser, error))
        return True

    def _sent(self, ser, error):
        """The window's thread: the lane's answer to a write. If the device has gone away
        mid-shift (cable knocked out, USB adapter reset), drop it and carry on -- a missing
        customer display must never be able to stop a sale."""
        if error is None or isinstance(error, LaneTooLate) or self.ser is not ser:
            return
        print(f"Pole display disconnected, disabling it: {error}")
        self.last_error = str(error) or error.__class__.__name__
        self._log_problem(f"stopped answering on {self.where()}: {self.last_error}")
        self.ser = None
        self.lane.run(ser.close)
        self.cancel_idle()
        self.on_state()

    def _clear_parts(self):
        if self._proto() == "aedex":            # AEDEX has no clear-screen byte: write blank lines
            return [b"!#1" + b" " * self.width + b"\r", b"!#2" + b" " * self.width + b"\r"]
        return [b"\x0C"]

    def clear(self):
        if self.kind == "screen":
            self._screen(lambda: self.ser.show("", ""))
        else:
            self._send(self._clear_parts())

    def _screen(self, action):
        """Change the customer screen window; if it was closed, stop using it (like an unplugged display)."""
        if not self.ser:
            return False
        try:
            action()
            return True
        except Exception as e:
            print(f"Customer screen gone, disabling it: {e}")
            self.last_error = str(e) or e.__class__.__name__
            self._log_problem(f"the customer screen closed: {self.last_error}")
            self._drop()                # closes its window
            self.cancel_idle()
            return False

    def _show_lines(self, line1, line2):
        """Clear the screen and show two lines, in the display's own command set."""
        if self.kind == "screen":
            self._screen(lambda: self.ser.show(line1, line2))
            return
        top = line1.encode("ascii", errors="replace")
        bottom = line2.encode("ascii", errors="replace")
        proto = self._proto()
        parts = [] if proto == "aedex" else self._clear_parts()     # AEDEX lines are written in full
        if proto == "cd5220":                   # ESC Q A / ESC Q B: upper / lower line, ended by CR
            parts += [b"\x1bQA" + top + b"\r", b"\x1bQB" + bottom + b"\r"]
        elif proto == "epson":                  # US $ column row: put the cursor, then the text
            parts += [b"\x1f$\x01\x01" + top, b"\x1f$\x01\x02" + bottom]
        elif proto == "aedex":                  # !#1 / !#2: upper / lower line, ended by CR
            parts += [b"!#1" + top + b"\r", b"!#2" + bottom + b"\r"]
        else:                                   # standard: each line followed by CR LF
            parts += [top + b"\r\n", bottom + b"\r\n"]
        self._send(parts)

    def show_text(self, line1="", line2="", hold_ms=None):
        # Remembered even while the display is unplugged, so Restart Display can show it
        self.last_screen = ("left", line1, line2)
        if not self.ser:
            return

        self.cancel_idle()
        self._show_lines(line1.ljust(self.width)[:self.width], line2.ljust(self.width)[:self.width])

        if self.ser:            # still alive after those writes
            self.reset_idle_timer(hold_ms)

    def center_text(self, line1="", line2="", reset_idle=True, hold_ms=None):
        if reset_idle:
            self.last_screen = ("center", line1, line2)    # the idle loop itself is not remembered
        if not self.ser:
            return

        if reset_idle:
            self.cancel_idle()

        self._show_lines(line1.center(self.width)[:self.width], line2.center(self.width)[:self.width])

        if reset_idle and self.ser:
            self.reset_idle_timer(hold_ms)

    def show_test(self, line1, line2, centered=True):
        """A Hardware Setup test screen. It is held while the person looks at it (the date/time
        loop does not paint over it), and it is not remembered as the register's screen: after
        the hold, or a restart, the item of a sale in progress or the greeting comes back."""
        if not self.ser:
            return False
        self.cancel_idle()
        fit = (lambda s: s.center(self.width)) if centered else (lambda s: s.ljust(self.width))
        self._show_lines(fit(line1)[:self.width], fit(line2)[:self.width])
        if self.ser:
            self.idle_job = self.root.after(DISPLAY_TEST_HOLD_MS, self.restore_screen)
        return self.ser is not None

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

    def _cancel_jobs(self, *attrs):
        """Cancel the timers stored in these attributes (and forget them)."""
        for attr in attrs:
            job = getattr(self, attr)
            if job:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass        # window already gone
                setattr(self, attr, None)

    def cancel_idle(self):
        # Cancel BOTH scheduled jobs. The Welcome screen is queued a few seconds
        # after the date/time screen; if it were left alive it would still fire after a
        # TOTAL (or item) had been shown and paint over it.
        self._cancel_jobs("idle_job", "welcome_job")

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
        self.center_text(self.greeting[0], self.greeting[1], reset_idle=False)

    def greeting_changed(self, greeting):
        """A new idle greeting was saved: use it, and show it at once if nothing else needs the
        screen (no items in the cart)."""
        self.greeting = tuple(greeting)
        if self.keep_screen() or self.is_off or not self.ser:
            return
        self.cancel_idle()
        self.show_welcome()
        if self.ser:
            self.idle_job = self.root.after(IDLE_SCREEN_MS, self.start_idle)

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
        self._cancel_jobs("off_job", "wake_job")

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
        ser, self.ser = self.ser, None
        self.generation += 1

        if isinstance(ser, CustomerScreen):
            ser.close()             # a window: closed here, on the window's thread
            self.is_off = True
            return

        def close():
            try:
                ser.flush()         # make sure the clear actually leaves before the port closes
            except Exception:
                pass
            ser.close()
        self.lane.run(close)
        self.lane.drain(DISPLAY_CLOSE_WAIT_S)       # a stalled port does not keep the app open
        self.is_off = True

# ---------- Pop-up windows ----------
def show_modal(dlg, parent):
    """Centre a pop-up over its parent window, then make it modal (it takes all clicks
    and keys until it is closed)."""
    dlg.update_idletasks()
    x = parent.winfo_rootx() + max((parent.winfo_width() - dlg.winfo_reqwidth()) // 2, 0)
    y = parent.winfo_rooty() + max((parent.winfo_height() - dlg.winfo_reqheight()) // 2, 0)
    dlg.geometry(f"+{x}+{y}")
    dlg.wait_visibility()
    dlg.grab_set()
    dlg.focus_force()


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

    show_modal(dlg, parent)
    entry.focus_set()
    parent.wait_window(dlg)
    gc.collect()        # free the form's Tk variables here, on the window's thread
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
        self.scan_max_gap = 0.0    # the longest gap between digits of this run, in seconds
        self.scan_gaps = []        # every gap between digits of this run, in seconds
        self.scan_job = None
        self.products_win = None   # the Products window, while it is open

        # Initialize display
        # The register's hardware, as chosen in Hardware Setup (pos_settings.json)
        self.settings, self.settings_problem = load_settings()
        d = self.settings["display"]
        self.display = CD7220Display(self.root, port=d["port"], baudrate=d["baudrate"],
                                     protocol=d["protocol"], width=d["width"], enabled=d["enabled"],
                                     kind=d["kind"], screen=d["screen"], printer=self.settings["printer"]["name"])
        self.serial_scanner = None
        self.scanner_retry_job = None   # looking again for a serial scanner that is not plugged in
        self.display.keep_screen = lambda: bool(self.products)      # items in the cart stay on the display
        self.display.greeting = (d["greeting1"], d["greeting2"])
        self.root.configure(bg=BG)
        # Configure grid to shift layout to the right in full screen
        self.root.columnconfigure(0, weight=1)  # Empty column on the left takes extra space
        self.root.columnconfigure(1, weight=0)
        self.root.columnconfigure(2, weight=0)
        self.root.rowconfigure(2, weight=1)     # content row grows, so the cart always fits the screen

        # --- Header: store name + live clock ---
        header = tk.Frame(root, bg=PANEL)
        header.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.store_label = tk.Label(header, bg=PANEL, fg=TEXT)
        self.store_label.pack(side="left", padx=20, pady=10)
        self.show_store_name(self.settings["store"]["name"])
        # Which devices are not working right now (empty when all is well). Sales go on regardless;
        # clicking it opens Hardware Setup.
        self.hardware_label = tk.Label(header, text="", font=("Arial", 10, "bold"), bg=PANEL, fg=RED_HOVER,
                                       cursor="hand2", justify="left", wraplength=330)
        self.hardware_label.pack(side="left", padx=(0, 10))
        self.hardware_label.bind("<Button-1>", lambda e: self.open_hardware_setup())
        self.hardware_problems = {}
        self.hardware_found = {}        # the last answer from Windows (without a failed receipt)
        self.hardware_probe = None     # the worker thread of the check that is running, if any
        self.printer_failed = None      # why the last receipt did not print (cleared when one prints)
        # The receipt printer and a drawer on its own port each have a lane: printing never
        # freezes the register. Total waits for the last receipt (see receipt_allows_total).
        self.printer_lane = DeviceLane(root, "receipt printer")
        self.drawer_lane = DeviceLane(root, "cash drawer")
        self.ports_lane = DeviceLane(root, "device lists")     # Windows' lists of printers and COM ports
        self.receipt_job = None         # the receipt printing, or the one that did not print
        self.receipt_tick = None        # the timer that refreshes "Printing receipt..."
        self.receipt_note = ""          # e.g. the drawer was left shut because Windows was slow
        self.receipt_label = tk.Label(header, text="", font=("Arial", 10, "bold"), bg=PANEL, fg=MUTED,
                                      justify="left", wraplength=260)
        self.receipt_label.pack(side="left", padx=(0, 10))
        self.clock_label = tk.Label(header, font=("Arial", 16), bg=PANEL, fg=MUTED)
        self.clock_label.pack(side="right", padx=20)
        # Small status line for the automatic monthly save (never a pop-up while the register is in use)
        self.monthly_label = tk.Label(header, font=("Arial", 11), bg=PANEL, fg=MUTED)
        self.monthly_label.pack(side="right", padx=10)
        # A serial scanner that is unplugged is reported here (no pop-up in the middle of a sale)
        self.scanner_label = tk.Label(header, font=("Arial", 11, "bold"), bg=PANEL, fg=RED_HOVER, cursor="hand2")
        self.scanner_label.pack(side="right", padx=10)
        self.scanner_label.bind("<Button-1>", lambda e: self.open_hardware_setup())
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
        # (on_digit tells a person typing from a barcode scanner typing). keyed(): the click, and
        # the matching key on the screen lights up
        FEEDBACK.attach(root)
        FEEDBACK.sound_on = self.settings["sound"]["keys"]
        self.key_buttons = {}           # the on-screen key that lights up for a typed key
        self.key_feedback_time = 0.0
        keyed = self.keyed
        for d in "0123456789":
            self.entry.bind(d, lambda e, t=d: keyed(t, self.on_digit, t))
            self.entry.bind(f"<KP_{d}>", lambda e, t=d: keyed(t, self.on_digit, t))
        self.entry.bind("<KeyPress-period>", lambda e: keyed(".", self.button_press, "."))
        self.entry.bind("<KP_Decimal>", lambda e: keyed(".", self.button_press, "."))
        self.entry.bind("<BackSpace>", lambda e: keyed(None, self.backspace))

        self.entry.bind("<KeyPress-plus>", lambda e: keyed("+", self.add_product))
        self.entry.bind("<KP_Add>", lambda e: keyed("+", self.add_product))
        self.entry.bind("<KeyPress-equal>", lambda e: keyed("Print", self.print_last_receipt))
        self.entry.bind("<Escape>", lambda _: keyed("C", self.clear_input))
        self.entry.bind("<KP_Enter>", lambda e: keyed("Total", self.on_enter))
        self.entry.bind("<Return>", lambda e: keyed("Total", self.on_enter))
        self.entry.bind("<Tab>", lambda e: self.on_tab())      # scanners set to end with Tab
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
            key = styled_button(left_frame, text, lambda t=text: self.button_press(t), bg, hover,
                                width=8, height=3, font=("Arial", 18, "bold"))
            key.grid(row=r, column=c, padx=3, pady=3)
            self.key_buttons[text] = key

        # Action buttons frame (right side of number pad) - built once, not per key
        action_frame = tk.Frame(left_frame, bg=BG)
        action_frame.grid(row=1, column=3, rowspan=4, padx=10)

        action_font = ("Arial", 14, "bold")
        self.key_buttons["+"] = styled_button(action_frame, "+", self.add_product, BLUE, BLUE_HOVER,
                                              width=6, height=2, font=("Arial", 20, "bold"))
        self.key_buttons["+"].pack(pady=3, fill="x")
        self.key_buttons["Total"] = styled_button(action_frame, "Total", self.finish_sale, GREEN, GREEN_HOVER,
                                                  width=8, height=3, font=action_font)
        self.key_buttons["Total"].pack(pady=3)
        # Total is the main button, so it is the tallest; the rest are 2 lines high so that six
        # buttons are no taller than the keypad
        styled_button(action_frame, "View\nReport", self.view_report, PURPLE, PURPLE_HOVER,
                      width=8, height=2, font=action_font).pack(pady=3)
        self.key_buttons["Print"] = styled_button(action_frame, "Print\nReceipt", self.print_last_receipt, TEAL,
                                                  TEAL_HOVER, width=8, height=2, font=action_font)
        self.key_buttons["Print"].pack(pady=3)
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
        # After Total: the sale's total stays up here (to give change) with a line that it was
        # saved and what the customer display shows, until the next item is rung up
        self.sale_note = tk.Label(right_frame, text="", font=("Arial", 12), bg=PANEL, fg=MUTED,
                                  wraplength=440, justify="center")
        self.sale_note.pack(side="bottom", pady=(0, 8))
        self.total_label = tk.Label(right_frame, text="Total: $0.00", font=("Arial", 26, "bold"),
                                    bg=PANEL, fg=GREEN)
        self.total_label.pack(side="bottom", pady=(10, 2))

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
        self.hardware_button = styled_button(
            restart_box, "Hardware Setup", self.open_hardware_setup, KEY, KEY_HOVER,
            width=15, height=2, font=("Arial", 12, "bold"))
        self.hardware_button.pack(side="left", padx=(8, 0))
        self.display_status = tk.Label(restart_box, text="", font=("Arial", 11), bg=BG, fg=MUTED,
                                       justify="left", wraplength=560)
        self.display_status.pack(side="left", padx=(10, 0))
        self.display_status_job = None
        self.display.on_state = self.show_display_state     # found (it connects in the background) or lost
        self.show_display_state()

        # Run the monthly backup check shortly after the window is up, then keep checking
        # while the register stays open (it may be left on past midnight on the 1st)
        self.root.after(500, self.monthly_startup_check)
        self.root.after(400, self.check_transaction_file)
        self.root.after(450, self.check_settings_file)
        self.root.after(1500, self.hardware_tick)
        self.apply_scanner_settings()

        # Closing the window blanks the customer display first
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        # Any key press or tap anywhere in the app means the POS is in use
        # (add="+" keeps all the existing key bindings working)
        self.root.bind_all("<KeyPress>", self.on_user_activity, add="+")
        self.root.bind_all("<ButtonPress>", self.on_user_activity, add="+")

    def keyed(self, key, action, *args):
        """A key typed on the keyboard or keypad: the click, and its key on the screen (key) lights
        up, then the key does what it does. A barcode scanner's keys come faster than a person
        types: only its first key clicks (the scanner beeps itself)."""
        now = time.monotonic()
        fast = now - self.key_feedback_time < SCAN_FAST_GAP_S
        self.key_feedback_time = now
        if not fast:
            FEEDBACK.press(self.key_buttons.get(key))
        return action(*args)

    def on_user_activity(self, event=None):
        self.display.note_activity()

    def on_close(self):
        self.pause_serial_scanner()
        self.display.shutdown()
        for lane in (self.printer_lane, self.drawer_lane, self.ports_lane, self.display.lane):
            lane.close()
        FEEDBACK.close()
        log.info("Register closed")
        self.root.destroy()

    def wait_devices(self, timeout=10.0):
        """Run the window until every device lane has finished its jobs (tests). True if they did."""
        lanes = (self.printer_lane, self.drawer_lane, self.ports_lane, self.display.lane)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if all(lane.idle() for lane in lanes):      # all at once: an answer may start a job on another
                return True
            try:
                self.root.update()
            except tk.TclError:
                return False
            time.sleep(0.005)
        return all(lane.idle() for lane in lanes)

    def drawer_lane_for(self, settings):
        """A drawer on its own port has its own lane; one plugged into the printer is opened
        through the printer, after the printer's other jobs."""
        return self.drawer_lane if settings["drawer"]["connection"] == "serial" else self.printer_lane

    # --- Hardware settings ---
    def open_hardware_setup(self):
        win = getattr(self, "hardware_setup", None)
        if win is not None and win.win.winfo_exists():
            win.win.lift()
            return win
        self.hardware_setup = HardwareSetupWindow(self)
        return self.hardware_setup

    def offer_first_setup(self):
        """First start on a computer without saved hardware settings: offer to set them up."""
        if messagebox.askyesno(
                "Hardware Setup",
                "This computer has no hardware setup yet.\n\nFind the customer display, receipt printer, "
                "cash drawer and barcode scanner now with Auto-detect & Test?\n\n"
                "(No = use the standard settings. Hardware Setup is in the lower left corner.)"):
            self.open_hardware_setup().start_wizard()
        else:
            save_settings(self.settings)        # remember the choice: do not ask again

    def show_store_name(self, name):
        """The store's name in the header; a long name in smaller letters so the header still fits."""
        self.store_label.config(text=name, font=("Arial", 22 if len(name) <= 22 else 18, "bold"))

    def check_settings_file(self):
        if self.settings_problem:
            messagebox.showwarning("Hardware settings", f"{self.settings_problem}\n\n"
                                   "Open Hardware Setup to choose the devices again.")

    def apply_settings(self, settings):
        """Use these hardware settings now (display reconnects, scanner port reopens). The store's
        details and the greeting stay as they are (see keep_store_text)."""
        settings = self.settings = keep_store_text(settings, self.settings)
        self.printer_failed = None
        d = settings["display"]
        self.display.probing = False
        for name, value in (("port", d["port"]), ("baudrate", d["baudrate"]), ("protocol", d["protocol"]),
                            ("width", d["width"]), ("enabled", d["enabled"]), ("kind", d["kind"]),
                            ("screen", d["screen"]), ("printer", settings["printer"]["name"])):
            setattr(self.display, name, value)
        self.display.greeting = (d["greeting1"], d["greeting2"])
        self.pause_serial_scanner()
        # in the background; the lower-left note follows it. The scanner starts once the display
        # has let go of its old port (the scanner may have been moved to that port).
        self.display.reconnect(released=lambda: self.settings is settings and self.apply_scanner_settings())
        self.show_store_name(settings["store"]["name"])
        self.show_display_state()
        self.check_hardware()

    def show_display_state(self):
        """A red note in the lower left while the customer display cannot be used (the register
        works without it); nothing while it works."""
        if self.display_status_job:
            self.root.after_cancel(self.display_status_job)
            self.display_status_job = None
        if self.display.connecting:
            self.display_status.config(text=f"Connecting to the customer display ({self.display.where()})...",
                                       fg=MUTED)
        elif self.display.enabled and self.display.ser is None:
            self.display_status.config(
                text=f"Customer display not found on {self.display.where()}: {self.display.last_error}\n"
                     "The register works without it. Press Restart Display once it is connected.", fg=RED_HOVER)
        else:
            self.display_status.config(text="")

    # --- Devices that are not working: say so, keep selling ---
    def hardware_tick(self):
        """Every HARDWARE_CHECK_MS: reconnect a display that came back, and ask Windows about the
        printer and the drawer's port in a worker thread (a shared printer on a computer that is
        switched off can take Windows many seconds to answer: the register must not freeze)."""
        try:
            d = self.settings["display"]
            if self.display.screen_gone():
                self.show_display_state()
            # a display on a port or screen reconnects (a port is opened on the display's lane: one
            # that does not answer, like a Bluetooth port whose device is off, cannot freeze the
            # register); one behind the receipt printer after the worker found that printer answering
            if (d["enabled"] and self.display.ser is None and not self.display.connecting
                    and d["kind"] != "printer"):
                self.display.reconnect()
            self.start_hardware_probe()
        finally:
            self.root.after(HARDWARE_CHECK_MS, self.hardware_tick)

    def start_hardware_probe(self):
        """Ask Windows about the printer and the drawer's port in a worker thread; the answer is
        shown when it comes. If a check is already running, its answer is used (or, if the
        settings changed meanwhile, another check is started then)."""
        if self.hardware_probe is not None:
            return
        gc.collect()        # keep leftover Tk variables from being freed by the worker thread
        settings = json.loads(json.dumps(self.settings))
        d, answer = settings["display"], {}
        # a display behind the receipt printer that is not connected: the worker opens the printer
        # for it (that can take Windows seconds); the register only starts using it
        display_printer = (self.display.printer if d["enabled"] and d["kind"] == "printer"
                           and self.display.ser is None else None)

        def probe():
            try:
                answer["problems"] = hardware_problems(settings)
            except Exception as e:          # never let a check stop the register
                print(f"Hardware check failed: {e}")
                log.error("Hardware check failed", exc_info=True)
            if display_printer:
                try:
                    answer["display_link"] = PrinterDisplayLink(display_printer)
                except Exception:
                    pass                    # still not ready: the display stays unplugged until the next check
        self.hardware_probe = threading.Thread(target=probe, daemon=True)
        self.hardware_probe.start()
        self.root.after(20, self._hardware_answer, answer, settings)

    def _hardware_answer(self, answer, settings):
        if self.hardware_probe is not None and self.hardware_probe.is_alive():
            self.root.after(50, self._hardware_answer, answer, settings)
            return
        self.hardware_probe = None
        link = answer.get("display_link")
        if settings != self.settings:       # Hardware Setup saved meanwhile: ask again about those
            if link is not None:
                link.close()
            self.start_hardware_probe()
            return
        if link is not None:
            if self.display.enabled and self.display.kind == "printer" and self.display.ser is None:
                if self.display.restart(link=link):
                    self.show_display_state()
            else:
                link.close()
        if "problems" in answer:
            self.show_hardware_problems(answer["problems"])

    def check_hardware(self):
        """After a save or a receipt: show what is already known at once (a receipt that did not
        print, or printed again), and ask Windows about the printer and the drawer in a worker
        thread (a printer that does not answer must not freeze the register). The customer
        display and a COM-port scanner have their own red notes (lower left, and the header's right)."""
        self.show_hardware_problems(self.hardware_found)
        self.start_hardware_probe()

    def show_hardware_problems(self, problems):
        """Show these problems (from asking Windows) in the header, with a receipt that did not
        print added: it is always the newest news about the printer."""
        self.hardware_found = dict(problems)
        problems = dict(problems)
        if self.printer_failed and self.settings["printer"]["enabled"] and "Receipt printer" not in problems:
            problems["Receipt printer"] = self.printer_failed
        self.hardware_problems = problems
        for device in ("Receipt printer", "Cash drawer"):
            if device in problems:
                log_problem(device, problems[device])
            else:
                log_fixed(device, "no problem reported any more")
        if problems:
            text = "Not working: " + "; ".join(f"{k} ({v})" for k, v in problems.items()) + "  - click to fix"
        else:
            text = ""
        self.hardware_label.config(text=text)
        return problems

    def apply_scanner_settings(self):
        """Listen to a scanner on a COM port if one is set up (keyboard scanners need nothing)."""
        self.pause_serial_scanner()
        sc = self.settings["scanner"]
        if sc["mode"] == "serial" and sc["port"]:
            self._open_serial_scanner()

    def pause_serial_scanner(self):
        """Stop listening to the scanner's COM port and stop looking for it (Hardware Setup
        listens to the ports itself; closing the app)."""
        if self.scanner_retry_job is not None:
            try:
                self.root.after_cancel(self.scanner_retry_job)
            except tk.TclError:
                pass
            self.scanner_retry_job = None
        if self.serial_scanner is not None:
            self.serial_scanner.stop()
            self.serial_scanner = None
        self.scanner_label.config(text="")

    def _open_serial_scanner(self, problem="not found"):
        """Open the scanner's port. If it is not there (unplugged), say so in the header and
        keep looking: it reconnects by itself when it is plugged back in."""
        self.scanner_retry_job = None
        sc = self.settings["scanner"]
        scanner = SerialScanner(sc["port"], sc["baudrate"])
        scanner.problem = problem
        self.serial_scanner = scanner
        scanner.begin()                 # opened in its own thread: the register does not wait for Windows
        self.root.after(20, self._poll_serial_scanner, scanner)

    def _scanner_not_open(self, scanner):
        """The port could not be opened (not there, unplugged): say so and try again later."""
        self.serial_scanner = None
        if not self.scanner_label.cget("text"):
            print(f"Scanner on {scanner.port} could not be opened: {scanner.error}")
            log_problem("Barcode scanner", f"could not be opened on {scanner.port}: {scanner.error}")
            self.scanner_label.config(text=f"Scanner {scanner.problem} ({scanner.port})")
        self.scanner_retry_job = self.root.after(SCANNER_RETRY_MS, self._open_serial_scanner, scanner.problem)

    def _poll_serial_scanner(self, scanner):
        if scanner is not self.serial_scanner:
            return                      # replaced or stopped
        if not scanner.opened.is_set():
            self.root.after(50, self._poll_serial_scanner, scanner)        # Windows is still opening it
            return
        if scanner.ser is None:
            self._scanner_not_open(scanner)
            return
        if not getattr(scanner, "announced", False):
            scanner.announced = True
            self.scanner_label.config(text="")
            log_fixed("Barcode scanner", f"connected on {scanner.port}")
        try:
            # under a message box (Windows' own dialog: no Tk grab) the barcodes wait in the queue
            while scanner is self.serial_scanner and not message_box_open():
                code = scanner.codes.get_nowait()
                if len(code) >= SCAN_MIN_DIGITS:
                    # handed on, not handled here: an unknown barcode opens a product form that
                    # waits for the person, and this poll must keep running meanwhile (the
                    # form's barcode box can be scanned into; an unplugged scanner is noticed)
                    self.root.after(0, self._serial_barcode_later, code)
        except queue.Empty:
            pass
        finally:                        # keep listening even if one barcode went wrong
            if scanner is self.serial_scanner:
                if scanner.running:
                    self.root.after(100, self._poll_serial_scanner, scanner)
                else:                   # the port failed or disappeared: unplugged
                    print(f"Scanner on {scanner.port} disconnected: {scanner.error}")
                    log_problem("Barcode scanner", f"unplugged from {scanner.port}: {scanner.error}")
                    scanner.stop()
                    self.serial_scanner = None
                    self.scanner_label.config(text=f"Scanner unplugged ({scanner.port})")
                    self.scanner_retry_job = self.root.after(SCANNER_RETRY_MS, self._open_serial_scanner, "unplugged")

    def _serial_barcode_later(self, code):
        if message_box_open():          # a box opened since: wait until it is closed
            self.root.after(100, self._serial_barcode_later, code)
            return
        self.serial_barcode(code)

    def serial_barcode(self, code):
        """A barcode from the scanner on a COM port goes where a keyboard scanner's would: to the
        register, or, while another window of the app is in use, into its text box followed by
        Enter, but only a box meant for barcodes (a product form's barcode box, the Products
        search): never a number box such as Receive stock's cases. Anywhere else it is not used
        (a beep)."""
        try:
            focus = self.root.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        try:
            grab = self.root.grab_current()
        except (KeyError, tk.TclError):
            grab = None
        if grab is None and (focus is None or focus.winfo_toplevel() is self.root):
            self.handle_barcode(code)
            return
        if getattr(focus, "takes_barcode", False):
            focus.delete(0, "end")
            focus.insert(0, code)
            focus.event_generate("<Return>")
            return
        setup = getattr(self, "hardware_setup", None)
        if (setup is not None and getattr(setup, "scanner_testing", False) and grab is None
                and focus is not None and setup.win.winfo_exists() and focus.winfo_toplevel() is setup.win):
            setup.scanner_testing = False      # Hardware Setup > Test: the scan goes into the cart
            self.handle_barcode(code)
            setup.say(f"Read {code} from the scanner: it went into the cart.")
            return
        print(f"Barcode {code} from the scanner was not used: another window is in use")
        log.warning(f"Barcode {code} from the scanner was not used: another window was in use")
        self.root.bell()

    # --- Sales file ---
    def check_transaction_file(self):
        """At start-up: if the sales file cannot be read, say so now, not at the first Total."""
        try:
            load_transactions()
        except TransactionFileError as e:
            show_transaction_file_error(f"{e}\n\nSales cannot be saved until this is fixed.")

    # --- Customer display ---
    def restart_display(self):
        """Restart Display button: reconnect the customer display (in the background) and redraw it."""
        self.display.reconnect(done=self._display_restarted)
        if self.display.connecting:
            self.display_status.config(text=f"Restarting the display ({self.display.where()})...", fg=MUTED)
        self.entry.focus_force()        # so the next scan's digits go to the price box

    def _display_restarted(self, ok):
        if ok:
            text, colour = f"Display restarted ({self.display.where()})", GREEN
        elif not self.display.enabled:
            text, colour = "The customer display is switched off in Hardware Setup.", RED_HOVER
        else:
            text, colour = (f"Display not found on {self.display.where()}: {self.display.last_error}\n"
                            "Check the cable and power, then press again."), RED_HOVER
        self.display_status.config(text=text, fg=colour)
        if self.display_status_job:
            self.root.after_cancel(self.display_status_job)
        self.display_status_job = self.root.after(DISPLAY_STATUS_MS, self._clear_display_status)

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
        self.scan_max_gap = 0.0
        self.scan_gaps = []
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

        A person presses digits about 100 ms apart (a repeated key 60-80 ms); a USB scanner
        "types" a whole barcode in a few milliseconds (wireless ones 20-40 ms per key). The
        first digits of a run are treated as normal typing (they cannot be told apart yet), but
        as soon as the run is a scanner (SCAN_TRIGGER_DIGITS digits all under SCAN_FAST_GAP_S
        apart, or SCAN_MIN_DIGITS digits mostly under it), the digits of this run that already
        reached the price box are taken back, and the rest are collected as a barcode instead.
        A slower run is typing, even if Enter follows it quickly."""
        now = time.monotonic()
        gap = now - self.scan_last_time
        continuing = bool(self.scan_digits) and gap <= SCAN_MAX_GAP_S
        self.scan_last_time = now

        if not continuing:
            if self.scan_active:
                self.finish_scan()          # the previous run was a scan that sent no Enter
            self.scan_digits = [ch]
            self.scan_max_gap = 0.0
            self.scan_gaps = []
            before = self._price_len()
            self.button_press(ch)
            self.scan_taken = self._price_len() - before
            return

        self.scan_digits.append(ch)
        self.scan_max_gap = max(self.scan_max_gap, gap)
        self.scan_gaps.append(gap)
        middle = sorted(self.scan_gaps)[len(self.scan_gaps) // 2]       # the median gap
        is_scanner = (len(self.scan_digits) >= SCAN_TRIGGER_DIGITS and self.scan_max_gap <= SCAN_FAST_GAP_S
                      or len(self.scan_digits) >= SCAN_MIN_DIGITS and middle <= SCAN_FAST_GAP_S)
        if self.scan_active:
            self._arm_scan_timer()          # a scanner is typing: keep it out of the price box
        elif is_scanner:
            for _ in range(self.scan_taken):
                self.backspace()            # take back what this run put into the price box
            self.scan_taken = 0
            self.scan_active = True
            self._arm_scan_timer()
        else:
            before = self._price_len()
            self.button_press(ch)
            self.scan_taken += self._price_len() - before

    def on_tab(self):
        """Tab ends a scan (scanners set to send Tab after the barcode) and the focus stays in
        the price box; otherwise Tab moves the focus, as before."""
        if self.scan_active:
            self.finish_scan()
            return "break"
        return None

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
        try:
            transactions = load_transactions()
        except TransactionFileError as e:
            show_transaction_file_error(e)
            return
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
        job = self.receipt_job
        if job is not None and job["transaction"].get("id") == last_txn.get("id"):
            job["abandoned"] = True
            self.receipt_job = None
            self.show_receipt_status()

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
            self.display.show_text("REMOVED", removed_item["name"])     # cut to the line length by show_text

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
        self.sale_note.config(text="")

    # --- Transactions ---
    def finish_sale(self):
        if not self.products:
            messagebox.showwarning("Empty", "No products in cart")
            return

        if not self.receipt_allows_total():
            return

        for p in self.products:
            p.setdefault("qty", 1)

        total_amount = sum(p["price"]*p["qty"] for p in self.products)
        
        # The customer sees the amount
        self.display.center_text("TOTAL", f"${total_amount:.2f}")

        # Total saves the sale straight away: there is no payment-method question
        # (cancel a saved sale afterwards with Cancel Last)
        try:
            transactions = load_transactions()
        except TransactionFileError as e:
            # Never start a new list over a file we could not read: that would erase every
            # earlier sale. The cart stays as it is, so the sale can be saved once it is fixed.
            show_transaction_file_error(f"The sale was NOT saved.\n{e}")
            return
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

        # No box to close: the total stays on the register and the customer display
        self.products = []
        self.update_product_list()
        self.total_label.config(text=f"Sale #{transaction['id']}: ${total_amount:.2f}")
        if self.display.enabled and self.display.ser is not None:
            shown = f"The customer display shows TOTAL ${total_amount:.2f}."
        elif self.display.enabled:
            shown = "The customer display is not connected: tell the customer the total."
        else:
            shown = "No customer display is set up: tell the customer the total."
        self.sale_note.config(text=f"Saved. {shown}")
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
        barcode_entry.takes_barcode = True      # a COM-port scanner may fill it (POSApp.serial_barcode)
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

        show_modal(dlg, parent)
        # Barcode known: the cashier's next job is the price. Otherwise the scanner can fill the barcode box.
        (price_entry if barcode_var.get() and not editing else barcode_entry if not editing else name_entry).focus_set()
        parent.wait_window(dlg)
        gc.collect()        # free the form's Tk variables here, on the window's thread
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
        search_entry.takes_barcode = True       # a COM-port scanner may fill it (POSApp.serial_barcode)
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
                win, "Receive stock", f"How many CASES of\n{p['name']}\nwere received?\n"
                f"({case_size} units in a case; {now} units in stock now)", "cases", ok_text="Receive",
                preview=lambda n, u: f"= {n * case_size} units received:  stock {now} \u2192 {now + n * case_size} units")
            if cases:
                catalog = load()
                for q in catalog:
                    if q["id"] == p["id"]:
                        q["stock"] += cases * case_size
                if save_products(catalog):
                    refresh(p["id"])
                    note_label.config(text=f"Received {cases} case(s) = {cases * case_size} units of {p['name']}.  "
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
        # Each button says what it acts on: a product (New / Edit / Delete Product), its stock
        # (Receive / Remove Stock), or the sale in progress (Add to Cart)
        for text, cmd, bg, hover in (("Add to Cart", add_to_cart, AMBER, AMBER_HOVER),
                                     ("New Product", add, GREEN, GREEN_HOVER), ("Edit Product", edit, BLUE, BLUE_HOVER),
                                     ("Receive Stock", add_stock, TEAL, TEAL_HOVER),
                                     ("Remove Stock", remove_stock, PURPLE, PURPLE_HOVER),
                                     ("Delete Product", delete, RED, RED_HOVER),
                                     ("Close", win.destroy, KEY, KEY_HOVER)):
            styled_button(buttons, text, cmd, bg, hover, width=13, height=2,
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
        try:
            transactions = normalize_transactions(load_transactions())
        except TransactionFileError as e:
            show_transaction_file_error(e)
            return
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

        # The whole report is built as text first and put in the window in one go
        # (one insert instead of one per line: much faster with many sales)
        report_lines = []
        add = report_lines.append

        # --- Transaction listing ---
        for tx in transactions:
            add(transaction_header(tx) + "\n")
            for p in tx["products"]:
                add(f"   - {p['name']}: ${p['price']:.2f} x{p['qty']}\n")
            add("\n")

        # --- Overall totals ---
        add("=" * 50 + "\n")
        add(f"Total Sales:         ${total_sales:.2f}\n")

        today = datetime.now()
        today_str = today.strftime("%Y-%m-%d")
        daily_total = sum(tx['total_amount'] for tx in transactions if tx['datetime'].startswith(today_str))
        add(f"Today's Sales:       ${daily_total:.2f}\n")

        dates = [parse_tx_datetime(tx['datetime']) for tx in transactions]     # read each date once
        week_start = today - timedelta(days=7)
        week_total = sum(
            tx['total_amount'] for tx, dt in zip(transactions, dates)
            if dt and week_start <= dt <= today
        )
        add(f"This Week's Sales:   ${week_total:.2f}\n")

        month_total = sum(
            tx['total_amount'] for tx, dt in zip(transactions, dates)
            if dt and dt.month == today.month and dt.year == today.year
        )
        add(f"This Month's Sales:  ${month_total:.2f}\n")

        # --- Monthly breakdown ---
        add("\n" + "=" * 50 + "\n")
        add("MONTHLY TOTALS BREAKDOWN\n")
        add("=" * 50 + "\n")

        month_rows, month_undated = sales_by_month(transactions)
        for label, count, amount in month_rows:
            add(f"{label:<20} {count:>4} transaction(s)   ${amount:.2f}\n")
        if month_undated:
            add(f"{'(no usable date)':<20} {month_undated[0]:>4} transaction(s)   ${month_undated[1]:.2f}\n")

        add("=" * 50 + "\n")

        # --- Weekly breakdown (Monday to Sunday) ---
        add("\n" + "=" * 50 + "\n")
        add("WEEKLY TOTALS (MONDAY TO SUNDAY)\n")
        add("=" * 50 + "\n")
        week_rows, week_undated = sales_by_week(transactions)
        for label, count, amount in week_rows:
            add(f"{label}\n{'':<8}{count:>4} transaction(s)   ${amount:.2f}\n")
        if week_undated:
            add(f"{'(no usable date)':<20} {week_undated[0]:>4} transaction(s)   ${week_undated[1]:.2f}\n")
        add("=" * 50 + "\n")

        # --- Payment method breakdown: only for older sales that recorded one ---
        if has_recorded_payments(transactions):
            add("\n" + "=" * 50 + "\n")
            add("SALES BY PAYMENT METHOD\n")
            add("=" * 50 + "\n")
            for method, count, amount in payment_summary(transactions):
                add(f"{method:<20} {count:>4} transaction(s)   ${amount:.2f}\n")
            add("=" * 50 + "\n")

        text.insert(tk.END, "".join(report_lines))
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
        """Print the receipt in the background (the printer's lane); a drawer on its own port
        opens at the same time (its lane). The answer comes back in _receipt_part."""
        job = self.receipt_job
        if job is not None and job["state"] == "printing":
            messagebox.showinfo("Receipt", "The receipt is still printing.")
            return
        settings = {k: dict(v) if isinstance(v, dict) else v for k, v in self.settings.items()}
        pr, dr = settings["printer"], settings["drawer"]
        serial_drawer = dr["enabled"] and dr["connection"] == "serial"
        deadline = time.monotonic() + DRAWER_MAX_WAIT_S
        self.receipt_note = ""
        if not pr["enabled"]:
            def told(result, error):
                note = ("The cash drawer was opened." if error is None
                        else f"The cash drawer did not open:\n{self.drawer_reason(error)}")
                messagebox.showinfo("Receipt", "No receipt printer is set up.\nChoose one in Hardware Setup.\n\n" + note)
            if serial_drawer:           # it does not need the printer
                self.drawer_lane.run(open_drawer, settings, deadline, done=told, max_age=DRAWER_MAX_WAIT_S)
            else:
                messagebox.showinfo("Receipt", "No receipt printer is set up.\nChoose one in Hardware Setup.")
            return
        chunks = fit_to_width(receipt_chunks(transaction, settings["store"]), pr["chars"])
        drawer_by_printer = dr["enabled"] and dr["connection"] == "printer" and pr["mode"] == "receipt"
        job = {"transaction": transaction, "state": "printing", "started": time.monotonic(),
               "waiting": {"print"} | ({"drawer"} if serial_drawer else set()),
               "print": None, "drawer": None, "drawer_by_printer": drawer_by_printer, "abandoned": False}
        self.receipt_job = job
        if pr["mode"] == "text":
            self.printer_lane.run(print_text_lines, pr["name"], "".join(chunks).splitlines(), None, pr["chars"],
                                  done=lambda r, e: self._receipt_part(job, "print", r, e))
        else:
            self.printer_lane.run(print_raw_receipt, pr["name"], chunks, dr["pin"] if drawer_by_printer else None,
                                  deadline, done=lambda r, e: self._receipt_part(job, "print", r, e))
        # A drawer on its own port does not depend on the printer: it opens even if the
        # receipt cannot be printed (the sale is saved and change must be given).
        if serial_drawer:
            self.drawer_lane.run(open_drawer, settings, deadline, max_age=DRAWER_MAX_WAIT_S,
                                 done=lambda r, e: self._receipt_part(job, "drawer", r, e))
        self.show_receipt_status()

    @staticmethod
    def drawer_reason(error):
        if isinstance(error, LaneTooLate):
            return (f"Windows did not answer within {DRAWER_MAX_WAIT_S} seconds, so it was left shut "
                    "(it must not pop open later). Open it with its key.")
        return str(error)

    def _receipt_part(self, job, part, result, error):
        """The window's thread: one lane answered for this receipt. Whether Total may go on
        depends on the printer alone (a drawer on its own port that hangs must not keep the
        receipt "printing"); the message waits for both answers."""
        job[part] = (result, error)
        job["waiting"].discard(part)
        if part == "print":
            if error is not None:
                job["state"] = "failed"
                self.printer_failed = f"last receipt did not print: {error}"
            else:
                job["state"] = "printed"
                if self.receipt_job is job:
                    self.receipt_job = None
                if self.printer_failed:
                    self.printer_failed = None      # a receipt printed again: the printer works
            self.show_receipt_status()
        if not job["waiting"]:
            self._receipt_finished(job)

    def _receipt_finished(self, job):
        print_result, print_error = job["print"]
        drawer_error = None
        if job["drawer"] is not None:
            drawer_error = job["drawer"][1]
        elif job["drawer_by_printer"] and print_error is None and print_result is False:
            drawer_error = LaneTooLate("too late")
        if drawer_error is not None:
            self.receipt_note = "Cash drawer did not open" + (
                f": Windows took over {DRAWER_MAX_WAIT_S} s" if isinstance(drawer_error, LaneTooLate) else "")
        self.show_receipt_status()
        if job["abandoned"] and (print_error is not None or drawer_error is not None):
            log.warning("Receipt the cashier went on without: "
                        + (f"it did not print ({print_error}). " if print_error is not None else "")
                        + (f"The cash drawer did not open ({drawer_error})." if drawer_error is not None else ""))
        if job["abandoned"]:            # the cashier went on without it: only the header tells
            self.check_hardware()
            return
        drawer_note = None
        if job["drawer"] is not None:
            drawer_note = ("The cash drawer was opened." if drawer_error is None
                           else f"The cash drawer did not open either:\n{self.drawer_reason(drawer_error)}")
        elif job["drawer_by_printer"] and print_error is not None:
            drawer_note = ("The cash drawer opens with the receipt, so it may not have opened either: "
                           "open it with its key if needed.")
        if print_error is not None:
            self.check_hardware()               # name the printer in the header before the message
            messagebox.showerror("Printer Error", f"{print_error}\n\nCheck the printer, then press Print Receipt "
                                 "to print it again (Total waits until it prints or you go on without it)."
                                 + (f"\n\n{drawer_note}" if drawer_note else ""))
        elif drawer_error is not None:
            messagebox.showerror("Cash drawer", "The receipt printed, but the cash drawer did not open:\n"
                                 + self.drawer_reason(drawer_error))
        self.check_hardware()

    def show_receipt_status(self):
        """The header line about the last receipt (it refreshes itself while one prints)."""
        job = self.receipt_job
        if job is None:
            text, colour = self.receipt_note, RED_HOVER
        elif job["state"] == "printing":
            waited = self.printer_lane.stuck_for()
            text = (f"Waiting for Windows: receipt printer ({int(waited)} s)" if waited >= LANE_STUCK_S
                    else "Printing receipt...")
            colour = RED_HOVER if waited >= LANE_STUCK_S else MUTED
        else:
            text, colour = "Last receipt did not print - press Print Receipt", RED_HOVER
        self.receipt_label.config(text=text, fg=colour)
        if job is not None and job["state"] == "printing" and self.receipt_tick is None:
            self.receipt_tick = self.root.after(1000, self._receipt_tick)

    def _receipt_tick(self):
        self.receipt_tick = None
        self.show_receipt_status()

    def receipt_allows_total(self):
        """Total waits for the last receipt: while it prints, and after it did not print until it
        is printed again or the cashier goes on without it. True if Total may go ahead."""
        job = self.receipt_job
        if job is None:
            return True
        if job["state"] == "printing":
            waited = time.monotonic() - job["started"]
            if waited < LANE_STUCK_S:
                messagebox.showinfo("Receipt", "The last receipt is still printing.\n"
                                    "Press Total again once it has printed.")
                return False
            if not messagebox.askyesno("Receipt", f"The receipt printer has not answered for {int(waited)} "
                                       "seconds.\n\nFinish this sale without waiting for the last receipt?"):
                return False
        else:
            answer = messagebox.askyesnocancel(
                "Last receipt did not print",
                f"The receipt of transaction #{job['transaction'].get('id', '?')} did not print.\n\n"
                "Yes: print it again now\nNo: go on without it\nCancel: go back")
            if answer is None:
                return False
            if answer:
                self.receipt_job = None
                self.print_receipt(job["transaction"])
                return False
        job["abandoned"] = True
        self.receipt_job = None
        self.show_receipt_status()
        return True

    def print_last_receipt(self):
        if not self.last_transaction:
            messagebox.showinfo("No Transaction", "No transaction to print.")
            return
        self.print_receipt(self.last_transaction)

# ---------- Hardware Setup ----------
class BackgroundSteps:
    """For a setup window: a call that can make Windows wait runs on a device's lane, and the
    window goes on with its answer (on the window's thread) only if the window is still open
    and nothing newer was started on the same channel (the person moved on, or pressed again)."""

    def _tokens(self):
        return self.__dict__.setdefault("_background_tokens", {})

    def _open(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def _guard(self, channel, then):
        tokens = self._tokens()
        token = tokens[channel] = object()

        def answer(*result):
            if tokens.get(channel) is token and self._open():
                then(*result)
        return answer

    def background(self, lane, fn, *args, then, channel="step"):
        """fn(*args) on lane; then(result, error) here."""
        lane.run(fn, *args, done=self._guard(channel, then))

    def background_display(self, then, channel="step", probe=False, **values):
        """The customer display with these settings, its port opened on its lane; then(ok) here."""
        self.app.display.configure_async(done=self._guard(channel, then), probe=probe, **values)

    def forget_background(self, channel="step"):
        self._tokens().pop(channel, None)


def _setup_button(parent, text, command, colour=None, hover=None, width=16):
    return styled_button(parent, text, command, colour or KEY, hover or KEY_HOVER, width=width, height=2,
                         font=("Arial", 12, "bold"))


class HardwareSetupWindow(BackgroundSteps):
    """What the register uses for its customer display, receipt printer, cash drawer and
    scanner, a Test button for each, and two ways to change them: Auto-detect & Test
    (guided, one device at a time) and Advanced Setup (every setting by hand)."""

    DEVICES = (("display", "Customer display"), ("printer", "Receipt printer"),
               ("drawer", "Cash drawer"), ("scanner", "Barcode scanner"))

    def __init__(self, app):
        self.app = app
        self.wizard = None
        self.advanced = None
        self.greeting = None
        self.store = None
        self.status = None
        win = self.win = tk.Toplevel(app.root)
        win.title("Hardware Setup")
        win.configure(bg=BG, padx=24, pady=18)
        win.transient(app.root)
        tk.Label(win, text="Hardware Setup", font=("Arial", 20, "bold"), bg=BG, fg=TEXT).grid(
            row=0, column=0, columnspan=3, sticky="w")
        tk.Label(win, text="The devices this register uses. Press Test to check one, or let the app "
                 "find them with Auto-detect & Test.", font=("Arial", 12), bg=BG, fg=MUTED,
                 wraplength=760, justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 12))
        self.rows = {}
        tests = {"display": self.test_display, "printer": self.test_printer,
                 "drawer": self.test_drawer, "scanner": self.test_scanner}
        for i, (key, title) in enumerate(self.DEVICES):
            tk.Label(win, text=title, font=("Arial", 13, "bold"), bg=BG, fg=TEXT, width=16, anchor="w").grid(
                row=2 + i, column=0, sticky="nw", pady=6)
            value = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=TEXT, wraplength=470,
                             justify="left", anchor="w", width=52)
            value.grid(row=2 + i, column=1, sticky="w", pady=6)
            _setup_button(win, "Test", tests[key], TEAL, TEAL_HOVER, width=8).grid(row=2 + i, column=2, padx=(10, 0))
            if key == "printer":        # what Windows knows about the printer and its queue
                _setup_button(win, "Status", self.start_printer_status, BLUE, BLUE_HOVER, width=8).grid(
                    row=2 + i, column=3, padx=(6, 0))
            self.rows[key] = value
        # What the customer display shows while the register is not in use
        tk.Label(win, text="Idle greeting", font=("Arial", 13, "bold"), bg=BG, fg=TEXT, width=16, anchor="w").grid(
            row=6, column=0, sticky="nw", pady=6)
        self.rows["greeting"] = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=TEXT, wraplength=470,
                                         justify="left", anchor="w", width=52)
        self.rows["greeting"].grid(row=6, column=1, sticky="w", pady=6)
        _setup_button(win, "Change", self.start_greeting, TEAL, TEAL_HOVER, width=8).grid(row=6, column=2, padx=(10, 0))
        # The store's name: the register's header and the top of the receipt
        tk.Label(win, text="Store & receipt", font=("Arial", 13, "bold"), bg=BG, fg=TEXT, width=16, anchor="w").grid(
            row=7, column=0, sticky="nw", pady=6)
        self.rows["store"] = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=TEXT, wraplength=470,
                                      justify="left", anchor="w", width=52)
        self.rows["store"].grid(row=7, column=1, sticky="w", pady=6)
        _setup_button(win, "Change", self.start_store, TEAL, TEAL_HOVER, width=8).grid(row=7, column=2, padx=(10, 0))
        # The click of every button and key (it can be switched off for a quiet shop)
        tk.Label(win, text="Key sound", font=("Arial", 13, "bold"), bg=BG, fg=TEXT, width=16, anchor="w").grid(
            row=8, column=0, sticky="nw", pady=6)
        self.rows["sound"] = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=TEXT, wraplength=470,
                                      justify="left", anchor="w", width=52)
        self.rows["sound"].grid(row=8, column=1, sticky="w", pady=6)
        self.sound_button = _setup_button(win, "", self.toggle_sound, TEAL, TEAL_HOVER, width=8)
        self.sound_button.grid(row=8, column=2, padx=(10, 0))
        # What went wrong and when (pos_errors.log): to look at, or to send to whoever helps you
        tk.Label(win, text="Error log", font=("Arial", 13, "bold"), bg=BG, fg=TEXT, width=16, anchor="w").grid(
            row=9, column=0, sticky="nw", pady=6)
        self.rows["log"] = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=TEXT, wraplength=470,
                                    justify="left", anchor="w", width=52)
        self.rows["log"].grid(row=9, column=1, sticky="w", pady=6)
        _setup_button(win, "Open", self.open_error_log, TEAL, TEAL_HOVER, width=8).grid(row=9, column=2, padx=(10, 0))
        self.result = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=GREEN, wraplength=760,
                               justify="left", anchor="w", height=3)
        self.result.grid(row=10, column=0, columnspan=3, sticky="w", pady=(10, 4))
        buttons = tk.Frame(win, bg=BG)
        buttons.grid(row=11, column=0, columnspan=3, pady=(6, 0))
        _setup_button(buttons, "Auto-detect & Test", self.start_wizard, GREEN, GREEN_HOVER, width=18).pack(side="left", padx=5)
        _setup_button(buttons, "Advanced Setup", self.start_advanced, BLUE, BLUE_HOVER).pack(side="left", padx=5)
        _setup_button(buttons, "Close", self.close).pack(side="left", padx=5)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        self.refresh()

    def refresh(self):
        s = self.app.settings
        d = self.app.display
        display_text = describe_display(s["display"], s["printer"]["name"])
        if s["display"]["enabled"]:
            display_text += "\n" + ("Connecting..." if d.connecting else "Connected" if d.ser
                                    else f"Not found: {d.last_error}")
        self.rows["display"].config(text=display_text)
        printer_text = describe_printer(s["printer"])
        self.rows["printer"].config(text=printer_text)
        if s["printer"]["enabled"] and win32print is not None:
            name = s["printer"]["name"]

            def listed(printers, error):        # Windows' printer list, asked on its lane
                if error is None and self.app.settings["printer"]["name"] == name:
                    installed = [n.lower() for n in printers]
                    self.rows["printer"].config(text=printer_text + "\n" + (
                        "Installed in Windows" if name.lower() in installed
                        else "Not installed in Windows under this name"))
            self.background(self.app.ports_lane, list_printers, then=listed, channel="refresh")
        self.rows["drawer"].config(text=describe_drawer(s))
        scanner_text = describe_scanner(s["scanner"])
        if s["scanner"]["mode"] == "serial":
            scanner_text += "\n" + ("Listening" if self.app.serial_scanner else
                                    "Not connected (the register keeps looking for it)")
        self.rows["scanner"].config(text=scanner_text)
        d = s["display"]
        too_long = self.greeting_too_long()
        self.rows["greeting"].config(text=f"{d['greeting1']}\n{d['greeting2']}" + (f"\n{too_long}" if too_long else ""),
                                     fg=RED_HOVER if too_long else TEXT)
        st = s["store"]
        self.rows["store"].config(text=st["name"] + "\n" + ", ".join(
            st[k] for k in ("address1", "address2", "phone") if st[k]))
        on = s["sound"]["keys"]
        self.rows["sound"].config(text="On: every button on the screen and every key clicks when pressed" if on
                                  else "Off: buttons and keys are silent (they still light up)")
        self.sound_button.config(text="Turn off" if on else "Turn on")
        count, latest = error_log_summary()
        if count:
            when = " ".join(latest.split(" ", 2)[:2])
            self.rows["log"].config(text=f"{count} problem{'s' if count != 1 else ''} written in {ERROR_LOG_FILE}, "
                                         f"the latest on {when}", fg=TEXT)
        else:
            self.rows["log"].config(text=f"No problems written yet ({ERROR_LOG_FILE})", fg=TEXT)

    def say(self, text, ok=True):
        self.result.config(text=text, fg=GREEN if ok else RED_HOVER)

    def test_display(self):
        if not self.app.settings["display"]["enabled"]:
            self.say("The customer display is switched off in this setup.", ok=False)
            return
        self.say(f"Testing the customer display ({self.app.display.where()})...")

        def tested(ok):
            if ok:
                self.app.display.show_test("EXAMPLE POS TEST", "DISPLAY OK")
                self.say("Look at the customer display: it should show EXAMPLE POS TEST / DISPLAY OK.")
            else:
                self.say(f"The display was not found on {self.app.display.where()}: {self.app.display.last_error}",
                         ok=False)
            self.refresh()
        self.background_display(tested, channel="test")

    def test_printer(self):
        pr = self.app.settings["printer"]
        if not pr["enabled"]:
            self.say("No receipt printer is set up.", ok=False)
            return
        self.say(f"Sending a test slip to {pr['name']}...")

        def printed(result, error):
            if error is None:
                self.say(f"A test slip was sent to {pr['name']}. Check that it is readable and the line of "
                         "numbers fits on one line.")
            else:
                self.say(f"The test slip could not be printed: {error}", ok=False)
        self.background(self.app.printer_lane, print_test_slip, pr["name"], pr["mode"], pr["chars"],
                        then=printed, channel="test")

    def test_drawer(self):
        if not self.app.settings["drawer"]["enabled"]:
            self.say("No cash drawer is set up.", ok=False)
            return
        settings = json.loads(json.dumps(self.app.settings))
        self.say("Opening the cash drawer...")

        def opened(result, error):
            if error is None:
                self.say("The cash drawer was told to open. If it did not, run Auto-detect & Test.")
            else:
                self.say(self.app.drawer_reason(error), ok=False)
        self.background(self.app.drawer_lane_for(settings), open_drawer, settings,
                        time.monotonic() + DRAWER_MAX_WAIT_S, then=opened, channel="test")

    def test_scanner(self):
        sc = self.app.settings["scanner"]
        if sc["mode"] == "serial":
            self.scanner_testing = True     # serial_barcode puts the next scan into the cart and says so
            self.say(f"Scan a barcode now: it should go into the cart (scanner on {sc['port']}).")
        else:
            self.say("Close this window and scan a barcode: it should go into the cart. "
                     "A scanner that types like a keyboard needs no setup.")

    def start_wizard(self):
        if self.wizard is None or not self.wizard.win.winfo_exists():
            self.wizard = AutoSetupWizard(self)
        self.wizard.win.lift()

    def start_store(self):
        if self.store is None or not self.store.win.winfo_exists():
            self.store = StoreInfoDialog(self)
        self.store.win.lift()

    def start_greeting(self):
        if self.greeting is None or not self.greeting.win.winfo_exists():
            self.greeting = GreetingDialog(self)
        self.greeting.win.lift()

    def open_error_log(self):
        """The log in Notepad (Windows' program for .log files)."""
        path = os.path.abspath(ERROR_LOG_FILE)
        if not os.path.exists(path):
            self.say(f"No problems have been written yet, so there is no {ERROR_LOG_FILE}.")
            return
        if open_file(path):
            self.say(f"Opened {path}.")
        else:
            self.say(f"Could not open it. It is {path}", ok=False)

    def toggle_sound(self):
        """Key sound on or off, saved at once (like the greeting and the store's details)."""
        s = json.loads(json.dumps(self.app.settings))
        s["sound"]["keys"] = not s["sound"]["keys"]
        problem = save_settings(s)
        if problem:
            self.say(f"{SETTINGS_FILE} could not be written: {problem}", ok=False)
            return
        self.app.settings = s
        FEEDBACK.sound_on = s["sound"]["keys"]
        self.refresh()
        self.say("Key sound is on." if s["sound"]["keys"] else "Key sound is off.")

    def start_printer_status(self):
        if not self.app.settings["printer"]["enabled"]:
            self.say("No receipt printer is set up.", ok=False)
            return
        if self.status is None or not self.status.win.winfo_exists():
            self.status = PrinterStatusDialog(self)
        else:
            self.status.check()
        self.status.win.lift()

    def start_advanced(self):
        if self.advanced is None or not self.advanced.win.winfo_exists():
            self.advanced = AdvancedSetupDialog(self)
        self.advanced.win.lift()

    def greeting_too_long(self):
        """A warning if the saved idle greeting is wider than the customer display (after the
        display was changed to fewer characters it would be cut off), else None."""
        d = self.app.settings["display"]
        width, longest = d["width"], max(len(d["greeting1"]), len(d["greeting2"]))
        if longest > width:
            return (f"Too long for this display ({longest} characters, it shows {width}): "
                    "the end is cut off. Press Change to shorten it.")
        return None

    def settings_saved(self, settings, source=None):
        """Called by the wizard or the advanced form after a successful save."""
        self.app.apply_settings(settings)
        closed = None
        wizard = self.wizard if self.wizard is not None and self.wizard.win.winfo_exists() else None
        if wizard is not None and wizard is not source:
            # devices the wizard has not changed yet take the saved values, so its own Save
            # later does not put back the devices from before this save
            for section in ("display", "printer", "drawer", "scanner"):
                if wizard.new[section] == wizard.original[section]:
                    wizard.new[section] = json.loads(json.dumps(self.app.settings[section]))
                    if section == "display":    # the printer it is plugged into, as just saved
                        d = wizard.new["display"]
                        wizard.display_printer = (self.app.settings["printer"]["name"]
                                                  if d["enabled"] and d["kind"] == "printer" else None)
            wizard.original = json.loads(json.dumps(self.app.settings))     # its Cancel goes back to THIS save
        advanced = self.advanced if self.advanced is not None and self.advanced.win.winfo_exists() else None
        if advanced is not None and advanced is not source:
            advanced.win.destroy()      # its form shows the devices from before this save: saving it would undo it
            closed = " Advanced Setup was closed: it showed the settings from before; open it again to see these."
        self.refresh()
        too_long = self.greeting_too_long()
        if too_long:
            self.say("Saved. The register now uses these devices. But the idle greeting is "
                     + too_long[0].lower() + too_long[1:], ok=False)
        else:
            self.say("Saved. The register now uses these devices." + (closed or ""))

    def close(self):
        for child in (self.wizard, self.advanced, self.greeting, self.store, self.status):
            if child is not None and child.win.winfo_exists():
                child.cancel()
        self.win.destroy()
        self.app.entry.focus_force()


class PrinterStatusDialog(BackgroundSteps):
    """Hardware Setup > Status (receipt printer): what Windows knows about the printer (its
    driver, port, what it reports) and what waits in its queue. Windows is asked on a lane (it
    can be slow); Check again asks once more, for example after taking out the paper."""

    def __init__(self, setup):
        self.setup, self.app = setup, setup.app
        win = self.win = tk.Toplevel(setup.win)
        win.title("Printer status")
        win.configure(bg=BG, padx=20, pady=16)
        win.transient(setup.win)
        tk.Label(win, text="Printer status", font=("Arial", 18, "bold"), bg=BG, fg=TEXT).pack(anchor="w")
        tk.Label(win, text="What Windows knows about the receipt printer. To see what it reports, take out the "
                 "paper or open the cover, then press Check again.", font=("Arial", 11), bg=BG, fg=MUTED,
                 wraplength=640, justify="left").pack(anchor="w", pady=(2, 8))
        self.text = tk.Text(win, width=80, height=16, font=("Courier New", 11), wrap="word", bg=PANEL,
                            fg=TEXT, relief="flat", padx=8, pady=6)
        self.text.pack(fill="both", expand=True)
        buttons = tk.Frame(win, bg=BG)
        buttons.pack(pady=(10, 0))
        _setup_button(buttons, "Check again", self.check, TEAL, TEAL_HOVER, width=12).pack(side="left", padx=5)
        _setup_button(buttons, "Close", self.cancel, width=10).pack(side="left", padx=5)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda e: self.cancel())
        self.check()

    def show(self, text):
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.config(state="disabled")

    def check(self):
        name = self.app.settings["printer"]["name"]
        self.show(f"Asking Windows about {name}...")

        def answered(report, error):
            self.show(report if error is None else f"Windows could not be asked about {name}: {error}")
        self.background(self.app.ports_lane, printer_report, name, then=answered, channel="status")

    def cancel(self):
        self.forget_background("status")
        self.win.destroy()


class StoreInfoDialog:
    """Change the store's name (the register's header and the top of the receipt) and the
    other lines of the receipt: address, phone and the lines at the bottom."""

    def __init__(self, setup):
        self.setup, self.app = setup, setup.app
        store = self.app.settings["store"]
        win = self.win = tk.Toplevel(setup.win)
        win.title("Store and Receipt")
        win.configure(bg=BG, padx=24, pady=16)
        win.transient(setup.win)
        tk.Label(win, text="Store and receipt", font=("Arial", 20, "bold"), bg=BG, fg=TEXT).grid(
            row=0, column=0, columnspan=3, sticky="w")
        tk.Label(win, text="The name is shown at the top of the register. All of these are printed on every "
                 "receipt; leave a line empty to leave it off.", font=("Arial", 12), bg=BG, fg=MUTED,
                 wraplength=560, justify="left").grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 10))
        form = tk.Frame(win, bg=BG)
        form.grid(row=2, column=0, sticky="nw")
        self.vars, self.counts = {}, {}
        for i, (key, label) in enumerate(RECEIPT_FIELDS):
            tk.Label(form, text=label, font=("Arial", 12, "bold"), bg=BG, fg=TEXT, anchor="e", width=14).grid(
                row=i, column=0, sticky="e", padx=(0, 8), pady=4)
            var = tk.StringVar(value=store[key])
            entry = tk.Entry(form, textvariable=var, font=("Arial", 13), width=34, bg=LCD_BG, fg=TEXT,
                             insertbackground=TEXT, relief="flat")
            entry.grid(row=i, column=1, sticky="w", pady=4)
            count = tk.Label(form, text="", font=("Arial", 11), bg=BG, fg=MUTED, width=8, anchor="w")
            count.grid(row=i, column=2, sticky="w", padx=(8, 0))
            var.trace_add("write", lambda *a: self.update())
            entry.bind("<Return>", lambda e: self.save())
            self.vars[key], self.counts[key] = var, count
            if i == 0:
                self.first = entry
        side = tk.Frame(win, bg=BG)
        side.grid(row=1, column=1, rowspan=2, sticky="ne", padx=(20, 0))
        tk.Label(side, text="How the receipt will look:", font=("Arial", 12), bg=BG, fg=MUTED).pack(anchor="w")
        self.preview = tk.Label(side, text="", font=("Courier New", 10), bg="#f8fafc", fg="#111827",
                                justify="left", anchor="nw", padx=10, pady=8)
        self.preview.pack(anchor="w", pady=(4, 0))
        self.error = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=RED_HOVER, wraplength=560,
                              justify="left", anchor="w")
        self.error.grid(row=3, column=0, sticky="w", pady=(10, 0))
        buttons = tk.Frame(win, bg=BG)
        buttons.grid(row=4, column=0, columnspan=2, pady=(12, 0))
        _setup_button(buttons, "Save", self.save, GREEN, GREEN_HOVER, width=12).pack(side="left", padx=5)
        _setup_button(buttons, "Standard text", self.standard).pack(side="left", padx=5)
        _setup_button(buttons, "Cancel", self.cancel, width=12).pack(side="left", padx=5)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda e: self.cancel())
        self.update()
        self.first.focus_set()

    def values(self):
        """What was typed: no spaces at the ends, single spaces inside."""
        return {key: " ".join(var.get().split()) for key, var in self.vars.items()}

    def problem(self):
        for key, label in RECEIPT_FIELDS:
            why = store_line_problem(key, self.vars[key].get())
            if why:
                return why if key == "name" and why.startswith("Type") else f"{label}: {why}"
        return None

    def update(self):
        values = self.values()
        for key, _ in RECEIPT_FIELDS:
            longest = STORE_NAME_MAX_CHARS if key == "name" else RECEIPT_LINE_MAX_CHARS
            n = len(values[key])
            self.counts[key].config(text=f"{n} of {longest}", fg=RED_HOVER if n > longest else MUTED)
        chars = self.app.settings["printer"]["chars"]
        sample = {"products": [{"qty": 1, "name": "Item 1", "price": 2.49}], "total_amount": 2.49}
        self.preview.config(text="".join(fit_to_width(receipt_chunks(sample, values), chars)).rstrip("\n"))
        why = self.problem()
        self.error.config(text=why or "")
        return why

    def standard(self):
        for key, var in self.vars.items():
            var.set(DEFAULT_STORE[key])

    def save(self):
        if self.update():
            return
        s = json.loads(json.dumps(self.app.settings))
        s["store"].update(self.values())
        problem = save_settings(s)
        if problem:
            self.error.config(text=f"{SETTINGS_FILE} could not be written: {problem}")
            return
        self.app.settings = s
        self.app.show_store_name(s["store"]["name"])
        self.win.destroy()
        self.setup.refresh()
        self.setup.say("Saved. The name is at the top of the register, and the next receipt uses these lines.")

    def cancel(self):
        if self.win.winfo_exists():
            self.win.destroy()


class GreetingDialog(BackgroundSteps):
    """Change the two lines the customer display shows while the register is not in use
    (they take turns with the date and time)."""

    def __init__(self, setup):
        self.setup, self.app = setup, setup.app
        d = self.app.settings["display"]
        self.previewed = False
        win = self.win = tk.Toplevel(setup.win)
        win.title("Idle Greeting")
        win.configure(bg=BG, padx=24, pady=18)
        win.transient(setup.win)
        tk.Label(win, text="Idle greeting", font=("Arial", 20, "bold"), bg=BG, fg=TEXT).grid(
            row=0, column=0, columnspan=3, sticky="w")
        tk.Label(win, text="What the customer display shows while the register is not in use, taking turns "
                 "with the date and time.", font=("Arial", 12), bg=BG, fg=MUTED, wraplength=620,
                 justify="left").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 12))
        self.vars, self.counts = [], []
        for i, value in enumerate((d["greeting1"], d["greeting2"])):
            tk.Label(win, text=f"Line {i + 1}", font=("Arial", 13, "bold"), bg=BG, fg=TEXT).grid(
                row=2 + i, column=0, sticky="e", padx=(0, 10), pady=4)
            var = tk.StringVar(value=value)
            entry = tk.Entry(win, textvariable=var, font=("Courier New", 18, "bold"), width=GREETING_MAX_CHARS + 2,
                             bg=LCD_BG, fg=TEXT, insertbackground=TEXT, relief="flat")
            entry.grid(row=2 + i, column=1, sticky="w", pady=4)
            count = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=MUTED, width=16, anchor="w")
            count.grid(row=2 + i, column=2, sticky="w", padx=(10, 0))
            var.trace_add("write", lambda *a: self.update())
            entry.bind("<Return>", lambda e: self.save())
            self.vars.append(var)
            self.counts.append(count)
            if i == 0:
                self.first = entry
        tk.Label(win, text="How it will look:", font=("Arial", 12), bg=BG, fg=MUTED).grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(14, 2))
        self.preview = tk.Label(win, text="", font=("Courier New", 20, "bold"), bg="#0a0f0a", fg="#34d399",
                                justify="left", padx=14, pady=8)
        self.preview.grid(row=5, column=0, columnspan=3, sticky="w")
        self.error = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=RED_HOVER, wraplength=620,
                              justify="left", anchor="w")
        self.error.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
        buttons = tk.Frame(win, bg=BG)
        buttons.grid(row=7, column=0, columnspan=3, pady=(10, 0))
        _setup_button(buttons, "Save", self.save, GREEN, GREEN_HOVER, width=12).pack(side="left", padx=5)
        _setup_button(buttons, "Show on display", self.show, TEAL, TEAL_HOVER).pack(side="left", padx=5)
        _setup_button(buttons, "Standard greeting", self.standard).pack(side="left", padx=5)
        _setup_button(buttons, "Cancel", self.cancel, width=12).pack(side="left", padx=5)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda e: self.cancel())
        self.update()
        self.first.focus_set()

    def width(self):
        """Characters per line on this register's customer display, as saved (a setup window
        may be trying another width on the display right now)."""
        return self.app.settings["display"]["width"]

    def lines(self):
        return [v.get().strip() for v in self.vars]

    def problem(self):
        """What is wrong with the lines as typed, or None."""
        lines, width = self.lines(), self.width()
        if not any(lines):
            return "Type at least one line."
        for i, line in enumerate(lines, 1):
            why = greeting_problem(line)
            if why:
                return f"Line {i}: {why}."
            if len(line) > width:
                return (f"Line {i} has {len(line)} characters, but this customer display shows {width} "
                        "on a line. Make it shorter.")
        return None

    def update(self):
        lines, width = self.lines(), self.width()
        for line, count in zip(lines, self.counts):
            count.config(text=f"{len(line)} of {width}", fg=RED_HOVER if len(line) > width else MUTED)
        self.preview.config(text="\n".join("[" + line.center(width)[:width] + "]" for line in lines))
        why = self.problem()
        self.error.config(text=why or "", fg=RED_HOVER)
        return why

    def standard(self):
        for var, line in zip(self.vars, DEFAULT_GREETING):
            var.set(line)

    def show(self):
        """Try it on the customer display without saving."""
        if self.update():
            return
        if not self.app.settings["display"]["enabled"]:
            self.error.config(text="The customer display is switched off in Hardware Setup.", fg=RED_HOVER)
            return
        lines = self.lines()

        def shown(ok=True):
            if self.app.display.show_test(*lines):
                self.previewed = True
                self.error.config(text="It is on the customer display now. Press Save to keep it.", fg=GREEN)
            else:
                self.error.config(text=f"The customer display was not found on {self.app.display.where()}.",
                                  fg=RED_HOVER)
        if self.app.display.ser is None:        # reconnect first, on the display's lane
            self.error.config(text="Connecting to the customer display...", fg=MUTED)
            self.background_display(shown, channel="show")
        else:
            shown()

    def save(self):
        if self.update():
            return
        s = json.loads(json.dumps(self.app.settings))
        s["display"]["greeting1"], s["display"]["greeting2"] = self.lines()
        problem = save_settings(s)
        if problem:
            self.error.config(text=f"{SETTINGS_FILE} could not be written: {problem}", fg=RED_HOVER)
            return
        self.app.settings = s
        self.win.destroy()
        if self.previewed and self.app.display.keep_screen():
            self.app.display.restore_screen()        # a sale is in progress: its item comes back
        self.app.display.greeting_changed(self.lines_saved(s))
        self.setup.refresh()
        self.setup.say("Saved. The customer display shows the new greeting while the register is not in use.")

    @staticmethod
    def lines_saved(s):
        return (s["display"]["greeting1"], s["display"]["greeting2"])

    def cancel(self):
        if self.win.winfo_exists():
            self.win.destroy()
        if self.previewed:
            self.app.display.restore_screen()        # take the try off the display


class AutoSetupWizard(BackgroundSteps):
    """Finds each device in turn: the app tries a setting, and the person answers what
    they see (a display only receives data, so the app cannot see the result itself)."""

    def __init__(self, setup):
        self.setup, self.app = setup, setup.app
        self.original = json.loads(json.dumps(self.app.settings))
        self.new = json.loads(json.dumps(self.app.settings))
        d = self.new["display"]           # the printer a display plugged into the printer goes through
        self.display_printer = self.new["printer"]["name"] if d["enabled"] and d["kind"] == "printer" else None
        self.listeners = []
        self.listen_job = None
        self.scan_quiet_job = None
        win = self.win = tk.Toplevel(setup.win)
        win.title("Auto-detect & Test")
        win.configure(bg=BG, padx=26, pady=20)
        win.transient(setup.win)
        self.title = tk.Label(win, text="", font=("Arial", 18, "bold"), bg=BG, fg=TEXT, anchor="w")
        self.title.pack(fill="x")
        self.message = tk.Label(win, text="", font=("Arial", 13), bg=BG, fg=TEXT, wraplength=620,
                                justify="left", anchor="w")
        self.message.pack(fill="x", pady=(8, 10))
        self.extra = tk.Frame(win, bg=BG)
        self.extra.pack(fill="x")
        self.buttons = tk.Frame(win, bg=BG)
        self.buttons.pack(pady=(14, 0))
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        self.intro()

    # ----- helpers
    def step(self, title, message, buttons):
        """Show one question: buttons is a list of (text, command). An answer still awaited from
        a device for the step before is not used any more."""
        self.forget_background()
        self.title.config(text=title)
        self.message.config(text=message)
        for w in self.extra.winfo_children() + self.buttons.winfo_children():
            w.destroy()
        for i, (text, command) in enumerate(buttons):
            colour = (GREEN, GREEN_HOVER) if i == 0 else (KEY, KEY_HOVER)
            _setup_button(self.buttons, text, command, *colour, width=max(12, len(text) + 2)).pack(side="left", padx=4)

    def wait(self, title, message):
        """While a device is asked (on its lane): say so; the window keeps answering."""
        self.step(title, message, [("Cancel", self.cancel)])

    def cancel(self):
        """Close without saving: put back the devices as they were."""
        self.stop_listening()
        if self.win.winfo_exists():
            self.win.destroy()
        self.app.apply_settings(self.original)

    # ----- intro
    def intro(self):
        self.step("Auto-detect & Test",
                  "The app will look for the customer display, the receipt printer, the cash drawer and "
                  "the barcode scanner, one at a time. For each, it tries a setting and asks you what you "
                  "see. Nothing is saved until you press Save at the end.",
                  [("Start", self.display_start), ("Cancel", self.cancel)])

    # ----- display
    # The person chooses which kind of customer display the register has (only the kinds that
    # are there are offered: COM ports, extra screens, a receipt printer), then each try shows
    # TEST n and the person says what the display shows.
    def display_start(self):
        self.app.display.configure(enabled=False)       # let go of its port: every port is tested in turn
        self.display_count = 0           # tests shown so far: the n of TEST n
        self.display_try = None          # the display settings being tried
        own_scanner = getattr(self.app.serial_scanner, "port", None)    # the register's scanner holds that one
        dr = self.new["drawer"]         # a drawer on its own port may open on any byte: not tried
        drawer_port = dr["port"] if dr["enabled"] and dr["connection"] == "serial" else None
        self.wait("Customer display", "Looking for customer displays...")
        self.background(self.app.display.lane, self.display_scan, own_scanner, drawer_port, then=self.display_scanned)

    @classmethod
    def display_scan(cls, own_scanner, drawer_port):
        """On the display's lane (after it let go of its port): the COM ports that can be opened,
        those that cannot (and why), those another program holds, and Windows' printers."""
        ports, bad, busy = [], {}, []
        for port, description in list_serial_ports():
            if same_port(port, own_scanner) or same_port(port, drawer_port) or is_bluetooth_port(description):
                continue
            problem = cls.display_port_problem(port)
            if problem is None:
                ports.append(port)
            else:
                bad[port] = problem
                if any(w in problem.lower() for w in ("denied", "busy", "in use", "errno 13", "errno 16")):
                    busy.append(port)
        return ports, bad, busy, list_printers()

    def display_scanned(self, result, error):
        if error is not None:
            print(f"Looking for displays failed: {error}")
            result = ([], {}, [], [])
        self.display_ports, self.display_bad_ports, self.display_busy_ports, printers = result
        screens = list_screens(self.app.root)
        own = register_screen(self.app.root, screens)
        self.display_options = []
        if self.display_ports or self.display_busy_ports:
            self.display_options.append(("Pole display on a COM / USB port", self.display_pole_start))
        for number, s in enumerate(screens, 1):
            if number != own:
                self.display_options.append((f"Second screen: {describe_screen(number, s)}",
                                             lambda n=number: self.display_screen_test(n)))
        for name in self.display_printers(printers):
            self.display_options.append((f"Plugged into the printer {name}", lambda n=name: self.display_printer_test(n)))
        self.display_choose()

    def display_printers(self, printers):
        """The receipt printer a pole display may be plugged into: the one in the settings if Windows
        has it, otherwise the printers that look like receipt printers."""
        name = self.new["printer"]["name"]
        if name in printers:
            return [name]
        return [p for p in printers if any(h in p.lower() for h in RECEIPT_PRINTER_HINTS)][:3]

    def display_choose(self):
        if not self.display_options:
            self.step("Customer display",
                      "No customer display was found: no COM ports, no second screen and no receipt printer. "
                      "If the display connects by USB, plug it in and install its USB driver, then press "
                      "Search again.",
                      [("Search again", self.display_start), ("No customer display", self.display_none),
                       ("Skip", self.display_skip)])
            return
        if len(self.display_options) == 1 and self.display_options[0][1] == self.display_pole_start:
            self.display_pole_start()       # COM ports only: nothing to choose
            return
        self.display_ask("Customer display",
                         "Which customer display should show the register's items and totals?",
                         self.display_options, [("No customer display", self.display_none), ("Skip", self.display_skip)],
                         per_row=2)

    @staticmethod
    def display_port_problem(port):
        """None if the port can be opened, else why not."""
        try:
            if serial is None:
                raise RuntimeError("pyserial not installed. Run: pip install pyserial")
            serial.Serial(port, baudrate=DISPLAY_TRY_BAUDS[0], timeout=1).close()
            return None
        except Exception as e:
            return str(e) or e.__class__.__name__

    def display_ask(self, title, message, answers, exits, per_row=4):
        """A question with more buttons than fit in one row: the answers, then the ways out below."""
        self.step(title, message, [])
        rows = [answers[i:i + per_row] for i in range(0, len(answers), per_row)] + [exits]
        for i, row in enumerate(rows):
            frame = tk.Frame(self.buttons, bg=BG)
            frame.pack(pady=(0 if i == 0 else 4 if i < len(rows) - 1 else 12, 0))
            for j, (text, command) in enumerate(row):
                colour = (GREEN, GREEN_HOVER) if i == j == 0 else (KEY, KEY_HOVER)
                _setup_button(frame, text, command, *colour, width=max(12, len(text) + 2)).pack(side="left", padx=4)

    # --- a second screen
    def display_screen_test(self, number):
        self.display_try = {"kind": "screen", "screen": number}
        self.wait("Customer display", f"Testing screen {number}...")
        self.background_display(lambda ok: self.display_screen_tested(number, ok), probe=True,
                                kind="screen", screen=number, width=20, enabled=True)

    def display_screen_tested(self, number, ok):
        if not ok:
            self.step("Customer display", f"Screen {number} cannot be used: {self.app.display.last_error}.",
                      [("Back", self.display_choose), ("Skip", self.display_skip)])
            return
        self.display_count += 1
        n = self.display_count
        self.app.display.show_test(f"TEST {n}", "Example POS")
        self.step("Customer display",
                  f"Look at screen {number}. Does it show TEST {n} in large letters, with Example POS below it?",
                  [(f"Yes, it shows TEST {n}", lambda: self.display_done(20)), ("No", self.display_choose)])

    def display_printer_test(self, name):
        self.display_try = {"kind": "printer", "printer": name}
        self.wait("Customer display", f"Testing the display plugged into the printer {name}...")
        self.background_display(lambda ok: self.display_printer_tested(name, ok), probe=True,
                                kind="printer", printer=name, width=16, enabled=True)

    def display_printer_tested(self, name, ok):
        if not ok:
            self.step("Customer display", f"The printer {name} cannot be used: {self.app.display.last_error}.",
                      [("Back", self.display_choose), ("Skip", self.display_skip)])
            return
        self.display_count += 1
        n = self.display_count
        self.app.display.show_test(f"TEST {n}", "Example POS")
        self.step("Customer display",
                  f"The test was sent through the printer {name}. Does the display plugged into the printer "
                  f"show TEST {n}, with Example POS below it? (Nothing should print.)",
                  [(f"Yes, it shows TEST {n}", self.display_found), ("No", self.display_printer_failed)])

    def display_printer_failed(self):
        self.step("Customer display",
                  "Check that the display's cable is in the printer's display socket (often marked DISPLAY or "
                  "DM-D) and that the printer is switched on. Only Epson-type displays and printers can work "
                  "this way; a display with its own USB or COM cable is a pole display on a COM / USB port.",
                  [("Back", self.display_choose), ("Try again", lambda: self.display_printer_test(
                      self.display_try["printer"])), ("Skip", self.display_skip)])

    # --- a pole display on a COM / USB port
    # The answer to each try also rules out other tries: only strange symbols = the display is on
    # this port but at another speed; nothing at all with both the standard and the AEDEX test =
    # no CD5220 or Epson display listens there at that speed (those always show the standard
    # test's letters, in the wrong place at worst). The usual speed comes first.
    def display_pole_start(self):
        self.display_tries = [(port, baud, proto) for port in self.display_ports
                              for baud in DISPLAY_TRY_BAUDS for proto in DISPLAY_TRY_ORDER]
        self.display_seen = set()        # ports on which something sent by a test appeared
        self.display_readable = set()    # (port, speed) that showed letters: the speed is right
        self.display_garbled = set()     # (port, speed) that showed only strange symbols: wrong speed
        self.display_blank = {}          # (port, speed) -> command sets that showed nothing at all
        self.display_asked_speeds = False
        if self.display_busy_ports:
            busy = self.display_busy_ports
            self.step("Customer display",
                      f"{' and '.join(busy)} cannot be opened: another program is using "
                      f"{'it' if len(busy) == 1 else 'them'} ({self.display_bad_ports[busy[0]]}).\n\nIf the "
                      "customer display is plugged in there, close that program (for example a second copy of "
                      "this POS, or the display maker's own software), then press Try again.",
                      [("Try again", self.display_start)]
                      + ([("Test the other ports", self.display_next)] if self.display_ports else [])
                      + [("No customer display", self.display_none), ("Skip", self.display_skip)])
        else:
            self.display_next()

    def display_ruled_out(self, t):
        port, baud, proto = t
        blank = self.display_blank.get((port, baud), set())
        return (port in self.display_bad_ports or (port, baud) in self.display_garbled
                or (proto in ("cd5220", "epson") and {"plain", "aedex"} <= blank))

    def display_rank(self, t):
        port, baud, proto = t
        order = DISPLAY_TRY_ORDER
        if "plain" in self.display_blank.get((port, baud), ()):
            order = ("plain", "aedex", "cd5220", "epson")   # AEDEX displays ignore the standard test
        return ((port, baud) not in self.display_readable, port not in self.display_seen,
                DISPLAY_TRY_BAUDS.index(baud), self.display_ports.index(port), order.index(proto))

    def display_next(self):
        self.display_tries = sorted((t for t in self.display_tries if not self.display_ruled_out(t)),
                                    key=self.display_rank)
        if not self.display_tries:
            self.display_not_found()
            return
        port, baud, proto = self.display_tries[0]
        if baud != DISPLAY_TRY_BAUDS[0] and not self.display_seen and not self.display_asked_speeds:
            self.display_asked_speeds = True
            self.step("Customer display",
                      f"Nothing has appeared on the display in {self.display_count} tests at the usual speed "
                      f"({DISPLAY_TRY_BAUDS[0]} baud). Check that the display is switched on and its cable is "
                      f"plugged in.{self.display_port_notes()}\n\nThe other speeds can be tested too "
                      f"(at most {len(self.display_tries)} more tests).",
                      [("Test the other speeds", self.display_next), ("Try again", self.display_start),
                       ("No customer display", self.display_none), ("Skip", self.display_skip)])
            return
        self.display_tries.pop(0)
        self.wait("Customer display", f"Test {self.display_count + 1}: {port}, {baud} baud, "
                                      f"{DISPLAY_PROTOCOLS[proto]}...")
        self.background_display(lambda ok: self.display_tried(port, baud, proto, ok), probe=True,
                                kind="pole", port=port, baudrate=baud, protocol=proto, width=16, enabled=True)

    def display_tried(self, port, baud, proto, ok):
        if not ok:
            self.display_bad_ports[port] = self.app.display.last_error or "it could not be opened"
            self.display_next()                 # unplugged or taken since the start: skip all its tests
            return
        self.display_count += 1
        n = self.display_count
        self.display_try = {"kind": "pole", "port": port, "baudrate": baud, "protocol": proto}
        self.app.display.show_test(f"TEST {n}", "Example POS")
        self.display_ask("Customer display",
                         f"Test {n}: {port}, {baud} baud, {DISPLAY_PROTOCOLS[proto]}.\n\n"
                         f"Look at the customer display. Does it show TEST {n} clearly, with Example POS below it? "
                         f"If not, what does it show now?\n\n(At most {len(self.display_tries)} more tests.)",
                         [(f"Yes, it shows TEST {n}", self.display_found),
                          ("Other words or letters", lambda: self.display_answer("letters")),
                          ("Only strange symbols", lambda: self.display_answer("symbols")),
                          ("Blank, or no change", lambda: self.display_answer("blank"))],
                         [("No customer display", self.display_none), ("Skip", self.display_skip)])

    def display_answer(self, seen):
        t = self.display_try
        port, baud, proto = t["port"], t["baudrate"], t["protocol"]
        if seen == "letters":
            self.display_readable.add((port, baud))
            self.display_seen.add(port)
        elif seen == "symbols":
            self.display_garbled.add((port, baud))
            self.display_seen.add(port)
        else:
            self.display_blank.setdefault((port, baud), set()).add(proto)
        self.display_next()

    def display_port_notes(self):
        notes = [f"{port}: {why}" for port, why in self.display_bad_ports.items()]
        return ("\n\nThese ports could not be tested:\n" + "\n".join(notes)) if notes else ""

    def display_not_found(self):
        self.step("Customer display",
                  "None of the tests showed TEST on the display. Check its cable and power, and that its USB "
                  "driver is installed. Switch the display off and on again (that also clears anything a "
                  "test at the wrong speed left on it), then press Try again. You can also set it by hand in "
                  f"Advanced Setup.{self.display_port_notes()}",
                  [("Try again", self.display_start), ("No customer display", self.display_none),
                   ("Skip", self.display_skip)])

    # --- found: how many characters fit, then on to the printer
    def display_found(self):
        self.background_display(self.display_ask_width, probe=True, width=20)

    def display_ask_width(self, ok=True):
        self.app.display.show_test("12345678901234567890", "Example POS", centered=False)
        self.step("Customer display",
                  "How many characters fit on a line? Does the top line show all 20 digits "
                  "(12345678901234567890), with Example POS on the bottom line?",
                  [("Yes, all 20", lambda: self.display_done(20)), ("No", lambda: self.display_done(16))])

    def display_done(self, width):
        t = self.display_try
        self.new["display"].update(enabled=True, width=width, **{k: v for k, v in t.items() if k != "printer"})
        if t["kind"] != "pole":
            self.new["display"]["port"] = ""        # no COM port is taken by the display (the drawer may use it)
        self.display_printer = t["printer"] if t["kind"] == "printer" else None
        if t["kind"] == "printer":
            self.new["printer"].update(enabled=True, name=t["printer"])     # the display is plugged into it
        self.display_settle(lambda: (self.app.display.show_test("DISPLAY OK", "Example POS"), self.printer_start()))

    def display_settle(self, then):
        """Put the display back to the settings chosen so far (a try may have left it elsewhere),
        then go on."""
        d = self.new["display"]
        self.wait("Customer display", "Setting up the customer display...")
        self.background_display(lambda ok: then(), kind=d["kind"], port=d["port"], baudrate=d["baudrate"],
                                protocol=d["protocol"], width=d["width"], enabled=d["enabled"], screen=d["screen"],
                                printer=self.new["printer"]["name"])

    def display_none(self):
        self.new["display"]["enabled"] = False
        self.app.display.configure(enabled=False)
        self.printer_start()

    def display_skip(self):
        self.display_settle(self.printer_start)

    def printer_start(self):
        self.wait("Receipt printer", "Looking for printers...")
        self.background(self.app.ports_lane, list_printers, then=self.printer_listed)

    def printer_listed(self, found, error):
        found = found if error is None else []
        # PDF, XPS, OneNote and Fax make files, not paper: testing them would only open a "Save as" window
        self.printers = [name for name in found if not is_paperless_printer(name)]
        if not self.printers:
            where = "" if win32print is not None else " (printers can only be listed on Windows)"
            if found:
                where = f": Windows only has printers that make files ({', '.join(found)})"
            self.step("Receipt printer",
                      f"No paper printers were found{where}. Install the printer's Windows driver, then press "
                      "Search again.",
                      [("Search again", self.printer_start), ("No receipt printer", self.printer_none),
                       ("Skip", self.drawer_start)])
            return
        self.step("Receipt printer", "How wide is the receipt paper?",
                  [("80 mm (3 1/8 in)", lambda: self.printer_paper(80)),
                   ("58 mm (2 1/4 in)", lambda: self.printer_paper(58))])

    def printer_paper(self, paper):
        self.new["printer"].update(paper=paper, chars=PAPER_WIDTHS[paper])
        self.printer_tries = [(name, mode) for name in self.printers for mode in ("receipt", "text")]
        self.printer_index = -1
        self.printer_unready = set()        # printers Windows says are offline / out of paper: not tried again
        self.printer_next()

    def printer_next(self):
        self.printer_index += 1
        while (self.printer_index < len(self.printer_tries)
               and self.printer_tries[self.printer_index][0] in self.printer_unready):
            self.printer_index += 1
        if self.printer_index >= len(self.printer_tries):
            self.step("Receipt printer",
                      "No test slip came out right. Check that the printer is on, has paper, and that its "
                      "Windows driver works (Windows test page). You can also choose it in Advanced Setup.",
                      [("Try again", self.printer_start), ("No receipt printer", self.printer_none),
                       ("Skip", self.drawer_start)])
            return
        # each printer starts again at the full paper width
        self.new["printer"]["chars"] = PAPER_WIDTHS[self.new["printer"]["paper"]]
        self.printer_print()

    def printer_print(self):
        name, mode = self.printer_tries[self.printer_index]
        chars = self.new["printer"]["chars"]
        how = "receipt printer commands" if mode == "receipt" else "normal Windows printing"

        def job():          # on the printer's lane: the slip, and if it failed whether Windows calls it not ready
            try:
                print_test_slip(name, mode, chars)
                return None
            except Exception as e:
                return e, bool(printer_problem(name))
        self.wait("Receipt printer", f"Sending a test slip to {name} using {how}...")
        self.background(self.app.printer_lane, job,
                        then=lambda r, e: self.printer_printed(name, how, chars, r if e is None else (e, False)))

    def printer_printed(self, name, how, chars, failed):
        if failed is not None:
            error, unready = failed
            if unready:
                self.printer_unready.add(name)
            self.step("Receipt printer", f"{name} with {how}: could not print.\n\n{error}",
                      [("Next", self.printer_next), ("Skip", self.drawer_start)])
            return
        self.step("Receipt printer",
                  f"A test slip was sent to {name} using {how}.\n\nDid it come out readable, with the line of "
                  f"{chars} numbers on ONE line?",
                  [("Yes", self.printer_found), ("Numbers did not fit on one line", self.printer_narrower),
                   ("No / nothing / garbled", self.printer_next), ("No receipt printer", self.printer_none)])

    def printer_narrower(self):
        """The ruler was too long for the paper: try the next common line length down."""
        chars = self.new["printer"]["chars"]
        self.new["printer"]["chars"] = next((c for c in LINE_LENGTHS if c < chars), 16)
        self.printer_print()

    def printer_found(self):
        name, mode = self.printer_tries[self.printer_index]
        self.new["printer"].update(enabled=True, name=name, mode=mode)
        self.drawer_start()

    def printer_none(self):
        self.new["printer"]["enabled"] = False
        self.drawer_start()

    # ----- cash drawer
    def drawer_start(self):
        pr = self.new["printer"]
        options = [("It plugs into the computer", self.drawer_serial_start)]
        if pr["enabled"] and pr["mode"] == "receipt":
            options.insert(0, ("It plugs into the printer", self.drawer_printer_start))
            note = ""
        elif pr["enabled"]:
            options.insert(0, ("It plugs into the printer", self.drawer_via_driver))
            note = ("\n\n(This printer uses normal Windows printing, so a drawer plugged into it is opened "
                    "by the printer's own Windows driver settings, not by the app.)")
        else:
            options.insert(0, ("It plugs into the printer", self.drawer_no_printer))
            note = ""
        options += [("No cash drawer", self.drawer_none)]
        self.step("Cash drawer", "Where is the cash drawer's cable plugged in?" + note, options)

    def drawer_printer_start(self):
        self.drawer_pins = list(DRAWER_PINS)
        self.drawer_try_pin()

    def drawer_try_pin(self):
        if not self.drawer_pins:
            self.step("Cash drawer",
                      "The drawer did not open on either pin. Check its cable is in the printer's DK "
                      "(drawer) socket and that the drawer is not locked.",
                      [("Try again", self.drawer_printer_start), ("No cash drawer", self.drawer_none),
                       ("Skip", self.scanner_start)])
            return
        pin = self.drawer_pins[0]
        self.wait("Cash drawer", f"Telling the printer to open the drawer (pin {pin})...")
        self.background(self.app.printer_lane, open_cash_drawer, self.new["printer"]["name"], pin,
                        time.monotonic() + DRAWER_MAX_WAIT_S, then=lambda r, e: self.drawer_pin_tried(pin, e))

    def drawer_pin_tried(self, pin, error):
        if error is not None:
            self.step("Cash drawer", f"The printer could not be told to open the drawer: "
                      f"{self.app.drawer_reason(error)}\n\n"
                      "Check that the printer is on and connected, then press Try again.",
                      [("Try again", self.drawer_try_pin), ("Skip", self.scanner_start),
                       ("No cash drawer", self.drawer_none)])
            return
        self.step("Cash drawer", f"The printer was told to open the drawer (pin {pin}). Did the drawer open?",
                  [("Yes, it opened", lambda: self.drawer_found_printer(pin)), ("No", self.drawer_next_pin)])

    def drawer_next_pin(self):
        self.drawer_pins.pop(0)
        self.drawer_try_pin()

    def drawer_found_printer(self, pin):
        self.new["drawer"].update(enabled=True, connection="printer", pin=pin)
        self.scanner_start()

    def drawer_via_driver(self):
        # Kept as "plugged into the printer": the app sends nothing, the printer's driver opens it
        self.new["drawer"].update(enabled=True, connection="printer")
        self.step("Cash drawer",
                  f"{self.new['printer']['name']} is printed to through its Windows driver, so the app cannot "
                  "open the drawer itself. In Windows, open the printer's Printing preferences and turn on its "
                  "cash drawer option (for example \"open drawer at the end of each document\"): the drawer "
                  "then opens with every receipt.",
                  [("Next", self.scanner_start)])

    def drawer_no_printer(self):
        self.step("Cash drawer",
                  "No receipt printer is set up, so a drawer plugged into a printer cannot be opened. Set up "
                  "the printer first (run Auto-detect & Test again, or use Advanced Setup).",
                  [("Skip", self.scanner_start), ("No cash drawer", self.drawer_none)])

    def drawer_serial_start(self):
        nd, sc = self.new["display"], self.new["scanner"]
        used = {}
        if nd["enabled"] and nd["port"]:
            used[nd["port"].upper()] = "the customer display"
        if sc["mode"] == "serial" and sc["port"]:
            used.setdefault(sc["port"].upper(), "the barcode scanner")
        self.wait("Cash drawer", "Looking for COM ports...")
        listed = lambda result, error: self.drawer_ports_listed(used, result if error is None else [])
        # The display tries may have left the display on a port that is not (or no longer) the
        # display's: put it back where the new settings say first, so the drawer's port is free.
        if self.app.display.ser is not None and not (nd["enabled"] and same_port(self.app.display.port, nd["port"])):
            self.background_display(lambda ok: self.background(self.app.ports_lane, list_serial_ports, then=listed),
                                    port=nd["port"], baudrate=nd["baudrate"], protocol=nd["protocol"],
                                    width=nd["width"], enabled=nd["enabled"])
        else:
            self.background(self.app.ports_lane, list_serial_ports, then=listed)

    def drawer_ports_listed(self, used, ports):
        found = [p for p, description in ports if not is_bluetooth_port(description)]
        self.drawer_skipped = [(p, used[p.upper()]) for p in found if p.upper() in used]
        ports = [p for p in found if p.upper() not in used]
        self.drawer_tries = [(port, baud) for baud in (9600, 19200) for port in ports]
        self.drawer_unopened = {}           # port -> why it could not be opened
        self.drawer_index = -1
        self.drawer_serial_next()

    def drawer_serial_next(self):
        self.drawer_index += 1
        if self.drawer_index >= len(self.drawer_tries):
            self.drawer_serial_failed()
            return
        port, baud = self.drawer_tries[self.drawer_index]
        if port in self.drawer_unopened:
            self.drawer_serial_next()           # already found it cannot be opened
            return
        self.wait("Cash drawer", f"Sending the open code to {port} ({baud} baud)...")
        self.background(self.app.drawer_lane, open_serial_drawer, port, baud, "7",
                        time.monotonic() + DRAWER_MAX_WAIT_S, then=lambda r, e: self.drawer_serial_tried(port, baud, e))

    def drawer_serial_tried(self, port, baud, error):
        if error is not None:
            self.drawer_unopened[port] = (self.app.drawer_reason(error) if isinstance(error, LaneTooLate)
                                          else str(error.__cause__ or error))     # port in use or not there
            self.drawer_serial_next()
            return
        self.step("Cash drawer", f"The open code was sent to {port} ({baud} baud). Did the drawer open?",
                  [("Yes, it opened", self.drawer_found_serial), ("No", self.drawer_serial_next)])

    def drawer_serial_failed(self):
        if not self.drawer_tries and not self.drawer_skipped:
            text = ("No COM ports were found. Plug in the drawer's USB cable and install its USB driver "
                    "(often Prolific PL2303, FTDI or CH340), then press Try again.")
        else:
            text = ("The drawer did not open on any COM port with the usual open code (7). If its manual "
                    "gives another code, enter it in Advanced Setup.")
        notes = [f"{port} could not be opened: {why}" for port, why in self.drawer_unopened.items()]
        if notes:
            notes.append("If the drawer is on one of these ports, close the program that is using it "
                         "(or plug the drawer in again), then press Try again.")
        notes += [f"{port} was not tried: Hardware Setup has {who} on it. If it is really the drawer's "
                  "port, set the drawer up in Advanced Setup." for port, who in self.drawer_skipped]
        self.step("Cash drawer", text + ("\n\n" + "\n".join(notes) if notes else ""),
                  [("Try again", self.drawer_serial_start), ("No cash drawer", self.drawer_none),
                   ("Skip", self.scanner_start)])

    def drawer_found_serial(self):
        port, baud = self.drawer_tries[self.drawer_index]
        self.new["drawer"].update(enabled=True, connection="serial", port=port, baudrate=baud, code="7")
        self.scanner_start()

    def drawer_none(self):
        self.new["drawer"]["enabled"] = False
        self.scanner_start()

    # ----- scanner
    def scanner_start(self):
        self.step("Barcode scanner",
                  "Scan any barcode now.\n\nA scanner that types like a keyboard fills in the box below; "
                  "one that uses a COM port is listened to at the same time.",
                  [("No scanner", self.scanner_none), ("Skip", self.finish)])
        self.scan_box = tk.Entry(self.extra, font=("Arial", 18), bg=LCD_BG, fg=TEXT, insertbackground=TEXT,
                                 relief="flat", highlightthickness=2, highlightbackground=KEY, highlightcolor=GREEN)
        self.scan_box.pack(fill="x", ipady=6)
        self.scan_box.bind("<Return>", lambda e: self.scanner_keyboard_done())
        self.scan_box.bind("<KP_Enter>", lambda e: self.scanner_keyboard_done())
        self.scan_box.bind("<Tab>", lambda e: self.scanner_keyboard_done() or "break")    # Tab suffix
        self.scan_box.bind("<KeyPress>", self.scanner_key)
        self.scan_key_times = []
        self.scan_box.focus_set()
        self.stop_listening()
        d = self.new["display"]     # a display test left running (Skip) must not keep a scanner's port busy
        used = {d["port"]} if d["enabled"] else set()
        if self.new["drawer"]["enabled"] and self.new["drawer"]["connection"] == "serial":
            used.add(self.new["drawer"]["port"])
        self.app.pause_serial_scanner()         # free its port so it can be listened to here

        def listen(ports, error):
            for port, _ in (ports if error is None else []):
                if any(same_port(port, u) for u in used):
                    continue
                listener = SerialScanner(port, self.new["scanner"]["baudrate"])
                listener.begin()            # opened in its own thread (a Bluetooth port can take seconds)
                self.listeners.append(listener)
            self.listen_job = self.win.after(100, self.scanner_poll)

        def list_ports(ok=None):        # Windows' COM ports, asked on its lane
            self.background(self.app.ports_lane, list_serial_ports, then=listen)
        if (self.app.display.port, self.app.display.enabled) != (d["port"], d["enabled"]):
            self.background_display(list_ports, port=d["port"], baudrate=d["baudrate"], protocol=d["protocol"],
                                    width=d["width"], enabled=d["enabled"])
        else:
            list_ports()

    def scanner_poll(self):
        self.listen_job = None
        for listener in list(self.listeners):
            if not listener.opened.is_set():
                continue                # Windows is still opening that port
            if listener.ser is None and not listener.running:
                self.listeners.remove(listener)     # could not be opened: not a scanner here
                continue
            try:
                code = listener.codes.get_nowait()
            except queue.Empty:
                code = ""
            if len(code) >= SCAN_MIN_DIGITS:
                self.new["scanner"].update(mode="serial", port=listener.port, baudrate=listener.baudrate)
                self.stop_listening()
                self.step("Barcode scanner", f"Read {code} from the scanner on {listener.port} "
                          f"({listener.baudrate} baud).", [("Next", self.finish)])
                return
            if listener.noise:
                self.scanner_next_speed(listener)
        if self.win.winfo_exists():
            self.listen_job = self.win.after(100, self.scanner_poll)

    def scanner_next_speed(self, listener):
        """Unreadable data on a port: an RS-232 scanner set to another speed. Listen there at
        the next speed and ask for another scan. (USB scanners work at any speed.)"""
        tries = SCANNER_BAUD_TRIES
        speed = tries[(tries.index(listener.baudrate) + 1) % len(tries)] if listener.baudrate in tries else tries[0]
        listener.stop()
        index = self.listeners.index(listener)
        again = SerialScanner(listener.port, speed)
        again.begin()
        self.listeners[index] = again
        self.message.config(text=f"Something arrived on {listener.port}, but it could not be read at "
                                 f"{listener.baudrate} baud. Now listening at {speed} baud: scan the barcode again.")

    def scanner_key(self, event):
        """Times the digits typed into the box: a scanner that sends no Enter or Tab after the
        barcode is recognised by its speed, once it has been quiet for a moment."""
        if not (event.char and event.char.isdigit()):
            return
        self.scan_key_times.append(time.monotonic())
        if self.scan_quiet_job is not None:
            self.win.after_cancel(self.scan_quiet_job)
        self.scan_quiet_job = self.win.after(SCAN_IDLE_MS, self.scanner_keyboard_quiet)

    def scanner_keyboard_quiet(self):
        self.scan_quiet_job = None
        if looks_scanned(self.scan_key_times):
            self.scanner_keyboard_done()        # typed at scanner speed, then quiet: a whole barcode

    def scanner_keyboard_done(self):
        if self.scan_quiet_job is not None:
            self.win.after_cancel(self.scan_quiet_job)
            self.scan_quiet_job = None
        code = normalize_barcode(self.scan_box.get())
        if len(code) < SCAN_MIN_DIGITS:
            self.scan_box.delete(0, "end")
            self.scan_key_times = []
            return
        if not looks_scanned(self.scan_key_times):
            # typed by hand, or a scanner slower than the register takes as a scan
            self.scan_box.delete(0, "end")
            self.scan_key_times = []
            self.message.config(text="Those digits came in more slowly than the register takes as a scan "
                                     "(typing them does not count). Scan the barcode again with the scanner. "
                                     "If this keeps happening, set the scanner to a faster speed.")
            return
        self.new["scanner"].update(mode="keyboard")
        self.stop_listening()
        self.step("Barcode scanner", f"Read {code}: the scanner types like a keyboard. Nothing else to set up.",
                  [("Next", self.finish)])

    def scanner_none(self):
        self.new["scanner"].update(mode="keyboard")
        self.stop_listening()
        self.finish()

    def stop_listening(self):
        self.forget_background()        # COM ports still being listed for the scanner step: not used
        if self.scan_quiet_job is not None:
            try:
                self.win.after_cancel(self.scan_quiet_job)
            except tk.TclError:
                pass
            self.scan_quiet_job = None
        if self.listen_job is not None:
            try:
                self.win.after_cancel(self.listen_job)
            except tk.TclError:
                pass
            self.listen_job = None
        for listener in self.listeners:
            listener.stop()
        self.listeners = []

    # ----- finish
    def finish(self):
        self.stop_listening()
        n = self.new
        self.step("Save these settings?",
                  f"Customer display: {describe_display(n['display'], n['printer']['name'])}\n"
                  f"Receipt printer: {describe_printer(n['printer'])}\n"
                  f"Cash drawer: {describe_drawer(n)}\n"
                  f"Barcode scanner: {describe_scanner(n['scanner'])}",
                  [("Save", self.save), ("Cancel", self.cancel)])

    def display_printer_mismatch(self):
        """The display is plugged into one receipt printer, but another one (or none) was chosen
        as the receipt printer: the display would send its screens to the wrong printer."""
        d, pr = self.new["display"], self.new["printer"]
        if not (d["enabled"] and d["kind"] == "printer" and self.display_printer):
            return False
        return not pr["enabled"] or pr["name"].strip().lower() != self.display_printer.strip().lower()

    def use_display_printer(self):
        """The display's printer becomes the receipt printer: with its saved settings if it was
        the receipt printer before, else receipt-printer commands on the paper chosen; and the
        cash drawer step is asked again (the answer was about the other printer)."""
        before = self.original["printer"]
        if before["name"].strip().lower() == self.display_printer.strip().lower():
            printer = dict(before)
        else:
            printer = dict(self.new["printer"], mode="receipt")
        printer.update(enabled=True, name=self.display_printer)
        self.new["printer"] = printer
        if self.new["drawer"]["enabled"] and self.new["drawer"]["connection"] == "printer":
            self.drawer_start()
        else:
            self.finish()

    def save(self):
        if self.display_printer_mismatch():
            pr = self.new["printer"]
            chosen = f"'{pr['name']}' was chosen as the receipt printer" if pr["enabled"] else "no receipt printer was chosen"
            self.step("Customer display and printer do not match",
                      f"The customer display is plugged into the printer '{self.display_printer}', but {chosen}. "
                      "The display can only show the register's items through the receipt printer it is plugged into.",
                      [(f"Use '{self.display_printer}' as the receipt printer", self.use_display_printer),
                       ("Cancel", self.cancel)])
            return
        self.new = keep_store_text(self.new, self.app.settings)    # saved meanwhile in Store & receipt / Idle greeting
        problem = save_settings(self.new)
        if problem:
            self.step("Not saved", f"{SETTINGS_FILE} could not be written: {problem}",
                      [("Try again", self.save), ("Cancel", self.cancel)])
            return
        self.win.destroy()
        self.setup.settings_saved(json.loads(json.dumps(self.new)), source=self)


class AdvancedSetupDialog(BackgroundSteps):
    """Every hardware setting by hand, with a Test button for each device."""

    def __init__(self, setup):
        self.setup, self.app = setup, setup.app
        self.original = json.loads(json.dumps(self.app.settings))
        s = self.app.settings
        win = self.win = tk.Toplevel(setup.win)
        win.title("Advanced Setup")
        win.configure(bg=BG, padx=12, pady=12)
        win.transient(setup.win)
        ports, printers = [], []        # Windows' lists are asked on a lane: they fill in below
        self.port_boxes = []
        self.screens = list_screens(self.app.root)
        screen_names = [describe_screen(i, sc) for i, sc in enumerate(self.screens, 1)]
        self.v = {}
        row = [0]
        # Two columns side by side (display and printer | drawer and scanner), so the form fits
        # a 768-pixel-high register screen.
        cols = tk.Frame(win, bg=BG)
        cols.grid(row=0, column=0, sticky="nw")
        host = [tk.Frame(cols, bg=BG)]
        host[0].grid(row=0, column=0, sticky="nw", padx=(0, 16))

        def next_column():
            host[0] = tk.Frame(cols, bg=BG)
            host[0].grid(row=0, column=1, sticky="nw")
            row[0] = 0

        def heading(text):
            tk.Label(host[0], text=text, font=("Arial", 14, "bold"), bg=BG, fg=TEXT).grid(
                row=row[0], column=0, columnspan=3, sticky="w", pady=(8, 2))
            row[0] += 1

        def field(key, label, value, choices=None, editable=False, unit=""):
            tk.Label(host[0], text=label, font=("Arial", 12), bg=BG, fg=TEXT).grid(row=row[0], column=0, sticky="e", padx=(0, 10), pady=3)
            var = tk.StringVar(value=str(value))
            if choices is not None:
                box = ttk.Combobox(host[0], textvariable=var, values=list(choices), font=("Arial", 12), width=22,
                                   state="normal" if editable else "readonly")
            else:
                box = tk.Entry(host[0], textvariable=var, font=("Arial", 12), width=24, bg=LCD_BG, fg=TEXT,
                               insertbackground=TEXT, relief="flat")
            box.grid(row=row[0], column=1, sticky="w", pady=3)
            if unit:
                tk.Label(host[0], text=unit, font=("Arial", 12, "bold"), bg=BG, fg=GREEN).grid(row=row[0], column=2, sticky="w", padx=(8, 0))
            self.v[key] = var
            row[0] += 1
            return box

        def check(key, label, value):
            var = tk.BooleanVar(value=value)
            tk.Checkbutton(host[0], text=label, variable=var, font=("Arial", 12), bg=BG, fg=TEXT, selectcolor=KEY,
                           activebackground=BG, activeforeground=TEXT).grid(row=row[0], column=1, sticky="w")
            self.v[key] = var
            row[0] += 1

        def test_button(text, command):
            _setup_button(host[0], text, command, TEAL, TEAL_HOVER, width=12).grid(row=row[0] - 1, column=3, padx=(8, 0))

        d, pr, dr, sc = s["display"], s["printer"], s["drawer"], s["scanner"]
        heading("Customer display")
        check("display.enabled", "A customer display is connected", d["enabled"])
        field("display.kind", "Kind", DISPLAY_KINDS[d["kind"]], DISPLAY_KINDS.values())
        self.port_boxes.append(field("display.port", "Port (pole display)", d["port"], ports, editable=True))
        field("display.baudrate", "Speed", d["baudrate"], BAUD_RATES, unit="baud")
        field("display.protocol", "Command set", DISPLAY_PROTOCOLS[d["protocol"]], DISPLAY_PROTOCOLS.values())
        field("display.width", "Line length", d["width"], DISPLAY_WIDTHS, unit="characters")
        test_button("Test display", self.test_display)
        current = (screen_names[d["screen"] - 1] if d["screen"] <= len(screen_names)
                   else f"Screen {d['screen']} (not connected now)")
        field("display.screen", "Second screen", current, screen_names)
        heading("Receipt printer")
        check("printer.enabled", "A receipt printer is connected", pr["enabled"])
        self.printer_box = field("printer.name", "Printer", pr["name"], printers, editable=True)
        field("printer.mode", "Printing", PRINTER_MODES[pr["mode"]], PRINTER_MODES.values())
        paper = field("printer.paper", "Paper width", pr["paper"], PAPER_WIDTHS, unit="mm")
        field("printer.chars", "Characters per line", pr["chars"], unit="characters")
        paper.bind("<<ComboboxSelected>>", lambda e: self.v["printer.chars"].set(str(PAPER_WIDTHS[int(self.v["printer.paper"].get())])))
        test_button("Print test slip", self.test_printer)
        next_column()
        heading("Cash drawer")
        check("drawer.enabled", "A cash drawer is connected", dr["enabled"])
        field("drawer.connection", "Plugged into", DRAWER_CONNECTIONS[dr["connection"]], DRAWER_CONNECTIONS.values())
        field("drawer.pin", "Printer drawer pin", dr["pin"], DRAWER_PINS)
        self.port_boxes.append(field("drawer.port", "Own port", dr["port"], ports, editable=True))
        field("drawer.baudrate", "Own port speed", dr["baudrate"], BAUD_RATES, unit="baud")
        field("drawer.code", "Open code", dr["code"], unit="(e.g. 7)")
        test_button("Open drawer", self.test_drawer)
        heading("Barcode scanner")
        field("scanner.mode", "Scanner", SCANNER_MODES[sc["mode"]], SCANNER_MODES.values())
        self.port_boxes.append(field("scanner.port", "Port", sc["port"], ports, editable=True))
        field("scanner.baudrate", "Speed", sc["baudrate"], BAUD_RATES, unit="baud")
        self.error = tk.Label(win, text="", font=("Arial", 12), bg=BG, fg=RED_HOVER, wraplength=1100, justify="left")
        self.error.grid(row=1, column=0, sticky="w", pady=(10, 0))
        buttons = tk.Frame(win, bg=BG)
        buttons.grid(row=2, column=0, pady=(8, 0))
        _setup_button(buttons, "Save", self.save, GREEN, GREEN_HOVER).pack(side="left", padx=5)
        _setup_button(buttons, "Cancel", self.cancel).pack(side="left", padx=5)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        self.background(self.app.ports_lane, lambda: ([p for p, _ in list_serial_ports()], list_printers()),
                        then=self.lists_answered, channel="lists")

    def lists_answered(self, result, error):
        """Windows' COM ports and printers, for the drop-down lists."""
        if error is not None:
            return
        ports, printers = result
        self.known_printers = printers
        for box in self.port_boxes:
            box.configure(values=ports)
        self.printer_box.configure(values=printers)

    def printer_spelling(self, name):
        """The printer's name as Windows spells it, from the list already asked for (asking Windows
        again here would make the window wait; printing corrects the spelling itself anyway)."""
        name = name.strip()
        return next((p for p in getattr(self, "known_printers", []) if p.lower() == name.lower()), name)

    def read(self):
        """The form as settings, or raises ValueError with what is wrong."""
        g = lambda k: self.v[k].get()
        key_of = lambda table, text: next(k for k, v in table.items() if v == text)
        s = keep_store_text(default_settings(), self.app.settings)   # not on this form: keep them
        try:
            s["display"].update(enabled=bool(g("display.enabled")), port=normal_port(g("display.port")),
                                baudrate=int(g("display.baudrate")), protocol=key_of(DISPLAY_PROTOCOLS, g("display.protocol")),
                                width=int(g("display.width")), kind=key_of(DISPLAY_KINDS, g("display.kind")),
                                screen=int(g("display.screen").split(":")[0].split()[1]))
            s["printer"].update(enabled=bool(g("printer.enabled")), name=self.printer_spelling(g("printer.name")),
                                mode=key_of(PRINTER_MODES, g("printer.mode")), paper=int(g("printer.paper")),
                                chars=int(g("printer.chars")))
            s["drawer"].update(enabled=bool(g("drawer.enabled")), connection=key_of(DRAWER_CONNECTIONS, g("drawer.connection")),
                               pin=int(g("drawer.pin")), port=normal_port(g("drawer.port")),
                               baudrate=int(g("drawer.baudrate")), code=g("drawer.code").strip())
            s["scanner"].update(mode=key_of(SCANNER_MODES, g("scanner.mode")), port=normal_port(g("scanner.port")),
                                baudrate=int(g("scanner.baudrate")))
        except (ValueError, StopIteration, IndexError):
            raise ValueError("A number is not valid: speeds, pins, line lengths and characters per line must be numbers.")
        problems = []
        dk = s["display"]["kind"] if s["display"]["enabled"] else None
        if dk == "pole" and not s["display"]["port"]:
            problems.append("Choose the display's port.")
        if dk == "screen":
            if s["display"]["screen"] > len(self.screens):
                problems.append(f"Screen {s['display']['screen']} is not connected.")
            elif s["display"]["screen"] == register_screen(self.app.root, self.screens):
                problems.append(f"Screen {s['display']['screen']} is the screen the register is on: choose "
                                "another screen for the customer.")
        if dk in ("screen", "printer"):
            s["display"]["port"] = ""               # no COM port is taken by the display
        if dk == "printer" and not (s["printer"]["enabled"] and s["printer"]["name"]):
            problems.append("A display plugged into the receipt printer needs the receipt printer set up below.")
        if s["printer"]["enabled"] and not s["printer"]["name"]:
            problems.append("Choose the printer.")
        if not 16 <= s["printer"]["chars"] <= 80:
            problems.append("Characters per line must be between 16 and 80.")
        if s["drawer"]["enabled"] and s["drawer"]["connection"] == "serial":
            if not s["drawer"]["port"]:
                problems.append("Choose the cash drawer's port.")
            if parse_drawer_code(s["drawer"]["code"]) is None:
                problems.append("The drawer's open code must be numbers 0-255 separated by commas (e.g. 7).")
        if s["scanner"]["mode"] == "serial" and not s["scanner"]["port"]:
            problems.append("Choose the scanner's port.")
        used = []
        if dk == "pole":
            used.append(("display", s["display"]["port"]))
        if s["drawer"]["enabled"] and s["drawer"]["connection"] == "serial":
            used.append(("cash drawer", s["drawer"]["port"]))
        if s["scanner"]["mode"] == "serial":
            used.append(("scanner", s["scanner"]["port"]))
        seen = {}
        for name, port in used:
            if port and port.upper() in seen:
                problems.append(f"The {seen[port.upper()]} and the {name} cannot share {port}.")
            seen[port.upper()] = name
        if problems:
            raise ValueError("\n".join(problems))
        return s

    def _form_or_error(self):
        try:
            s = self.read()
            self.error.config(text="")
            return s
        except ValueError as e:
            self.error.config(text=str(e), fg=RED_HOVER)
            return None

    def test_display(self):
        s = self._form_or_error()
        if s is None:
            return
        d = s["display"]
        if not d["enabled"]:
            self.error.config(text="Tick 'A customer display is connected' first.", fg=RED_HOVER)
            return
        self.error.config(text="Testing the customer display...", fg=MUTED)

        def tested(ok):
            if ok:
                self.app.display.show_test("EXAMPLE POS TEST", "DISPLAY OK")
                self.error.config(text="Look at the display: it should show EXAMPLE POS TEST / DISPLAY OK.", fg=GREEN)
            else:
                self.error.config(text=f"Not found on {self.app.display.where()}: {self.app.display.last_error}",
                                  fg=RED_HOVER)
        self.background_display(tested, channel="test", probe=True, kind=d["kind"], port=d["port"],
                                baudrate=d["baudrate"], protocol=d["protocol"], width=d["width"], screen=d["screen"],
                                printer=s["printer"]["name"], enabled=True)

    def test_printer(self):
        s = self._form_or_error()
        if s is None:
            return
        pr = s["printer"]
        self.error.config(text=f"Sending a test slip to {pr['name']}...", fg=MUTED)

        def printed(result, error):
            if error is None:
                self.error.config(text=f"Test slip sent to {pr['name']}.", fg=GREEN)
            else:
                self.error.config(text=f"Could not print: {error}", fg=RED_HOVER)
        self.background(self.app.printer_lane, print_test_slip, pr["name"], pr["mode"], pr["chars"],
                        then=printed, channel="test")

    def test_drawer(self):
        s = self._form_or_error()
        if s is None:
            return
        s["drawer"]["enabled"] = True
        self.error.config(text="Opening the cash drawer...", fg=MUTED)

        def opened(result, error):
            if error is None:
                self.error.config(text="The drawer was told to open.", fg=GREEN)
            else:
                self.error.config(text=self.app.drawer_reason(error), fg=RED_HOVER)

        def go():
            if self._open():
                self.background(self.app.drawer_lane_for(s), open_drawer, s, time.monotonic() + DRAWER_MAX_WAIT_S,
                                then=opened, channel="test")
        problem = drawer_problem(s)
        if problem:         # said at once, as before (open_drawer would say the same)
            self.error.config(text=f"The cash drawer cannot be opened: {problem}.", fg=RED_HOVER)
        elif s["drawer"]["connection"] == "serial":
            free_port_for_drawer(self.app, s["drawer"]["port"], go)
        else:
            go()

    def save(self):
        s = self._form_or_error()
        if s is None:
            return
        problem = save_settings(s)
        if problem:
            self.error.config(text=f"{SETTINGS_FILE} could not be written: {problem}", fg=RED_HOVER)
            return
        self.win.destroy()
        self.setup.settings_saved(s, source=self)

    def cancel(self):
        if self.win.winfo_exists():
            self.win.destroy()
        self.app.apply_settings(self.original)     # undo any test that changed the display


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
    start_error_log(root)
    first_start = not os.path.exists(SETTINGS_FILE)
    app = POSApp(root)
    root.state('zoomed')
    if first_start:
        root.after(900, app.offer_first_setup)
    root.mainloop()