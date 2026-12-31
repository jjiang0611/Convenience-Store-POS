"""Cash drawers of every kind, simulated (see sim_drawers.py), run through the real app:
Auto-detect & Test (answered by a simulated person who says what the virtual drawer really did),
Advanced Setup, real sales with printed receipts, the Test buttons, and the errors."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(240, exit=True)
import importlib.util, json, os, re, sys, tempfile, time, traceback, tkinter as tk
from tkinter import messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sim_drawers as sim
sim.install()                       # fake Windows printing + the real python-escpos, before the app loads

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # the wizard's answers for every model, not threading (threads: test_setup_lanes.py)
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.lookup_barcode_name = lambda code, timeout=0: None
pos.serial, pos.list_ports = sim.serial_module, sim.list_ports_module
popups = []
messagebox.showinfo = lambda t, m, **k: popups.append(("info", t, m))
messagebox.showwarning = lambda t, m, **k: popups.append(("warning", t, m))
messagebox.showerror = lambda t, m, **k: popups.append(("error", t, m))
messagebox.askyesno = lambda t, m, **k: False
# after a receipt that did not print, Total asks: print it again / go on without it -> go on
messagebox.askyesnocancel = lambda t, m, **k: popups.append(("ask", t, m)) and False

KICK = {2: sim.escpos_kick_bytes(2), 5: sim.escpos_kick_bytes(5)}
print(f"python-escpos cashdraw(2) sends {KICK[2]!r} = {list(KICK[2])}")
print(f"python-escpos cashdraw(5) sends {KICK[5]!r} = {list(KICK[5])}")
assert pos.Win32Raw is not None and pos.Win32Raw.__module__.startswith("escpos"), "the app must use the real python-escpos"

n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond:
        raise AssertionError(label)

stores = {s.key: s for s in sim.build_stores()}
sim.use(stores["mmf-pin2"].machine)     # the store as it is today: EPSON PRINTER100, drawer on pin 2
root = tk.Tk(); root.geometry("1366x768+0+0"); app = pos.POSApp(root)

def pump(t=0.0):
    end = time.time() + t
    root.update()
    while time.time() < end: root.update(); time.sleep(0.01)
def descendants(w):
    for c in w.winfo_children(): yield c; yield from descendants(c)
def buttons_of(w): return [b for b in descendants(w) if isinstance(b, tk.Button)]
def button(w, text): return next(b for b in buttons_of(w) if b.cget("text") == text)
def errors(): return [p for p in popups if p[0] == "error"]

def sale_and_receipt(amount="2.49"):
    app.current_input.set(amount); app.add_product(); app.finish_sale()
    app.print_last_receipt(); app.wait_devices(); pump()

def opens(store): return store.drawer.opens if store.drawer else 0
def printer(store): return store.machine.printers[store.printer_settings["name"]]


# ======================================================================================
# The simulated person: presses what a cashier would, answering with what really happened
# ======================================================================================
class Person:
    def __init__(self, store, skip_display=False, on_problem=None, at_cable_question=None):
        self.store, self.skip_display, self.on_problem = store, skip_display, on_problem
        self.at_cable_question = at_cable_question      # something that happens just then (test hook)
        self.seen = opens(store)
        self.log, self.summary = [], None

    def choose(self, title, msg, names):
        now = opens(self.store)
        opened, self.seen = now > self.seen, now
        if title == "Auto-detect & Test":
            return "Start"
        if title == "Customer display":
            d = self.store.display
            if msg.startswith("Which customer display should show"):
                if d is None and not self.skip_display:
                    return "No customer display"
                return "Pole display on a COM / USB port"
            test = re.search(r"Does it show TEST (\d+)", msg)
            if test:
                if self.skip_display: return "Skip"
                if d is None: return "No customer display"
                return f"Yes, it shows TEST {test[1]}" if d.shows(f"TEST {test[1]}") else "Blank, or no change"
            if "How many characters" in msg:
                return "Yes, all 20" if d.shows("12345678901234567890") else "No"
            if "Test the other speeds" in names and d is not None and not self.skip_display:
                return "Test the other speeds"
            return "No customer display" if d is None else "Skip"
        if title == "Receipt printer":          # (the printer was also set directly beforehand)
            if "How wide is the receipt paper" in msg:
                return "80 mm (3 1/8 in)"
            sent = re.search(r"A test slip was sent to (.+) using (?:receipt printer commands|normal Windows printing)\.", msg)
            if sent:
                pr = self.store.machine.printers.get(sent[1])
                job = pr.jobs[-1] if pr is not None and pr.jobs else None
                readable = (job is not None and "If you can read this," in job.text and not job.unknown
                            and "(garbled)" not in job.text)
                return "Yes" if readable else "No / nothing / garbled"
            return "Next" if "Next" in names else "Skip"
        if title == "Cash drawer":
            if "Where is the cash drawer's cable plugged in?" in msg:
                if self.at_cable_question:
                    self.at_cable_question()
                return {"printer": "It plugs into the printer", "computer": "It plugs into the computer",
                        None: "No cash drawer"}[self.store.cable]
            if "Did the drawer open?" in msg:
                return "Yes, it opened" if opened else "No"
            choice = self.on_problem(msg, names) if self.on_problem else None
            return choice or ("Next" if "Next" in names else "Skip")
        if title == "Barcode scanner":
            return "Skip"
        if title == "Save these settings?":
            self.summary = msg
            return "Save"
        raise AssertionError(f"unexpected wizard step {title!r}: {msg}")


def run_wizard(person):
    hs = _run_wizard(person)
    pr, want = app.settings["printer"], person.store.printer_settings
    check("wizard: the printer step (answered truthfully) chose the store's printer",
          (pr["name"], pr["mode"]) == (want["name"], want["mode"]), pr)
    return hs


def _run_wizard(person):
    hs = app.open_hardware_setup()
    hs.start_wizard()
    wz = hs.wizard
    for _ in range(400):
        pump()
        if not wz.win.winfo_exists():
            return hs
        title, msg = wz.title.cget("text"), wz.message.cget("text")
        btns = {}
        todo = list(wz.buttons.winfo_children())
        while todo:                      # some steps put their buttons in rows of frames
            x = todo.pop(0)
            if isinstance(x, tk.Button):
                btns[x.cget("text")] = x
            else:
                todo[:0] = x.winfo_children()
        choice = person.choose(title, msg, list(btns))
        assert choice in btns, f"no button {choice!r} in {list(btns)} at {title}: {msg}"
        person.log.append((title, msg, choice))
        btns[choice].invoke()
    raise AssertionError("the wizard never finished")


def drawer_steps(person):
    return [(m, c) for t, m, c in person.log if t == "Cash drawer"]


def advanced(**values):
    """Open Advanced Setup and put values into its fields (as a person would type / pick them)."""
    hs = app.open_hardware_setup()
    hs.start_advanced()
    adv = hs.advanced
    for key, value in values.items():
        adv.v[key.replace("_", ".", 1)].set(value)
    return adv


def drawer_test_button(hs):
    tests = [b for b in buttons_of(hs.win) if b.cget("text") == "Test"]
    tests.sort(key=lambda b: int(b.grid_info()["row"]))
    return tests[2]                         # display, printer, DRAWER, scanner


def start_store(store):
    """A fresh register for this store: no settings file, the printer chosen directly."""
    hs = getattr(app, "hardware_setup", None)
    if hs is not None and hs.win.winfo_exists():
        hs.close()
    sim.use(store.machine)
    if os.path.exists(pos.SETTINGS_FILE):
        os.remove(pos.SETTINGS_FILE)
    s = pos.default_settings()
    s["printer"].update(store.printer_settings)
    app.apply_settings(s)
    popups.clear()
    pump()


def no_port_leak(store):
    held = store.machine.held_by_app()
    allowed = [app.display.port] if app.display.ser is not None else []
    check("the app keeps no COM port open except the customer display's", set(held) <= set(allowed), held)


# ======================================================================================
# Shared checks once a drawer is set up
# ======================================================================================
def sales_open_drawer_once_each(store, count=3, expect_open=True):
    popups.clear()
    before, jobs_before = opens(store), len(printer(store).jobs)
    for i in range(count):
        sale_and_receipt(f"{i + 1}.25")
    jobs = printer(store).jobs[jobs_before:]
    check(f"{count} sales: {count} receipts printed", len(jobs) == count and all("TOTAL: $" in j.text for j in jobs),
          [j.text[-60:] for j in jobs])
    want = before + (count if expect_open else 0)
    check(f"the drawer opened {'exactly once per receipt' if expect_open else 'never'} ({opens(store) - before} of {count})",
          opens(store) == want, (opens(store), want, store.drawer))
    check("no error shown", not errors(), errors())
    return jobs


def switched_off_never_opens(store):
    adv = advanced(drawer_enabled=False)
    button(adv.win, "Save").invoke(); pump()
    check("Advanced Setup: drawer switched off and saved", app.settings["drawer"]["enabled"] is False
          and json.load(open(pos.SETTINGS_FILE))["drawer"]["enabled"] is False)
    jobs = sales_open_drawer_once_each(store, 2, expect_open=False)
    check("switched off: the printer gets no drawer-kick command at all", not [p for j in jobs for p in j.pulses]
          or store.printer_settings["mode"] == "text", [j.pulses for j in jobs])
    hs = app.open_hardware_setup(); before = opens(store)
    drawer_test_button(hs).invoke(); pump()
    check("switched off: Hardware Setup Test says no drawer is set up (and nothing opens)",
          "No cash drawer is set up" in hs.result.cget("text") and opens(store) == before, hs.result.cget("text"))
    adv = advanced(drawer_enabled=True)
    button(adv.win, "Save").invoke(); pump()
    check("switched back on", app.settings["drawer"]["enabled"] is True)


def test_buttons_open(store):
    hs = app.open_hardware_setup(); before = opens(store)
    drawer_test_button(hs).invoke(); pump()
    check("Hardware Setup Test: the drawer opens once", opens(store) == before + 1
          and "told to open" in hs.result.cget("text"), (opens(store) - before, hs.result.cget("text")))
    adv = advanced(); before = opens(store)
    button(adv.win, "Open drawer").invoke(); pump()
    check("Advanced Setup 'Open drawer': the drawer opens once", opens(store) == before + 1
          and "told to open" in adv.error.cget("text"), (opens(store) - before, adv.error.cget("text")))
    button(adv.win, "Cancel").invoke(); pump()


def printer_errors(store):
    """The printer is gone (unplugged and removed / renamed in Windows)."""
    m, name = store.machine, store.printer_settings["name"]
    pr = m.printers.pop(name)
    popups.clear(); before = opens(store)
    sale_and_receipt()
    errs = errors()
    check("printer missing: a 'Printer Error' is shown, no crash", len(errs) == 1 and errs[0][1] == "Printer Error"
          and name in errs[0][2], errs)
    if store.drawer and store.drawer.kind == "serial":
        check("printer missing: a drawer on its own port still opens, and the message says so",
              opens(store) == before + 1 and "The cash drawer was opened." in errs[0][2], (opens(store) - before, errs))
    else:
        check("printer missing: the drawer in its DK socket cannot open", opens(store) == before)
    hs = app.open_hardware_setup()
    if store.drawer and store.drawer.kind == "printer" and store.printer_settings["mode"] == "receipt":
        drawer_test_button(hs).invoke(); pump()
        check("printer missing: Hardware Setup Test shows the reason (red), no crash",
              name in hs.result.cget("text") and hs.result.cget("fg") == pos.RED_HOVER, hs.result.cget("text"))
        adv = advanced(); button(adv.win, "Open drawer").invoke(); pump()
        check("printer missing: Advanced 'Open drawer' shows the reason", name in adv.error.cget("text"), adv.error.cget("text"))
        button(adv.win, "Cancel").invoke(); pump()
    m.printers[name] = pr
    popups.clear(); before = opens(store)
    sale_and_receipt()
    check("printer back: the next receipt opens the drawer again", not errors() and opens(store) == before + 1)


def serial_errors(store):
    port = store.machine.ports[app.settings["drawer"]["port"]]
    # Unplugged
    port.present = False
    popups.clear(); before, jobs = opens(store), len(printer(store).jobs)
    sale_and_receipt()
    errs = errors()
    check("drawer unplugged: the receipt still prints", len(printer(store).jobs) == jobs + 1)
    check("drawer unplugged: 'the receipt printed, but the cash drawer did not open' names the port",
          len(errs) == 1 and errs[0][1] == "Cash drawer" and port.name in errs[0][2], errs)
    hs = app.open_hardware_setup()
    drawer_test_button(hs).invoke(); pump()
    check("drawer unplugged: Hardware Setup Test shows the reason (red)", port.name in hs.result.cget("text")
          and hs.result.cget("fg") == pos.RED_HOVER and opens(store) == before, hs.result.cget("text"))
    # Unplugged AND the printer is gone
    pr = store.machine.printers.pop(store.printer_settings["name"])
    popups.clear(); sale_and_receipt()
    errs = errors()
    check("printer and drawer both gone: one message gives both reasons", len(errs) == 1
          and "did not open either" in errs[0][2] and port.name in errs[0][2], errs)
    store.machine.printers[pr.name] = pr
    port.present = True
    # Another program grabs the port
    port.held_by = "another program"
    popups.clear(); sale_and_receipt()
    errs = errors()
    check("port taken by another program: shown, not a crash", len(errs) == 1 and "Access is denied" in errs[0][2]
          and opens(store) == before, errs)
    port.held_by = None
    popups.clear(); sale_and_receipt()
    check("port free again: the drawer opens", not errors() and opens(store) == before + 1)


# ======================================================================================
# The tests
# ======================================================================================
results = []

def scenario(title):
    def wrap(fn):
        print(f"\n== {title}")
        try:
            fn()
            results.append((title, True))
        except Exception:
            traceback.print_exc(limit=4)
            results.append((title, False))
        return fn
    return wrap


@scenario("Default settings (no pos_settings.json): pin 2 on 'EPSON PRINTER100'")
def _():
    store = stores["mmf-pin2"]
    check("no settings file: the defaults are used", not os.path.exists(pos.SETTINGS_FILE)
          and app.settings == pos.default_settings())
    dr, pr = app.settings["drawer"], app.settings["printer"]
    check("defaults: drawer through the printer, pin 2, printer 'EPSON PRINTER100' with receipt commands",
          (dr["enabled"], dr["connection"], dr["pin"], pr["name"], pr["mode"]) == (True, "printer", 2, "EPSON PRINTER100", "receipt"))
    jobs = sales_open_drawer_once_each(store, 2)
    check("the printer received python-escpos' pin-2 kick (ESC p 0 50 50) at the start of each receipt "
          "(the drawer opens while it prints)",
          all(bytes(j.data).startswith(KICK[2]) and j.pulses == [(2, 100)] for j in jobs), [bytes(j.data)[:8] for j in jobs])
    check("printing and the kick left no unknown commands in the stream", all(not j.unknown for j in jobs))
    check("the receipt text is the store's receipt", "EXAMPLE MART" in jobs[0].text and "Thank you" in jobs[0].text)
    # The same printer with a drawer wired to pin 5: the defaults cannot open it (setup is needed)
    pin5 = sim.PrinterDrawer("Drawer on a pin-5 cable", 5)
    printer(store).dk = pin5
    sale_and_receipt()
    check("a pin-5 drawer does not open with the defaults (pin 2) - it needs Hardware Setup", pin5.opens == 0
          and pin5.pulses == [(2, 100)])
    printer(store).dk = store.drawer
    no_port_leak(store)


def printer_drawer_scenario(key, pin, **person_opts):
    store = stores[key]
    start_store(store)
    at_start = opens(store)
    person = Person(store, **person_opts)
    hs = run_wizard(person)
    steps = drawer_steps(person)
    tried = [m for m, c in steps if "Did the drawer open?" in m]
    tried = tried[-(1 if pin == 2 else 2):]         # the last round (after any Try again)
    check(f"wizard tried pin 2{' then pin 5' if pin == 5 else ''}", [f"(pin {p})" in m for m, p in zip(tried, (2, 5))]
          == [True] * len(tried) and len(tried) == (1 if pin == 2 else 2), [m for m in tried])
    dr = app.settings["drawer"]
    check(f"saved: through the printer, pin {pin}", (dr["enabled"], dr["connection"], dr["pin"]) == (True, "printer", pin)
          and json.load(open(pos.SETTINGS_FILE))["drawer"]["pin"] == pin, dr)
    check("the wizard opened the drawer once (the try the person said Yes to)", opens(store) == at_start + 1, store.drawer)
    check("Hardware Setup shows it", f"Through the receipt printer (pin {pin})" in hs.rows["drawer"].cget("text"))
    jobs = sales_open_drawer_once_each(store)
    check(f"each receipt starts with python-escpos' pin-{pin} kick", all(bytes(j.data).startswith(KICK[pin]) for j in jobs))
    test_buttons_open(store)
    switched_off_never_opens(store)
    printer_errors(store)
    no_port_leak(store)
    return person


@scenario("APG Vasario VB320 in an Epson TM-T88V's DK socket, pin 2")
def _(): printer_drawer_scenario("apg-pin2", 2)

@scenario("APG Vasario VB320 again: printer switched off at the drawer step, switched on, Try again")
def _():
    store = stores["apg-pin2"]
    name = store.printer_settings["name"]
    gone = {}
    def switch_off(): gone["printer"] = store.machine.printers.pop(name)
    def on_problem(msg, names):
        if "could not be told to open the drawer" in msg and "printer" in gone:
            store.machine.printers[name] = gone.pop("printer")
            return "Try again"
    person = printer_drawer_scenario("apg-pin2", 2, at_cable_question=switch_off, on_problem=on_problem)
    msgs = [m for m, c in drawer_steps(person)]
    check("wizard: said the printer could not be told, offered Try again, then found pin 2",
          any("could not be told to open the drawer" in m and name in m for m in msgs) and "Try again"
          in [c for m, c in drawer_steps(person)], msgs)

@scenario("Drawer on pin 5 locked with its key on the first round: unlocked, Try again")
def _():
    store = stores["locked-pin5"]
    def on_problem(msg, names):
        if "did not open on either pin" in msg and store.drawer.locked:
            store.drawer.locked = False                 # the person turns the key
            return "Try again"
    person = printer_drawer_scenario("locked-pin5", 5, on_problem=on_problem)
    answers = [c for m, c in drawer_steps(person)]
    check("wizard: No, No, Try again, No (pin 2), Yes (pin 5)", answers[1:6] == ["No", "No", "Try again", "No", "Yes, it opened"], answers)

@scenario("MMF Val-u Line in the DK socket of 'EPSON PRINTER100', pin 2")
def _(): printer_drawer_scenario("mmf-pin2", 2)

@scenario("Drawer wired to pin 5 (Bixolon SRP-350III)")
def _(): printer_drawer_scenario("pin5", 5)


def star_driver_scenario(key):
    store = stores[key]
    start_store(store)
    person = Person(store)
    hs = run_wizard(person)
    steps = drawer_steps(person)
    check("wizard: the cable question says a drawer on this printer is opened by its Windows driver",
          "opened by the printer's own Windows driver" in steps[0][0], steps[0][0])
    check("wizard: explains how to turn on the driver's drawer option, never asks 'Did it open?'",
          any("Printing preferences" in m for m, c in steps) and not any("Did the drawer open?" in m for m, c in steps), steps)
    check("wizard summary explains it", "opened by the printer's Windows driver" in person.summary, person.summary)
    driver_kick = printer(store).driver_kick
    gdi_jobs = sum(1 for j in printer(store).jobs if j.datatype == "GDI")
    check("the app sent nothing to open it during setup (only the driver, if its option is on, kicks it "
          "with each document, e.g. the test slip)",
          printer(store).kicks == ([(2, 200)] * gdi_jobs if driver_kick else []) and store.drawer.opens == len(printer(store).kicks),
          (printer(store).kicks, store.drawer))
    dr = app.settings["drawer"]
    check("saved: plugged into the printer", (dr["enabled"], dr["connection"]) == (True, "printer"), dr)
    check("Hardware Setup explains the driver opens it", "Windows driver" in hs.rows["drawer"].cget("text"), hs.rows["drawer"].cget("text"))
    before = opens(store)
    drawer_test_button(hs).invoke(); pump()
    check("Test: explains the app cannot open it (no crash)", "Windows driver" in hs.result.cget("text")
          and store.drawer.opens == before, hs.result.cget("text"))
    adv = advanced(); button(adv.win, "Open drawer").invoke(); pump()
    check("Advanced 'Open drawer': explains it too", "Windows driver" in adv.error.cget("text"), adv.error.cget("text"))
    button(adv.win, "Cancel").invoke(); pump()
    jobs = sales_open_drawer_once_each(store, 3, expect_open=store.machine.printers[store.printer_settings["name"]].driver_kick)
    check("receipts went through the Windows driver (normal printing), not raw commands",
          all(j.datatype == "GDI" for j in jobs))
    printer_errors_text_mode(store)
    no_port_leak(store)


def printer_errors_text_mode(store):
    name = store.printer_settings["name"]
    pr = store.machine.printers.pop(name)
    popups.clear(); before = opens(store)
    sale_and_receipt()
    check("printer missing: 'Printer Error' shown, no crash", [p[1] for p in errors()] == ["Printer Error"], errors())
    store.machine.printers[name] = pr
    check("printer missing: drawer did not open", opens(store) == before)


@scenario("Star CB-2002 behind a Star TSP143 in normal Windows printing (driver option off): explained")
def _(): star_driver_scenario("star-driver")

@scenario("Star CB-2002 behind a Star TSP143, the driver's drawer option on: opens with each receipt")
def _(): star_driver_scenario("star-driver-on")


def serial_drawer_scenario(key, port, baud, person_opts=None, after_wizard=None):
    store = stores[key]
    start_store(store)
    at_start = opens(store)
    person = Person(store, **(person_opts or {}))
    hs = run_wizard(person)
    if after_wizard:
        hs = after_wizard(store, person, hs)
    dr = app.settings["drawer"]
    check(f"saved: own port {port} at {baud} baud", (dr["enabled"], dr["connection"], dr["port"], dr["baudrate"])
          == (True, "serial", port, baud) and json.load(open(pos.SETTINGS_FILE))["drawer"]["port"] == port, dr)
    check("the drawer opened exactly once during setup (the try the person said Yes to)", opens(store) == at_start + 1, store.drawer)
    check("Hardware Setup shows it", f"Own port {port}, {baud} baud" in hs.rows["drawer"].cget("text"), hs.rows["drawer"].cget("text"))
    jobs = sales_open_drawer_once_each(store)
    check("receipts on the printer carry no drawer kick (the drawer is on its own port)", not [p for j in jobs for p in j.pulses])
    test_buttons_open(store)
    switched_off_never_opens(store)
    printer_errors(store)
    serial_errors(store)
    no_port_leak(store)
    return person


@scenario("APG Vasario + USBPro (Prolific PL2303) on COM4: code 7 at 9600")
def _():
    person = serial_drawer_scenario("apg-usb-9600", "COM4", 9600)
    tried = [m for m, c in drawer_steps(person) if "Did the drawer open?" in m]
    check("COM3 (the display's port) was never sent the drawer code", not any("COM3" in m for m in tried), tried)

@scenario("USB-serial (CH340) drawer on COM6: code 7 at 19200")
def _():
    person = serial_drawer_scenario("serial-19200", "COM6", 19200)
    tried = [m for m, c in drawer_steps(person) if "Did the drawer open?" in m]
    check("tried 9600 first, found at 19200", "(9600 baud)" in tried[0] and "COM6 (19200 baud)" in tried[-1], tried)


@scenario("RS-232 interface (FTDI) on COM7 needing code 27,112,0,25,250: entered in Advanced Setup")
def _():
    def after_wizard(store, person, hs):
        fail = [m for m, c in drawer_steps(person) if "did not open on any COM port" in m]
        check("wizard: code 7 does not open it, and it says to enter the code in Advanced Setup",
              fail and "Advanced Setup" in fail[-1] and store.drawer.opens == 0, drawer_steps(person))
        adv = advanced(drawer_enabled=True, drawer_connection=pos.DRAWER_CONNECTIONS["serial"], drawer_port="COM7",
                       drawer_baudrate="9600", drawer_code="27,abc")
        button(adv.win, "Open drawer").invoke(); pump()
        check("Advanced: a code that is not numbers is refused with a reason", "open code must be numbers"
              in adv.error.cget("text") and store.drawer.opens == 0, adv.error.cget("text"))
        adv.v["drawer.code"].set("27, 112, 0, 25, 250")
        button(adv.win, "Open drawer").invoke(); pump()
        check("Advanced: 'Open drawer' with the manual's code opens it", store.drawer.opens == 1, adv.error.cget("text"))
        button(adv.win, "Save").invoke(); pump()
        check("saved with that code", pos.parse_drawer_code(app.settings["drawer"]["code"]) == bytes([27, 112, 0, 25, 250]))
        return hs
    serial_drawer_scenario("multibyte", "COM7", 9600, after_wizard=after_wizard)


@scenario("APG USB drawer on COM5 while another program has COM5 open")
def _():
    store = stores["port-in-use"]
    said = []
    def on_problem(msg, names):
        if "COM5 could not be opened" in msg and store.machine.ports["COM5"].held_by:
            said.append(msg)
            store.machine.ports["COM5"].held_by = None       # the person closes the other program
            return "Try again"
    serial_drawer_scenario("port-in-use", "COM5", 9600, person_opts={"on_problem": on_problem})
    check("wizard said COM5 could not be opened and why (it was not just skipped)", said
          and "Access is denied" in said[0] and "close the program" in said[0], said)


@scenario("APG USB drawer on COM3 (the standard settings' display port), no display, display step skipped")
def _():
    def after_wizard(store, person, hs):
        fail = [m for m, c in drawer_steps(person) if "did not open on any COM port" in m]
        check("wizard: explains COM3 was not tried because the display is set to it",
              fail and "COM3 was not tried" in fail[-1] and "customer display" in fail[-1], drawer_steps(person))
        app.wait_devices()      # the display reconnects in the background
        check("the app's display is still holding COM3 (the standard settings)", app.display.ser is not None
              and app.display.port == "COM3")
        adv = advanced(display_enabled=False, drawer_enabled=True, drawer_connection=pos.DRAWER_CONNECTIONS["serial"],
                       drawer_port="COM3", drawer_baudrate="9600", drawer_code="7")
        button(adv.win, "Open drawer").invoke(); pump()
        check("Advanced 'Open drawer' on COM3 works although the display had it open", store.drawer.opens == 1,
              adv.error.cget("text"))
        button(adv.win, "Save").invoke(); pump()
        check("saved: no display", app.settings["display"]["enabled"] is False and app.display.ser is None)
        return hs
    serial_drawer_scenario("on-display-port", "COM3", 9600, person_opts={"skip_display": True}, after_wizard=after_wizard)


@scenario("APG USB drawer on COM3, no display, display step answered ('No customer display')")
def _():
    serial_drawer_scenario("on-display-port", "COM3", 9600)
    check("saved: no display", app.settings["display"]["enabled"] is False)


@scenario("APG USB drawer on COM2, display on COM3, display step skipped while showing on COM2")
def _():
    store = stores["before-display"]
    person = serial_drawer_scenario("before-display", "COM2", 9600, person_opts={"skip_display": True})
    disp = [m for t, m, c in person.log if t == "Customer display" and "Does it show TEST" in m]
    check("the display step had the display on COM2 (the drawer's port) when it was skipped", disp and "COM2" in disp[0], disp)
    check("after setup the display is back on COM3", app.display.port == "COM3" and app.display.ser is not None)


@scenario("No cash drawer")
def _():
    store = stores["none"]
    start_store(store)
    person = Person(store)
    hs = run_wizard(person)
    check("saved: no drawer", app.settings["drawer"]["enabled"] is False, app.settings["drawer"])
    check("Hardware Setup says none", "None" in hs.rows["drawer"].cget("text"))
    jobs = sales_open_drawer_once_each(store, 2, expect_open=False)
    check("receipts carry no drawer kick", printer(store).kicks == [])
    drawer_test_button(hs).invoke(); pump()
    check("Test: says no drawer is set up", "No cash drawer is set up" in hs.result.cget("text"))
    no_port_leak(store)


print("\n== Summary")
for title, ok in results:
    print(f"  {'PASS' if ok else 'FAIL'}  {title}")
failed = [t for t, ok in results if not ok]
print(f"\n{len(results) - len(failed)} of {len(results)} drawer simulations passed ({n} checks)")
app.on_close()
sys.exit(1 if failed else 0)
