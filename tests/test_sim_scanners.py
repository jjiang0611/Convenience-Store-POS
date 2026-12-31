"""Every simulated barcode scanner (tests/sim_scanners.py) through the real app:
Auto-detect & Test finds it, the settings are saved, then a shift of scanning mixed with
prices typed by hand. These are simulations of the scanners, not the real devices."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(int(__import__("os").environ.get("POS_TIMEOUT", "580")), exit=True)
import importlib.util, json, os, sys, tempfile, threading, time, tkinter as tk
from tkinter import messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_scanners as sim

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # the wizard's answers for every model, not threading (threads: test_setup_lanes.py)
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.lookup_barcode_name = lambda code, timeout=0: None
popups = []
messagebox.showinfo = lambda t, m, **k: popups.append(("info", t, m))
messagebox.showwarning = lambda t, m, **k: popups.append(("warning", t, m))
messagebox.showerror = lambda t, m, **k: popups.append(("error", t, m))
ASK = {"answer": False, "asked": []}
messagebox.askyesno = lambda t, m, **k: (ASK["asked"].append((t, m, k.get("default"))), ASK["answer"])[1]
errors = []                                         # exceptions anywhere: in Tk callbacks or in threads
threading.excepthook = lambda a: errors.append(f"thread: {a.exc_type.__name__}: {a.exc_value}")

bus = sim.SerialBus()
pos.serial, pos.list_ports = bus.serial_module, bus.list_ports_module

catalog = []
for code, name, price in sim.PRODUCTS:
    catalog.append(pos.new_product(catalog, code, name, price, 100))
pos.save_products(catalog)
PID = {p["barcode"]: p["id"] for p in catalog}

n = 0
results = []
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond:
        raise AssertionError(label)

root = app = None
def pump(t=0.05):
    end = time.time() + t
    while time.time() < end:
        root.update(); time.sleep(0.005)
def wait(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if cond():
            return True
        time.sleep(0.005)
    return cond()
def descendants(w):
    for c in w.winfo_children():
        yield c; yield from descendants(c)
def buttons(top): return [b for b in descendants(top) if isinstance(b, tk.Button)]
def click(top, text):
    b = next((b for b in buttons(top) if b.cget("text").startswith(text)), None)
    assert b is not None, f"no button '{text}' in {[x.cget('text') for x in buttons(top)]}"
    b.invoke(); root.update()
def human(keys, gap=0.15):
    """A person at the keyboard: one key about every 150 ms, into whatever has the focus."""
    for k in keys:
        time.sleep(gap)
        w = root.focus_get()
        assert w is not None, "the app lost the keyboard focus"
        w.event_generate("<KeyPress>", keysym={"+": "plus", "\n": "Return"}.get(k, k)); root.update()
def cart(): return {l["product_id"]: l["qty"] for l in app.products if "product_id" in l}
def typed(): return [l["price"] for l in app.products if "product_id" not in l]      # prices typed by hand
def price(): return app.current_input.get()
def scanner_status():
    label = getattr(app, "scanner_label", None)       # the red line in the header about a serial scanner
    return label.cget("text") if label is not None else ""

def start_app():
    global root, app
    root = tk.Tk(); root.geometry("1366x768+0+0")
    root.report_callback_exception = lambda et, ev, tb: errors.append(f"Tk callback: {et.__name__}: {ev}")
    app = pos.POSApp(root)
    app.totals = []
    app.finish_sale = lambda: app.totals.append(1)
    app.entry.focus_force(); pump(0.1)

def stop_app():
    for job in root.tk.call("after", "info"):         # the app's timers die with this window
        root.tk.call("after", "cancel", job)
    app.on_close()
    for _ in range(20):
        try:
            root.update()
        except tk.TclError:
            break
    time.sleep(0.05)

def new_computer(scanner):
    """Fresh computer: no pos_settings.json, the usual ports, plus the scanner if it is a serial one."""
    for f in (pos.SETTINGS_FILE,):
        if os.path.exists(f):
            os.remove(f)
    bus.devices.clear(); bus.handles.clear()
    for d in sim.background_ports():
        bus.plug(d)
    if scanner.kind == "serial":
        bus.plug(scanner)

def do_scan(scanner, code, aim=0.3):
    pump(aim)                     # the person picks up the scanner and aims it (the app keeps running)
    if scanner.kind == "keyboard":
        scanner.scan(root, code)
    else:
        assert scanner.scan(code), f"{scanner.port} was not open: the scan was lost"


def run_wizard(scanner, display_choice):
    setup = app.open_hardware_setup(); root.update()
    setup.start_wizard(); wiz = setup.wizard; root.update()
    click(wiz.win, "Start")
    check("wizard: display step shown", wiz.title.cget("text") == "Customer display", wiz.title.cget("text"))
    click(wiz.win, display_choice)
    check("wizard: printer step shown", wiz.title.cget("text") == "Receipt printer")
    click(wiz.win, "No receipt printer")
    check("wizard: cash drawer step shown", wiz.title.cget("text") == "Cash drawer")
    click(wiz.win, "No cash drawer")
    check("wizard: scanner step asks for a scan", wiz.title.cget("text") == "Barcode scanner"
          and "Scan any barcode" in wiz.message.cget("text"))
    pump(0.3)
    tries = 0
    while tries < 6:                     # the person scans whenever the wizard asks for a scan
        tries += 1
        before = wiz.message.cget("text")
        do_scan(scanner, sim.EAN_13)
        wait(lambda: wiz.message.cget("text") != before, 3)
        if wiz.message.cget("text").startswith("Read"):
            break
    msg = wiz.message.cget("text")
    check(f"wizard read the barcode ({tries} scan(s)): {msg.splitlines()[0][:70]}",
          msg.startswith("Read") and sim.EAN_13 in msg, msg)
    expected = ({"mode": "keyboard"} if scanner.kind == "keyboard" else
                {"mode": "serial", "port": scanner.port})
    if scanner.kind == "serial" and scanner.baud:
        expected["baudrate"] = scanner.baud
    got = {k: wiz.new["scanner"][k] for k in expected}
    check(f"wizard chose {expected}", got == expected, str(wiz.new["scanner"]))
    click(wiz.win, "Next")
    check("wizard: summary shown", wiz.title.cget("text") == "Save these settings?")
    click(wiz.win, "Save")
    saved = json.load(open(pos.SETTINGS_FILE))["scanner"]
    check("pos_settings.json has the scanner", all(saved[k] == v for k, v in expected.items()), str(saved))
    click(setup.win, "Close")
    pump(0.2)
    if scanner.kind == "serial":
        check("the register now listens on the scanner's port", app.serial_scanner is not None
              and bus.open_handle(scanner.port) is not None)
    check("focus is back in the price box", root.focus_get() is app.entry, str(root.focus_get()))


def shift(scanner):
    expected = {}
    def scanned(code, k=1):
        pid = PID[code]; expected[pid] = expected.get(pid, 0) + k
    def scan_and_check(code, label):
        before_price, before_cart, before_totals = price(), dict(cart()), list(app.totals)
        do_scan(scanner, code)
        scanned(code)
        ok = wait(lambda: cart() == expected, 3)
        check(f"{label}: in the cart once, right product", ok, f"{cart()} != {expected}")
        pump(0.3 if scanner.kind == "keyboard" and not scanner.suffix else 0.02)
        check(f"{label}: price box untouched ({before_price!r})", price() == before_price, f"{price()!r}")
        check(f"{label}: no Total", app.totals == before_totals)

    print("  -- prices typed by hand, with scans in between")
    human("249")
    check("person typed 2.49", price() == "2.49", price())
    scan_and_check(sim.UPC_A, "UPC-A scanned mid-price")
    human("5")
    check("the person carries on: 24.95", price() == "24.95", price())
    human("+")
    check("'+' added the typed price", typed() == [24.95] and price() == "", str(typed()))
    scan_and_check(sim.EAN_13, "EAN-13")
    scan_and_check(sim.EAN_13, "same EAN-13 again (quantity 2)")
    scan_and_check(sim.EAN_8, "EAN-8")
    scan_and_check(sim.ITF_14, "ITF-14 case code")
    human("1")
    scan_and_check(sim.UPC_A_2, "UPC-A while the person is typing")
    human("00+")
    check("typed 1.00 survived the scan", typed() == [24.95, 1.0], str(typed()))

    print("  -- two barcodes back to back")
    if scanner.kind == "serial" and scanner.suffix:
        scanner.scan_two_in_one_read(sim.EAN_13_2, sim.UPC_A)
    else:
        # keyboard: 120 ms apart (less than the 250 ms quiet time). A serial scanner with no end
        # character is only told apart by a pause: 0.2 s of quiet on the port.
        do_scan(scanner, sim.EAN_13_2); do_scan(scanner, sim.UPC_A, aim=0.12 if scanner.kind == "keyboard" else 0.4)
    scanned(sim.EAN_13_2); scanned(sim.UPC_A)
    check("both landed, once each", wait(lambda: cart() == expected, 3), f"{cart()} != {expected}")
    pump(0.3)
    check("still no Total, price box empty", app.totals == [] and price() == "", price())

    print("  -- a fast typist is still a person")
    human("1234", gap=0.10)
    check("4 digits typed 100 ms apart are a price, not a scan", price() == "12.34" and not app.scan_active, price())
    app.clear_input()

    print("  -- a misread (one digit wrong, check digit fails) is caught")
    ASK["asked"].clear(); before = dict(cart()); n_lines = len(app.products)
    do_scan(scanner, sim.MISREAD)
    asked = wait(lambda: ASK["asked"], 3)
    check("the cashier is asked about the unusual barcode (default No)", asked and ASK["asked"][-1][0] == "Unusual barcode"
          and ASK["asked"][-1][2] == "no", str(ASK["asked"]))
    pump(0.3)
    check("answering No: nothing added", cart() == before and len(app.products) == n_lines and app.totals == [])

    if scanner.kind == "serial":
        print("  -- the scanner is unplugged mid-shift, then plugged back in")
        silent = scanner.port in ("COM8", "COM10")      # these adapters just go quiet when pulled
        scanner.scan_partial_then_unplug(sim.EAN_8, silent=silent)
        lost = wait(lambda: "unplugged" in scanner_status().lower(), 6)
        check(f"the header says the scanner is unplugged ({'silent' if silent else 'error'} unplug)", lost,
              scanner_status())
        check("half a barcode did not become an item", cart() == expected, f"{cart()} != {expected}")
        human("3")
        check("the register keeps working (typing a price)", price() == "0.03", price())
        app.clear_input()
        bus.replug(scanner.port)
        # the port is opened by the scanner's own thread; the header is cleared once the register sees it open
        back = wait(lambda: app.serial_scanner is not None and bus.open_handle(scanner.port) is not None
                    and scanner_status() == "", 6)
        check("plugged back in: it reconnects by itself", back and scanner_status() == "",
              scanner_status())
        scan_and_check(sim.EAN_8, "scan after reconnecting")

    if scanner.kind == "keyboard":
        check("no key typed by the scanner was lost (focus stayed in the app)", scanner.lost_keys == 0, scanner.lost_keys)
        check("focus is still in the price box", root.focus_get() is app.entry, str(root.focus_get()))

    print("  -- Enter from the person is still Total")
    human("\n")
    check("Total once, from the person's Enter", app.totals == [1], str(app.totals))
    check("the cart is exactly what was scanned and typed",
          cart() == expected and typed() == [24.95, 1.0], f"{cart()} {typed()}")
    check("no error inside the app", errors == [], str(errors))


def run(scanner, i):
    print(f"\n==== {scanner.describe()}")
    new_computer(scanner)
    start_app()
    try:
        check("no pos_settings.json: keyboard mode, no scanner port opened",
              app.settings["scanner"] == pos.DEFAULT_SETTINGS["scanner"] and app.serial_scanner is None
              and (scanner.kind == "keyboard" or bus.open_handle(scanner.port) is None))
        if scanner.kind == "keyboard":         # keyboard scanners work before any setup
            do_scan(scanner, sim.EAN_8)
            check("works out of the box (before Hardware Setup)", wait(lambda: cart() == {PID[sim.EAN_8]: 1}, 3), str(cart()))
            pump(0.3)
            check("...and its suffix did not Total the sale", app.totals == [] and price() == "")
            app.products = []; app.update_product_list()
        run_wizard(scanner, "Skip" if i % 2 == 0 else "No customer display")
        shift(scanner)
        results.append((scanner.describe(), "PASS"))
    except AssertionError as e:
        results.append((scanner.describe(), f"FAIL: {e}"))
    finally:
        stop_app()


def default_unchanged():
    print("\n==== Default: no pos_settings.json, a keyboard scanner, nothing set up")
    new_computer(sim.keyboard_models()[0])
    serial_dev = bus.plug(sim.serial_models()[0])       # a serial scanner is plugged in but not set up
    start_app()
    try:
        check("settings are the defaults", app.settings == pos.default_settings() and app.settings_problem is None)
        check("no scanner port is opened, nothing is listening", app.serial_scanner is None and
              bus.open_handle(serial_dev.port) is None)
        check("starting the app does not create pos_settings.json", not os.path.exists(pos.SETTINGS_FILE))
        check("the header shows no scanner message", scanner_status() == "")
        kb = sim.KeyboardScanner("test", sim.wired(4))
        kb.scan(root, sim.UPC_A)
        check("a keyboard scan goes into the cart", wait(lambda: cart() == {PID[sim.UPC_A]: 1}, 2))
        human("12\n")
        check("typing and Enter (Total) work as before", app.totals == [1])
        check("no error inside the app", errors == [], str(errors))
        results.append(("Default settings (keyboard, no pos_settings.json)", "PASS"))
    except AssertionError as e:
        results.append(("Default settings (keyboard, no pos_settings.json)", f"FAIL: {e}"))
    finally:
        stop_app()


def advanced_setup_by_hand():
    scanner = sim.serial_models()[-1]          # RS-232 at 115200: chosen by hand in Advanced Setup
    print(f"\n==== Advanced Setup by hand: {scanner.describe()}")
    new_computer(scanner)
    start_app()
    try:
        setup = app.open_hardware_setup(); root.update()
        setup.start_advanced(); adv = setup.advanced; root.update()
        adv.v["scanner.mode"].set(pos.SCANNER_MODES["serial"])
        adv.v["scanner.port"].set(scanner.port)
        adv.v["scanner.baudrate"].set("115200")
        adv.v["display.enabled"].set(False)
        click(adv.win, "Save")
        check("saved", not adv.win.winfo_exists() and json.load(open(pos.SETTINGS_FILE))["scanner"] ==
              {"mode": "serial", "port": scanner.port, "baudrate": 115200})
        click(setup.win, "Close")
        do_scan(scanner, sim.EAN_13)
        check("a scan arrives at 115200 baud", wait(lambda: cart() == {PID[sim.EAN_13]: 1}, 3), str(cart()))
        check("no error inside the app", errors == [], str(errors))
        results.append(("Advanced Setup by hand (RS-232 115200)", "PASS"))
    except AssertionError as e:
        results.append(("Advanced Setup by hand (RS-232 115200)", f"FAIL: {e}"))
    finally:
        stop_app()


default_unchanged()
ONLY = os.environ.get("SIM_ONLY", "").lower()          # e.g. SIM_ONLY=ds2208 to run some models only
for i, s in enumerate(sim.keyboard_models() + sim.serial_models()):
    if ONLY and ONLY not in s.describe().lower():
        continue
    errors.clear()
    run(s, i)
errors.clear()
advanced_setup_by_hand()

print("\n==== Summary (simulated scanners)")
for name, r in results:
    print(f"  {r[:4]}  {name}" + (f"   ({r[6:]})" if r != "PASS" else ""))
failed = [r for r in results if r[1] != "PASS"]
if failed:
    print(f"\n{len(failed)} of {len(results)} scanner runs FAILED")
    sys.exit(1)
print(f"\nALL {n} CHECKS PASSED ({len(results)} scanner runs)")
