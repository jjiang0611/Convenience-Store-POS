"""Customer display on simulated hardware of several brands (tests/sim_displays.py).

For every simulated display: the real Auto-detect & Test wizard is run with a simulated person
who answers only what the virtual display really shows, the result is saved, and the register's
screens (item, TOTAL, date/time, Welcome, SALE CANCELLED, Restart Display) are checked on that
display. Then Advanced Setup with the right values, and wrong guesses (which must never crash
the register). Plus: without pos_settings.json the CD-7220 gets exactly the bytes it always got.
These are simulations of the displays, not the real devices."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(280, exit=True)
import importlib.util, json, os, re, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_displays as sim

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # the wizard's answers for every model, not threading (threads: test_setup_lanes.py)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
popups = []
for _name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, _name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(_name))
messagebox.askyesno = lambda *a, **k: True
pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 0, 0     # never inside the off window here
# The printer, drawer and scanner steps are tested elsewhere: after the display, go straight to Save.
pos.AutoSetupWizard.printer_start = lambda self: self.finish()

n_checks = 0
def check(label, cond, detail=""):
    global n_checks; n_checks += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

errors = []
root = app = None
def start_app(bus=None, printers=(), screens=None, settings=None):
    """A fresh register in a fresh folder, on this simulated computer."""
    global root, app
    if root is not None:
        for job in root.tk.splitlist(root.tk.call("after", "info")):    # the old register's timers
            root.after_cancel(job)
        try: app.on_close()
        except Exception: pass
    os.chdir(tempfile.mkdtemp())
    if settings is not None:
        json.dump(settings, open(pos.SETTINGS_FILE, "w"))
    (bus or sim.SerialBus([])).install(pos)
    pos.win32print = sim.Win32PrintSim(list(printers)) if printers else None
    pos.enum_screens = lambda: screens
    root = tk.Tk(); root.geometry("1366x768+0+0")
    root.report_callback_exception = lambda *exc: errors.append(exc)
    app = pos.POSApp(root)
    pump(0.6)
    return app

def pump(t=0.05):
    end = time.time() + t
    while True:
        root.update()
        if time.time() >= end: break
        time.sleep(0.01)

def buttons(win):
    found, stack = {}, [win]
    while stack:
        w = stack.pop()
        for c in w.winfo_children():
            if isinstance(c, tk.Button): found[c.cget("text")] = c
            stack.append(c)
    return found

def press(win, text):
    b = buttons(win)
    match = [t for t in b if t == text] or [t for t in b if t.startswith(text)]
    assert match, f"no button {text!r} in {list(b)}"
    b[match[0]].invoke(); pump(0.02)
    if errors:
        import traceback; traceback.print_exception(*errors[0]); check("no error inside the app", False)

def fits(line, text, width, centered):
    """The display line shows `text` as the app lays it out on `width` characters."""
    want = (text.center(width) if centered else text.ljust(width))[:width]
    return line[:width] == want and line[width:].strip() == ""

def shows(model, width, top, bottom, centered=False):
    l = model.lines()
    return fits(l[0], top, width, centered) and fits(l[1], bottom, width, centered)


# ---------- the simulated person ----------
def look(model, n, before):
    """What the person sees after test n: yes / letters / symbols / blank (or no change)."""
    top, bottom = model.lines() if model is not None else ("", "")
    if top.strip() == f"TEST {n}" and bottom.strip() == "Example POS":
        return "yes"
    if (top, bottom) == before or not (top + bottom).strip():
        return "blank"
    if any(w in top + bottom for w in ("TEST", "Example", "POS", "Welcome")) or re.search(r"\d\d[/:]\d\d", top + bottom):
        return "letters"
    return "symbols"

def run_wizard(sc, bus):
    """Auto-detect & Test, answered truthfully. Returns (questions asked about the display, log)."""
    model = sc["display"]
    setup = app.open_hardware_setup(); setup.start_wizard(); wiz = setup.wizard
    press(wiz.win, "Start")
    asked, log, before, released = 0, [], None, False
    for _ in range(400):
        title, msg = wiz.title.cget("text"), wiz.message.cget("text")
        b = buttons(wiz.win)
        if title == "Save these settings?":
            press(wiz.win, "Save"); return asked, log
        if title != "Customer display":
            check("the wizard is still on the customer display", False, (title, msg))
        asked += 1
        yes = [t for t in b if t.startswith("Yes, it shows TEST")]
        if yes and "Other words or letters" in b:                 # a pole display test
            n = int(yes[0].split()[-1])
            seen = look(model, n, before)
            before = tuple(model.lines()) if model is not None else ("", "")
            log.append(f"{msg.split(chr(10))[0]} -> {seen}")
            press(wiz.win, yes[0] if seen == "yes" else {"letters": "Other words or letters",
                  "symbols": "Only strange symbols", "blank": "Blank, or no change"}[seen])
        elif yes:                                                  # a second screen / through the printer
            n = int(yes[0].split()[-1])
            ok = look(model, n, None) == "yes"
            log.append(f"{msg[:60]} -> {'yes' if ok else 'no'}")
            press(wiz.win, yes[0] if ok else "No")
        elif "Yes, all 20" in b:
            l = model.lines()
            ok = l[0] == "12345678901234567890" and l[1].strip() == "Example POS"
            log.append(f"20 characters? {l} -> {'yes' if ok else 'no'}")
            press(wiz.win, "Yes, all 20" if ok else "No")
        elif msg.startswith("Which customer display"):
            log.append(f"which kind? -> {sc['choose']}")
            press(wiz.win, sc["choose"])
        elif "another program is using" in msg:
            if sc.get("release") and not released:            # the person closes the other program
                bus.ports[sc["release"]].busy = False; released = True
                log.append("port in use -> closed the other program, Try again"); press(wiz.win, "Try again")
            else:
                log.append("port in use -> Test the other ports"); press(wiz.win, "Test the other ports")
        elif msg.startswith("Nothing has appeared"):
            log.append("nothing at 9600 -> Test the other speeds"); press(wiz.win, "Test the other speeds")
        elif msg.startswith("None of the tests") or msg.startswith("No customer display was found"):
            log.append("not found -> No customer display"); press(wiz.win, "No customer display")
        else:
            check("a question the simulated person understands", False, (msg, list(b)))
    check("the wizard ended", False)


def register_screens(sc, model, width, centered_test=True):
    """The register's normal screens on this display."""
    d = app.display
    printer = sc.get("printer")
    paper_before = len(printer.paper) if printer else 0
    app.products.clear(); app.update_product_list()
    for ch in "249": app.button_press(ch)
    app.add_product(); pump()
    check(f"item: 'Item 1 x1' / '$2.49' on {width} characters", shows(model, width, "Item 1 x1", "$2.49"), model.lines())
    for ch in "1000": app.button_press(ch)
    app.add_product(); pump()
    check("second item", shows(model, width, "Item 2 x1", "$10.00"), model.lines())
    app.finish_sale(); pump()
    check("TOTAL / $12.49, centered", shows(model, width, "TOTAL", "$12.49", centered=True), model.lines())
    check("the sale was saved", len(pos.load_transactions()) >= 1)
    d.start_idle(); pump()
    now = pos.datetime.now()
    check("idle: date / time, centered", shows(model, width, now.strftime("%m/%d/%Y"), now.strftime("%I:%M %p"), True), model.lines())
    d.show_welcome(); pump()
    check("idle: Welcome To / EXAMPLE MART", shows(model, width, "Welcome To", "EXAMPLE MART", True), model.lines())
    for ch in "500": app.button_press(ch)
    app.add_product(); pump()
    app.cancel_sale(); pump()
    check("SALE / CANCELLED", shows(model, width, "SALE", "CANCELLED"), model.lines())
    for ch in "125": app.button_press(ch)
    app.add_product(); pump()
    app.restart_display(); pump()
    check("Restart Display: green message, and the item of the sale comes back",
          app.display_status.cget("text").startswith("Display restarted") and shows(model, width, "Item 1 x1", "$1.25"),
          (app.display_status.cget("text"), model.lines()))
    app.products.clear(); app.update_product_list()
    if printer:
        check("nothing was printed on the receipt paper by the display", len(printer.paper) == paper_before,
              bytes(printer.paper[paper_before:]))


def advanced(values, test_ok_model=None, width=None, save=True):
    """Advanced Setup with these display values (and printer values for the printer kind)."""
    setup = app.open_hardware_setup(); setup.start_advanced(); adv = setup.advanced
    for key, value in values.items():
        adv.v[key].set(value)
    adv.test_display(); pump()
    msg = adv.error.cget("text")
    if test_ok_model is not None:
        check("Advanced Setup: Test display shows EXAMPLE POS TEST / DISPLAY OK",
              shows(test_ok_model, width, "EXAMPLE POS TEST", "DISPLAY OK", True) and "should show" in msg,
              (test_ok_model.lines(), msg))
    if save:
        adv.save(); pump()
    else:
        adv.cancel(); pump()
    return msg


def display_values(s):
    d = s["display"]
    v = {"display.enabled": True, "display.kind": pos.DISPLAY_KINDS[d["kind"]], "display.port": d["port"],
         "display.baudrate": str(d["baudrate"]), "display.protocol": pos.DISPLAY_PROTOCOLS[d["protocol"]],
         "display.width": str(d["width"])}
    screens = pos.list_screens(root)
    if d["screen"] <= len(screens):
        v["display.screen"] = pos.describe_screen(d["screen"], screens[d["screen"] - 1])
    return v


# =====================================================================
print("== without pos_settings.json: the CD-7220 on COM3 gets exactly the bytes it always got")
cd = sim.CD7220()
bus = sim.SerialBus([sim.COM1(), sim.PROLIFIC("COM3", cd)])
start_app(bus)
port = bus.ports["COM3"].handle
check("COM3 opened at 9600 baud", port is not None and port.baudrate == 9600 and len(bus.opened) == 1)
check("the greeting is on the display", "/" in cd.lines()[0], cd.lines())
port.writes.clear()
for ch in "249": app.button_press(ch)
app.add_product(); pump()
check("an item = clear, then each 16-character line + CR LF, in 3 writes (as before)",
      port.writes == [b"\x0c", b"Item 1 x1       \r\n", b"$2.49           \r\n"], port.writes)
port.writes.clear(); app.finish_sale(); pump()
check("TOTAL = the same, centered on 16", port.writes[:3] == [b"\x0c", b"     TOTAL      \r\n", b"     $2.49      \r\n"], port.writes)
check("and the simulated CD-7220 shows it", shows(cd, 16, "TOTAL", "$2.49", True), cd.lines())
check("no ESC @ and nothing else is ever sent", all(w in (b"\x0c",) or w.endswith(b"\r\n") for w in port.writes))
check("no settings file was written", not os.path.exists(pos.SETTINGS_FILE))

print("\n== an old settings file (no 'kind') still means a pole display")
start_app(sim.SerialBus([sim.PROLIFIC("COM3", sim.CD7220())]),
          settings={"display": {"enabled": True, "port": "COM3", "baudrate": 9600, "protocol": "plain", "width": 16}})
check("kind = pole, screen = 2 (defaults)", app.settings["display"]["kind"] == "pole" and app.display.ser is not None)

# =====================================================================
results = []
for sc in sim.scenarios():
    print(f"\n== {sc['name']}")
    model = sc["display"]
    bus = sim.SerialBus(sc["ports"])
    start_app(bus, sc["printers"], sc["screens"])
    if isinstance(model, sim.SecondMonitor):
        model.root = root
    if "COM3" not in bus.ports:
        check("the store's COM3 is not here: a red note says so, the register works",
              "Customer display not found on COM3" in app.display_status.cget("text"), app.display_status.cget("text"))
    asked, log = run_wizard(sc, bus)
    for line in log: print("     " + line)
    s, _ = pos.load_settings()
    d = s["display"]
    exp = sc["expect"]
    check(f"wizard saved {pos.describe_display(d, s['printer']['name'])}", all(d.get(k) == v for k, v in exp.items() if k in d), (d, exp))
    if "protocol" in exp or "baudrate" in exp:
        pass
    results.append((sc["name"], asked, pos.describe_display(d, s["printer"]["name"])))
    if not d["enabled"]:
        check("no display: the register works without one", app.display.ser is None)
        for ch in "300": app.button_press(ch)
        app.add_product(); app.finish_sale(); pump()
        check("a sale goes through", len(pos.load_transactions()) == 1 and not errors)
        print("     wrong guess in Advanced Setup (COM1, 9600, CD5220)")
        msg = advanced({"display.enabled": True, "display.kind": pos.DISPLAY_KINDS["pole"], "display.port": "COM1",
                        "display.protocol": pos.DISPLAY_PROTOCOLS["cd5220"]} if sc["ports"] else
                       {"display.enabled": True, "display.kind": pos.DISPLAY_KINDS["pole"], "display.port": "COM3"})
        check("the test says what happened, nothing crashes", msg and not errors, msg)
        for ch in "100": app.button_press(ch)
        app.add_product(); app.finish_sale(); pump()
        check("the register still sells", len(pos.load_transactions()) == 2 and not errors)
        continue
    check("after setup the red note is gone", app.display_status.cget("text") == "", app.display_status.cget("text"))
    if sc.get("printer"):
        check("the display uses the printer the wizard found it on", s["printer"]["name"] == sc["printer"].name, s["printer"])
    width = d["width"] if d["kind"] != "screen" else 20
    register_screens(sc, model, width)
    if isinstance(model, sim.PoleDisplay) and d["width"] == 20:
        check("20 characters: a long name is cut at 20", (app.products.clear(), app.handle_barcode if False else None,
              app.display.show_text("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "x"), pump(), model.lines()[0])[-1] == "ABCDEFGHIJKLMNOPQRST", model.lines())
    if isinstance(model, sim.SecondMonitor):
        win = model.window()
        check("the customer window covers exactly screen 2 (1024 x 600 at +1366+0), without borders",
              win is not None and win.wm_geometry() == "1024x600+1366+0" and win.wm_overrideredirect(), win and win.wm_geometry())
        check("the register window stays on screen 1, uncovered", root.winfo_rootx() + root.winfo_width() <= 1366)
        app.display.turn_off = pos.CD7220Display.turn_off.__get__(app.display)
        pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 0, 24
        app.display.last_activity = pos.datetime.now() - pos.timedelta(hours=1); app.display.turn_off()
        check("switched off at night: the customer screen is blank", model.lines() == ["", ""] and app.display.is_off, model.lines())
        app.display.note_activity(); pump()
        check("and comes back at the next key press", "/" in model.lines()[0], model.lines())
        pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 0, 0

    print("     Advanced Setup with the right values")
    good = display_values(s)
    if d["kind"] == "printer":
        good.update({"printer.enabled": True, "printer.name": s["printer"]["name"]})
    advanced(good, model, width)
    if d["kind"] != "pole":
        check("the display takes no COM port (a drawer or scanner may use it)", s["display"]["port"] == "")
    for ch in "777": app.button_press(ch)
    app.add_product(); pump()
    check("after saving: an item shows", shows(model, width, "Item 1 x1", "$7.77"), model.lines())
    app.products.clear(); app.update_product_list()

    print("     wrong guesses never crash the register")
    if d["kind"] == "pole":
        wrong_baud = next(b for b in pos.BAUD_RATES if b != d["baudrate"])
        wrong_proto = next(p for p in pos.DISPLAY_PROTOCOLS if p != d["protocol"])
        for label, change in (("wrong speed", {"display.baudrate": str(wrong_baud)}),
                              ("wrong command set", {"display.protocol": pos.DISPLAY_PROTOCOLS[wrong_proto]}),
                              ("a port that is not there", {"display.port": "COM42"})):
            v = dict(good); v.update(change)
            advanced(v)
            for ch in "150": app.button_press(ch)
            app.add_product(); app.finish_sale(); pump()
            check(f"{label} saved: the sale still goes through, no error", not errors and not app.products, label)
        advanced(good)
        for ch in "888": app.button_press(ch)
        app.add_product(); pump()
        check("right values again: the display recovers from the garbage the wrong speed left on it",
              shows(model, width, "Item 1 x1", "$8.88"), model.lines())
        app.products.clear(); app.update_product_list()
    elif d["kind"] == "screen":
        v = dict(good); v["display.screen"] = pos.describe_screen(1, pos.list_screens(root)[0])
        setup = app.open_hardware_setup(); setup.start_advanced(); adv = setup.advanced
        for k, val in v.items(): adv.v[k].set(val)
        adv.save(); pump()
        check("screen 1 (the register's own screen) is refused: it would cover the register",
              "screen the register is on" in adv.error.cget("text") and adv.win.winfo_exists(), adv.error.cget("text"))
        adv.cancel(); pump()
        check("cancel: the customer screen is back on screen 2", model.window() is not None)
    else:
        v = dict(good); v["printer.name"] = "EPSON PRINTER100"
        advanced(v)
        check("a printer that is not installed: no display, the reason is kept", app.display.ser is None and
              "invalid" in (app.display.last_error or ""), app.display.last_error)
        for ch in "150": app.button_press(ch)
        app.add_product(); app.finish_sale(); pump()
        check("the sale still goes through", not errors and not app.products)
        advanced(good)
        for ch in "888": app.button_press(ch)
        app.add_product(); pump()
        check("right printer again: the display works", shows(model, width, "Item 1 x1", "$8.88"), model.lines())
        app.products.clear(); app.update_product_list()

# =====================================================================
print("\n== one screen only (no second monitor): the customer screen can never cover the register")
start_app(sim.SerialBus([]), screens=None)
check("only the Tk screen is known: one screen", len(pos.list_screens(root)) == 1)
ok = app.display.configure(kind="screen", screen=1, enabled=True)
check("a customer screen on screen 1 is refused, with the reason",
      not ok and "the register is on" in app.display.last_error, app.display.last_error)
check("no customer window was opened", not any(w.winfo_class() == "Toplevel" and w.wm_overrideredirect()
                                                for w in root.winfo_children()))

print("\n== the test screen is held while the person looks (the date/time loop does not paint over it)")
cd = sim.CD7220()
start_app(sim.SerialBus([sim.PROLIFIC("COM3", cd)]))
pos.IDLE_START_MS, pos.IDLE_SCREEN_MS = 200, 200
setup = app.open_hardware_setup(); setup.start_wizard(); wiz = setup.wizard
press(wiz.win, "Start"); pump(1.0)
check("TEST 1 is still on the display after 5x the idle delay", cd.lines()[0].strip() == "TEST 1", cd.lines())
press(wiz.win, "Skip"); pump(0.1)
for ch in "249": app.button_press(ch)
app.add_product(); pump()
wiz.cancel(); pump(0.1)
check("after the wizard: the item of the sale is back, not the test", shows(cd, 16, "Item 1 x1", "$2.49"), cd.lines())
pos.IDLE_START_MS, pos.IDLE_SCREEN_MS = 90 * 1000, 8000

print("\n== a try at the wrong speed left the display in another mode, half-way through a command")
cd = sim.CD7220()
start_app(sim.SerialBus([sim.PROLIFIC("COM3", cd)]))      # the store's settings: COM3, 9600, standard
GARBAGE_EFFECT = b"\x1b\x12\x1bQA\x99\x98"     # what scrambled bytes can do: ESC DC2 (vertical scroll), an open ESC Q A
setup = app.open_hardware_setup(); setup.start_advanced(); adv = setup.advanced
adv.v["display.baudrate"].set("19200"); adv.test_display(); pump()
cd.receive(GARBAGE_EFFECT, cd.baud)
adv.cancel(); pump()
for ch in "249": app.button_press(ch)
app.add_product(); pump()
check("Advanced Setup cancelled: the store's display shows the item correctly again", shows(cd, 16, "Item 1 x1", "$2.49"), cd.lines())
app.products.clear(); app.update_product_list()
setup = app.open_hardware_setup(); setup.start_wizard(); wiz = setup.wizard
cd.receive(GARBAGE_EFFECT, cd.baud)
press(wiz.win, "Start")
check("the wizard's first test (COM3, 9600, standard) shows TEST 1 cleanly anyway", look(cd, 1, None) == "yes", cd.lines())
press(wiz.win, "Skip"); wiz.cancel(); pump()

print("\n== the worst case: no display on 4 ports, the person keeps answering 'Blank'")
start_app(sim.SerialBus([sim.COM1(), sim.CH340("COM3"), sim.PROLIFIC("COM4"), sim.FTDI("COM5")]))
asked, log = run_wizard(dict(display=None, choose="Pole display", name="none x4"), None)
print(f"     {asked} questions for 4 ports ({len(log)} answers)")
check("about 12 questions per port at most (2 per port and speed), plus the two stops", asked <= 12 * 4 + 2, asked)

app.on_close()
print("\nQuestions the wizard asked about the display:")
for name, asked, result in results:
    print(f"  {asked:3d}  {name:55s} -> {result}")
print(f"ALL {n_checks} CHECKS PASSED (simulated displays, not the real devices)")
