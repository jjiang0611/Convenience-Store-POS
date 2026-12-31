"""Fixes from a code review of the hardware work, checked on simulated hardware:
- a greeting that no longer fits after the display is set to fewer characters is pointed out,
- the cash drawer is not kicked through a printer that is offline / out of paper (the kick would
  wait in the Windows queue and open the drawer later, by itself),
- a display plugged into the receipt printer does not fill the print queue while the printer
  is not ready,
- a price typed quickly (keys ~70 ms apart) stays a price; scanners, also wireless ones that
  stall for 70 ms, are still recognised."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(150, exit=True)
import importlib.util, json, os, sys, tempfile, time, tkinter as tk
from tkinter import messagebox
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_printers, sim_displays
sim_printers.install()

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
if pos.Win32Raw is None:
    pos.Win32Raw = sim_printers.Win32Raw
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.display_off_allowed = lambda t: False
popups = []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond and os.environ.get("SIM_KEEP_GOING") != "1": sys.exit(1)

os.chdir(tempfile.mkdtemp())
pc = sim_printers.use(sim_printers.Machine(["epson_printer100"]))
printer = pc.printer("EPSON PRINTER100")
model = sim_displays.VFD220()                      # a 20-character display on COM3
sim_displays.SerialBus([sim_displays.PROLIFIC("COM3", model)]).install(pos)
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
app = pos.POSApp(root); pump(0.5)

print("== a greeting that no longer fits the display is pointed out")
hs = app.open_hardware_setup(); pump()
def advanced_width(w):
    hs.start_advanced(); pump(); hs.advanced.v["display.width"].set(str(w)); hs.advanced.save(); pump()
advanced_width(20)
check("display set to 20 characters", app.display.width == 20)
hs.start_greeting(); pump(); hs.greeting.vars[0].set("WELCOME TO OUR STORE"); hs.greeting.save(); pump()
check("a 20-character greeting is accepted on it", app.settings["display"]["greeting1"] == "WELCOME TO OUR STORE")
advanced_width(16)
check("after changing to 16 characters, Hardware Setup says the greeting is too long (in red)",
      "idle greeting is too long for this display (20 characters, it shows 16)" in hs.result.cget("text")
      and hs.result.cget("fg") == pos.RED_HOVER, hs.result.cget("text"))
check("...and the Idle greeting row shows it in red", "Too long for this display" in hs.rows["greeting"].cget("text")
      and hs.rows["greeting"].cget("fg") == pos.RED_HOVER, hs.rows["greeting"].cget("text"))
hs.start_greeting(); pump(); hs.greeting.vars[0].set("WELCOME!"); hs.greeting.save(); pump()
check("shortened: the warning is gone", "Too long" not in hs.rows["greeting"].cget("text")
      and hs.rows["greeting"].cget("fg") == pos.TEXT)
advanced_width(16)
check("a save with a greeting that fits says only 'Saved'", hs.result.cget("text") == "Saved. The register now uses these devices.")
hs.close(); pump()

print("== the cash drawer is not kicked through a printer that is not ready")
for state in ("paper_out", "offline", "paused"):
    printer.state = state
    jobs, held, opened = len(printer.jobs), len(printer.held), printer.drawer_opened
    try:
        pos.open_drawer(app.settings); err = None
    except Exception as e:
        err = str(e)
    check(f"printer {state}: the drawer test reports a problem", err is not None and "EPSON PRINTER100" in err, err)
    check(f"printer {state}: nothing waits in the queue to open the drawer later", len(printer.held) == held)
    printer.release()
    check(f"printer {state}, then ready again: the drawer does not open by itself",
          printer.drawer_opened == opened and len(printer.jobs) == jobs)
pos.open_drawer(app.settings)
check("printer ready: the drawer opens", printer.drawer_opened == opened + 1)

print("== a display plugged into the receipt printer, while the printer is not ready")
link = pos.PrinterDisplayLink("EPSON PRINTER100")
held = len(printer.held)
printer.state = "paper_out"
link.write(b"\x0cHELLO")             # sent by the link's worker thread: the register does not wait
check("the job is sent in the background", link.wait_sent(5))
try:
    link.write(b"\x0cHELLO"); err = None
except OSError as e:
    err = str(e)
check("out of paper: the next display write fails (the display counts as not connected)", err is not None, err)
check("...and no job is added to the print queue", len(printer.held) == held, len(printer.held))
printer.release()
jobs = len(printer.jobs)
link = pos.PrinterDisplayLink("EPSON PRINTER100")      # Restart Display / the minute's check reconnects it
link.write(b"\x0cHELLO"); link.wait_sent(5)
check("printer ready again: the display gets its job", len(printer.jobs) == jobs + 1)

print("== typing a price quickly stays a price; scanners are still scanners")
app.entry.focus_force(); root.update()
def keys(digits, gaps):
    for ch, gap in zip(digits, gaps):
        time.sleep(gap)
        app.entry.event_generate("<KeyPress>", keysym=ch); root.update()
def reset():
    app.clear_input(); app.reset_scan(); popups.clear(); pump(0.4)
reset()
keys("1000", [0, 0.07, 0.07, 0.07])
pump(0.4)
check("1-0-0-0 with 70 ms between keys: $10.00 in the price box, no 'too short' warning",
      app.current_input.get() == "10.00" and not popups and not app.scan_active, (app.current_input.get(), popups))
reset()
keys("99999", [0, 0.06, 0.06, 0.06, 0.06])
pump(0.4)
check("five quick 9s (60 ms apart): $999.99, still a price", app.current_input.get() == "999.99" and not popups,
      (app.current_input.get(), popups))
reset()
cart = len(app.products)
pos.save_products([pos.new_product([], "036000291452", "Chips", 2.25, 5)])
keys("036000291452", [0] + [0.004] * 11); app.entry.event_generate("<Return>"); pump(0.2)
check("a wired scanner (4 ms per key) is still a scan", len(app.products) == cart + 1 and app.products[-1]["name"] == "Chips"
      and app.current_input.get() == "", (app.current_input.get(), popups))
reset()
gaps = [0, 0.03, 0.03, 0.07, 0.03, 0.03, 0.03, 0.03, 0.03, 0.03, 0.03, 0.03]     # wireless, one radio stall
keys("036000291452", gaps); app.entry.event_generate("<Return>"); pump(0.2)
check("a wireless scanner (30 ms per key, one 70 ms stall) is still a scan, nothing left in the price box",
      app.products[-1]["name"] == "Chips" and app.products[-1]["qty"] == 2 and app.current_input.get() == "",
      (app.current_input.get(), popups, [p["name"] for p in app.products]))
reset()
totals = []
real_finish = app.finish_sale
app.finish_sale = lambda: totals.append(app.current_input.get())
keys("036000291452", [0] + [0.07] * 11); app.entry.event_generate("<Return>"); pump(0.2)
check("round 6: 70 ms every key, even with Enter right after, is typing (Enter is Total): "
      "a person rolling onto Enter is as quick as that", len(totals) == 1 and app.products[-1]["qty"] == 2,
      (totals, popups))
app.finish_sale = real_finish
print("== round 2: a person typing 6 digits quickly stays a price")
reset()
totals = []
real_finish = app.finish_sale
app.finish_sale = lambda: totals.append(app.current_input.get())
keys("100000", [0, 0.07, 0.06, 0.075, 0.065, 0.07]); pump(0.4)
check("1-0-0-0-0-0 with 60-75 ms between keys: $1000.00 in the price box, no scan", app.current_input.get() == "1000.00"
      and not popups and not app.scan_active and len(app.products) == cart + 1, (app.current_input.get(), popups))
time.sleep(0.3); app.entry.event_generate("<Return>"); pump(0.1)
check("...and Enter pressed by the person afterwards is Total, as always", totals == ["1000.00"], totals)
reset(); totals.clear()
keys("036000291452", [0] + [0.07] * 11); time.sleep(0.2); app.entry.event_generate("<Return>"); pump(0.2)
check("a 12-digit run at person speed with a late Enter is not taken for a scan (Enter is Total)",
      len(totals) == 1 and app.products[-1]["qty"] == 2 and not popups, (totals, popups))
app.finish_sale = real_finish
reset()

print("== round 2: Cancel in one setup window does not undo a save made in another")
hs = app.open_hardware_setup(); pump()
hs.start_advanced(); pump()                                  # Advanced Setup open, remembering the settings now
hs.start_wizard(); pump()
hs.wizard.new["drawer"]["enabled"] = False                   # Auto-detect & Test saves: no cash drawer
hs.wizard.save(); pump()
check("Auto-detect's save is in use", app.settings["drawer"]["enabled"] is False)
hs.close(); pump()                                           # cancels the Advanced Setup still open
check("closing Hardware Setup (which cancels Advanced Setup) keeps the saved devices in use",
      app.settings["drawer"]["enabled"] is False and json.load(open(pos.SETTINGS_FILE))["drawer"]["enabled"] is False)

print("== round 2: Auto-detect & Test: a display behind one printer, another (or no) receipt printer")
hs = app.open_hardware_setup(); pump()
hs.start_wizard(); pump(); w = hs.wizard
w.display_printer = "EPSON PRINTER100"
w.new["display"].update(enabled=True, kind="printer", port="")
w.new["printer"]["enabled"] = False                           # "No receipt printer" in the printer step
w.save(); pump()
check("Save says they do not match and does not save", w.title.cget("text") == "Customer display and printer do not match"
      and "no receipt printer was chosen" in w.message.cget("text")
      and json.load(open(pos.SETTINGS_FILE))["display"]["kind"] == "pole", w.message.cget("text"))
buttons_now = {b.cget("text"): b for b in w.buttons.winfo_children()}
buttons_now["Use 'EPSON PRINTER100' as the receipt printer"].invoke(); pump()
check("'Use it as the receipt printer' goes back to the summary", w.title.cget("text") == "Save these settings?")
w.save(); pump()
saved_now = json.load(open(pos.SETTINGS_FILE))
check("then it saves the display and that printer together", saved_now["display"]["kind"] == "printer"
      and saved_now["printer"]["enabled"] is True and saved_now["printer"]["name"] == "EPSON PRINTER100")
hs.start_advanced(); pump(); hs.advanced.v["display.kind"].set(pos.DISPLAY_KINDS["pole"]); hs.advanced.v["display.port"].set("COM3"); hs.advanced.save(); pump()

print("== round 2: the greeting is checked against the saved display width")
hs.start_greeting(); pump(); g = hs.greeting
app.display.width = 20                                       # a setup window is trying 20 on the display
g.vars[0].set("WELCOME TO OUR STORE"); pump()
check("a 20-character line is refused while the saved display shows 16", "Line 1 has 20 characters" in g.error.cget("text")
      and "shows 16" in g.error.cget("text"), g.error.cget("text"))
app.display.width = 16
g.cancel(); pump()

print("== round 2: COM ports typed in small letters")
s2 = json.load(open(pos.SETTINGS_FILE)); s2["drawer"].update(enabled=True, connection="serial", port="com3 ")
json.dump(s2, open(pos.SETTINGS_FILE, "w"))
check("a settings file with 'com3' is read as COM3", pos.load_settings()[0]["drawer"]["port"] == "COM3")
hs.start_advanced(); pump(); hs.advanced.v["scanner.port"].set("com7"); hs.advanced.v["display.port"].set("com3")
check("Advanced Setup turns 'com7' into COM7", hs.advanced.read()["scanner"]["port"] == "COM7"
      and hs.advanced.read()["display"]["port"] == "COM3")
hs.advanced.cancel(); pump()
check("same_port is used for the drawer's port check", pos.hardware_problems(
      {**app.settings, "drawer": {**app.settings["drawer"], "enabled": True, "connection": "serial", "port": "com3"}}).get("Cash drawer")
      is None)
hs.close(); pump()

print("== round 2: the once-a-minute check does not freeze the register")
slow = pos.printer_problem
pos.printer_problem = lambda name: (time.sleep(2), "EPSON PRINTER100 is offline")[1]
t0 = time.monotonic(); app.hardware_tick(); took = time.monotonic() - t0
check("hardware_tick returns at once although Windows takes 2 s to answer", took < 0.3, took)
end = time.time() + 4
while time.time() < end and "offline" not in app.hardware_label.cget("text"):
    root.update(); time.sleep(0.02)
check("the answer is shown in the header when it comes", "Receipt printer (EPSON PRINTER100 is offline)" in app.hardware_label.cget("text"),
      app.hardware_label.cget("text"))
pos.printer_problem = slow
app.check_hardware(); pump()

print("== round 3: a late answer of the minute's check does not hide a failed receipt")
pos.printer_problem = lambda name: (time.sleep(1.5), None)[1]
app.printer_failed = None; app.hardware_tick()
app.printer_failed = "last receipt did not print: printer is offline"      # a receipt fails meanwhile
pos.printer_problem = slow
app.check_hardware(); pump()
end = time.time() + 3
while time.time() < end and app.hardware_probe is not None:
    root.update(); time.sleep(0.02)
pump(0.2)
check("the notice stays after the older answer comes", "last receipt did not print" in app.hardware_label.cget("text"),
      app.hardware_label.cget("text"))
app.printer_failed = None; app.check_hardware(); pump()

print("== round 3: Enter typed as fast as the digits is Total, not a scan")
reset(); totals = []
app.finish_sale = lambda: totals.append(app.current_input.get())
keys("100000", [0, 0.07, 0.07, 0.07, 0.07, 0.07]); time.sleep(0.07); app.entry.event_generate("<Return>"); pump(0.3)
check("1-0-0-0-0-0 and Enter, all 70 ms apart: Total of $1000.00, no scan", totals == ["1000.00"] and not popups,
      (totals, popups))
app.finish_sale = real_finish
reset()

print("== round 3: a display behind the printer is reconnected only after the worker found the printer")
restarts = []
real_restart = app.display.restart
app.display.restart = lambda link=None: (restarts.append(time.monotonic()), link and link.close(), False)[2]
app.settings["display"].update(enabled=True, kind="printer")
app.display.kind, app.display.printer = "printer", "EPSON PRINTER100"     # as apply_settings sets them
app.display.ser = None
pos.printer_problem = lambda name: (time.sleep(1.5), None)[1]
t0 = time.monotonic(); app.hardware_tick(); took = time.monotonic() - t0
check("hardware_tick does not open the printer on the register's thread", took < 0.3 and restarts == [], (took, restarts))
end = time.time() + 6                        # the fake printer takes 1.5 s per question (two questions)
while time.time() < end and not restarts:
    root.update(); time.sleep(0.02)
check("once the worker found the printer answering, the display is reconnected", len(restarts) == 1)
restarts.clear()
pos.printer_problem = lambda name: "EPSON PRINTER100 is offline"
app.hardware_tick(); pump(0.5)
check("while the printer is offline it is not tried at all", restarts == [])
pos.printer_problem = slow
app.display.restart = real_restart
app.settings["display"].update(kind="pole"); app.display.kind = "pole"
app.display.restart(); pump()

print("== round 3: two setup windows open at once")
hs = app.open_hardware_setup(); pump()
hs.start_wizard(); pump(); w = hs.wizard
hs.start_advanced(); pump()
hs.advanced.v["drawer.connection"].set(pos.DRAWER_CONNECTIONS["serial"]); hs.advanced.v["drawer.port"].set("COM9")
hs.advanced.v["drawer.enabled"].set(True)
hs.advanced.save(); pump()
check("Advanced Setup saved the drawer on COM9", app.settings["drawer"]["connection"] == "serial", hs.advanced.error.cget("text") if hs.advanced.win.winfo_exists() else "")
w.save(); pump()
check("the wizard's Save afterwards keeps that drawer", json.load(open(pos.SETTINGS_FILE))["drawer"]["connection"] == "serial"
      and app.settings["drawer"]["port"] == "COM9")
hs.start_advanced(); pump(); adv = hs.advanced
hs.start_wizard(); pump(); hs.wizard.new["drawer"]["enabled"] = False; hs.wizard.save(); pump()
check("a wizard save closes an open Advanced Setup (its form was out of date) and says so",
      not adv.win.winfo_exists() and "Advanced Setup was closed" in hs.result.cget("text"), hs.result.cget("text"))
hs.close(); pump()

print("== round 3: back to the display's printer after another printer was chosen")
hs = app.open_hardware_setup(); pump()
before = dict(app.settings["printer"])
hs.start_wizard(); pump(); w = hs.wizard
w.display_printer = before["name"]
w.new["display"].update(enabled=True, kind="printer", port="")
w.new["printer"].update(enabled=True, name="Microsoft Print to PDF", mode="text", chars=80)
w.new["drawer"].update(enabled=True, connection="printer")
w.save(); pump()
{b.cget("text"): b for b in w.buttons.winfo_children()}[f"Use '{before['name']}' as the receipt printer"].invoke(); pump()
check("its own saved printer settings come back (mode, paper, characters)", w.new["printer"] == dict(before, enabled=True),
      w.new["printer"])
check("and the cash drawer question is asked again", w.title.cget("text") == "Cash drawer", w.title.cget("text"))
w.cancel(); hs.close(); pump()

print("== round 4: a display behind the printer does not make the register wait for Windows")
real_send = pos.send_raw_to_printer
pos.send_raw_to_printer = lambda name, data: (time.sleep(1.0), real_send(name, data))[1]
link = pos.PrinterDisplayLink("EPSON PRINTER100")
jobs = len(printer.jobs)
t0 = time.monotonic(); link.write(b"\x0cA"); link.write(b"\x0cB"); took = time.monotonic() - t0
check("two screens written while Windows takes 1 s per job: no wait", took < 0.2, took)
check("both reach the printer", link.wait_sent(5) and len(printer.jobs) > jobs, printer.jobs[jobs:])
link.close(); pos.send_raw_to_printer = real_send

print("== round 4: the minute's check and a save do not ask Windows on the register's thread")
pos.printer_problem = lambda name: (time.sleep(1.5), None)[1]
pump(2)                                 # let a check started earlier finish
t0 = time.monotonic(); app.check_hardware(); took = time.monotonic() - t0
check("check_hardware returns at once while Windows takes 1.5 s", took < 0.3, took)
app.printer_failed = "last receipt did not print: printer is offline"
t0 = time.monotonic(); app.check_hardware(); took = time.monotonic() - t0
check("a failed receipt is in the header at once", took < 0.3 and "last receipt did not print" in app.hardware_label.cget("text"),
      (took, app.hardware_label.cget("text")))
end = time.time() + 5
while time.time() < end and app.hardware_probe is not None:
    root.update(); time.sleep(0.02)
pump(0.2)
check("and it stays after Windows answers", "last receipt did not print" in app.hardware_label.cget("text"))
app.printer_failed = None; app.check_hardware(); pump(0.1)
check("a receipt that printed again clears it at once", "last receipt" not in app.hardware_label.cget("text"))
pos.printer_problem = slow
end = time.time() + 5
while time.time() < end and app.hardware_probe is not None:
    root.update(); time.sleep(0.02)

print("== round 4: a barcode from a COM-port scanner goes where a keyboard scanner's would")
got = []
real_handle = app.handle_barcode
app.handle_barcode = lambda code: got.append(code)
dlg = tk.Toplevel(root); box = tk.Entry(dlg); box.pack(); btn = tk.Button(dlg, text="x"); btn.pack()
box.takes_barcode = True                # as the product form's barcode box is marked
entered = []
box.bind("<Return>", lambda e: entered.append(box.get()))
box.focus_force(); pump(0.3)
app.serial_barcode("0123456789012"); pump(0.1)
check("a product form's barcode box gets it, with Enter; not the cart", box.get() == "0123456789012"
      and entered == ["0123456789012"] and got == [], (box.get(), entered, got))
btn.focus_force(); pump(0.3)
app.serial_barcode("0123456789012"); pump(0.1)
check("another window in use without a text box: not added to the sale", got == [])
print("== round 5: a number box (Receive stock: cases) never gets a scanned barcode")
qty = tk.Entry(dlg); qty.pack(); qty_entered = []
qty.bind("<Return>", lambda e: qty_entered.append(qty.get()))
qty.focus_force(); pump(0.3)
app.serial_barcode("0123456789012"); pump(0.1)
check("the quantity box stays empty, nothing is submitted, nothing is added to the sale",
      qty.get() == "" and qty_entered == [] and got == [], (qty.get(), qty_entered, got))
dlg.destroy(); app.entry.focus_force(); pump(0.3)
app.serial_barcode("0123456789012"); pump(0.1)
check("the register in use: the item is added", got == ["0123456789012"], got)
app.handle_barcode = real_handle

print("== round 4: the wizard takes a keyboard scanner only if the register would")
t = 100.0
check("70 ms between digits: not a scan", not pos.looks_scanned([t + 0.07 * i for i in range(13)]))

check("20 ms between digits: a scan", pos.looks_scanned([t + 0.02 * i for i in range(13)]))

check("keys pressed by hand earlier do not spoil a later scan",
      pos.looks_scanned([t, t + 0.3, t + 0.6] + [t + 2 + 0.02 * i for i in range(13)]))
hs = app.open_hardware_setup(); pump()
hs.start_wizard(); pump(); w = hs.wizard
w.scanner_start(); pump()
now = time.monotonic()
w.scan_box.insert(0, "0123456789012")
w.scan_key_times = [now - 0.07 * (13 - i) for i in range(13)]
w.scanner_keyboard_done(); pump()
check("a slow keyboard run in the wizard is not accepted, and it says why",
      w.title.cget("text") == "Barcode scanner" and "more slowly than the register" in w.message.cget("text")
      and w.scan_box.get() == "" and w.scan_key_times == [], w.message.cget("text"))

print("== round 4: display auto-detect leaves the drawer's COM port alone")
real_ports = pos.list_serial_ports
pos.list_serial_ports = lambda: [("COM3", "USB serial"), ("COM9", "USB serial")]
w.new["drawer"].update(enabled=True, connection="serial", port="com9")
real_problem = pos.AutoSetupWizard.display_port_problem
pos.AutoSetupWizard.display_port_problem = staticmethod(lambda port: None)    # the ports are scanned on a lane
w.display_start(); app.wait_devices(); pump()
pos.AutoSetupWizard.display_port_problem = staticmethod(real_problem)
check("COM9 (the drawer's) is not tried as a display", "COM9" not in w.display_ports and "COM3" in w.display_ports,
      w.display_ports)
pos.list_serial_ports = real_ports
w.cancel(); hs.close(); pump()

print("== round 4: a customer screen left of the main screen, and one that is unplugged")
cs = pos.CustomerScreen(root, (-300, 0, 300, 200), 20); pump(0.3)
check("x = -300 puts it at -300 (not 300 from the right edge)", cs.win.winfo_rootx() == -300, cs.win.winfo_rootx())
cs.close()
cs = pos.CustomerScreen(root, (1366, 0, 400, 300), 20); pump(0.3)
check("on its screen: shown", cs.placed and not cs.moved, (cs.placed, cs.moved))
cs.win.geometry("+0+0"); pump(0.3)
check("moved by Windows onto the register's screen: hidden at once", cs.moved and cs.win.state() == "withdrawn",
      cs.win.state())
disp = app.display
saved = (disp.kind, disp.screen, disp.ser)
disp.kind, disp.screen, disp.ser = "screen", 2, cs
check("the display then counts as unplugged", disp.screen_gone() and disp.ser is None and "not connected" in disp.last_error)
disp.kind, disp.screen, disp.ser = saved
cs.close()

print("== round 6: Hardware Setup > Test for a COM-port scanner")
import queue as _q, threading as _th, types as _types
got = []
real_handle = app.handle_barcode
app.handle_barcode = lambda code: got.append(code)
saved_scanner = dict(app.settings["scanner"])
app.settings["scanner"].update(mode="serial", port="COM5")
hs = app.open_hardware_setup(); pump()
hs.test_scanner(); hs.win.focus_force(); pump(0.3)
app.serial_barcode("0123456789012"); pump(0.1)
check("the scan made while Hardware Setup is in front goes into the cart, and it says so",
      got == ["0123456789012"] and "went into the cart" in hs.result.cget("text"), (got, hs.result.cget("text")))
app.serial_barcode("0123456789012"); pump(0.1)
check("only that one test scan: the next one in Hardware Setup is not used", got == ["0123456789012"])
hs.close(); pump()
app.settings["scanner"].update(saved_scanner)

print("== round 6: a COM-port scan waits while a message box is open")
fake = pos.SerialScanner("COM5")
fake.opened.set(); fake.ser = object(); fake.announced = True
fake._thread = _th.Thread(target=time.sleep, args=(3,), daemon=True); fake._thread.start()
app.entry.focus_force(); pump(0.2)
seen_inside = []
def box(*args, **kwargs):
    fake.codes.put("0123456789012")
    app._poll_serial_scanner(fake)                  # the 100 ms timer fires under the box
    seen_inside.append((pos.message_box_open(), list(got)))
    return True
real_tk_box = pos._tk_messagebox
pos._tk_messagebox = _types.SimpleNamespace(askyesno=box)
app.serial_scanner = fake; got.clear()
pos.messagebox.askyesno("Unusual barcode", "Add it?")
pos._tk_messagebox = real_tk_box
check("while the box is open the barcode is not used", seen_inside == [(True, [])], seen_inside)
app._poll_serial_scanner(fake); pump(0.1)
check("once it is closed, it is", got == ["0123456789012"], got)
app.serial_scanner = None
app.handle_barcode = real_handle

print("== round 6: opening a scanner's COM port does not make the register wait")
real_serial = pos.serial
def slow_open(*args, **kwargs):
    time.sleep(1.5)
    raise OSError("the Bluetooth device does not answer")
pos.serial = _types.SimpleNamespace(Serial=slow_open)
app.settings["scanner"].update(mode="serial", port="COM7")
t0 = time.monotonic(); app.apply_scanner_settings(); took = time.monotonic() - t0
check("apply_scanner_settings returns at once while Windows takes 1.5 s to open the port", took < 0.3, took)
end = time.time() + 4
while time.time() < end and "COM7" not in app.scanner_label.cget("text"):
    root.update(); time.sleep(0.02)
check("then it says the scanner was not found, and keeps trying", "Scanner not found (COM7)" in app.scanner_label.cget("text")
      and app.scanner_retry_job is not None, app.scanner_label.cget("text"))
app.pause_serial_scanner(); pos.serial = real_serial
app.settings["scanner"].update(saved_scanner)
check("Bluetooth COM ports are recognised", pos.is_bluetooth_port("Standard Serial over Bluetooth link (COM7)")
      and not pos.is_bluetooth_port("USB-SERIAL CH340 (COM3)"))
hs = app.open_hardware_setup(); pump()
hs.start_wizard(); pump(); w = hs.wizard
real_ports = pos.list_serial_ports
pos.list_serial_ports = lambda: [("COM3", "USB-SERIAL CH340 (COM3)"), ("COM7", "Standard Serial over Bluetooth link (COM7)")]
real_problem = pos.AutoSetupWizard.display_port_problem
pos.AutoSetupWizard.display_port_problem = staticmethod(lambda port: None)
w.display_start(); app.wait_devices(); pump()
pos.AutoSetupWizard.display_port_problem = staticmethod(real_problem)
check("display auto-detect leaves Bluetooth ports out", w.display_ports == ["COM3"], w.display_ports)
pos.list_serial_ports = real_ports

print("== round 6: a save in Advanced Setup also moves the wizard's display printer")
w.display_printer = "OLD PRINTER"
w.new = json.loads(json.dumps(w.original))
s6 = json.loads(json.dumps(app.settings)); s6["display"].update(enabled=True, kind="printer")
hs.settings_saved(s6); pump()
check("the wizard now knows the display is behind the printer just saved", w.display_printer == s6["printer"]["name"]
      and not w.display_mismatch() if hasattr(w, "display_mismatch") else w.display_printer == s6["printer"]["name"],
      w.display_printer)
s6["display"].update(kind="pole"); hs.settings_saved(s6); pump()
check("and that it is not, after a save that moved it to a COM port", w.display_printer is None, w.display_printer)
w.cancel(); hs.close(); pump()

print("== round 6: showing the customer screen leaves the keyboard with the register")
app.entry.focus_force(); pump(0.3)
cs = pos.CustomerScreen(root, (1366, 0, 400, 300), 20); pump(0.4)
check("the price box still has the keyboard", root.focus_get() is app.entry, root.focus_get())
cs.close()

print("== round 7: no receipt printer, cash drawer on its own port")
opened = []
real_open_drawer = pos.open_drawer
pos.open_drawer = lambda settings, *a: opened.append(settings["drawer"]["port"])
saved_pr, saved_dr = dict(app.settings["printer"]), dict(app.settings["drawer"])
app.settings["printer"]["enabled"] = False
app.settings["drawer"].update(enabled=True, connection="serial", port="COM4")
popups.clear()
app.print_receipt({"products": [], "total_amount": 0}); app.wait_devices()
check("Print receipt still opens the drawer, and says so", opened == ["COM4"] and popups
      and "cash drawer was opened" in popups[-1][2], (opened, popups))
pos.open_drawer = real_open_drawer
app.settings["printer"].update(saved_pr); app.settings["drawer"].clear(); app.settings["drawer"].update(saved_dr)

print("== round 7: the COM-port scanner is still read while a product form waits for the person")
fake = pos.SerialScanner("COM5")
fake.opened.set(); fake.ser = object(); fake.announced = True
fake._thread = _th.Thread(target=time.sleep, args=(4,), daemon=True); fake._thread.start()
handled, depth = [], [0]
def form_like(code):                    # an unknown barcode: a product form waits (wait_window)
    depth[0] += 1; handled.append((code, depth[0]))
    if len(handled) == 1:
        fake.codes.put("0123456789012")         # the cashier scans again while the form is open
        end = time.time() + 1.0
        while time.time() < end: root.update(); time.sleep(0.01)
    depth[0] -= 1
real_handle = app.handle_barcode
app.handle_barcode = form_like
app.entry.focus_force(); pump(0.2)
app.serial_scanner = fake
fake.codes.put("4006381333931")
app._poll_serial_scanner(fake); pump(0.3)
end = time.time() + 2
while time.time() < end and len(handled) < 2:
    root.update(); time.sleep(0.01)
check("the second scan is read while the first one's form is still open", len(handled) == 2 and handled[1][1] == 2,
      handled)
app.serial_scanner = None; app.handle_barcode = real_handle; pump(0.2)

print("== round 7 (changed in phase 3): the minute's check reopens a display in the background, Bluetooth too")
listed, reconnects, restarts = [], [], []
real_ports, real_reconnect, real_restart = pos.list_serial_ports, app.display.reconnect, app.display.restart
pos.list_serial_ports = lambda: listed.append(1) or [("COM7", "Standard Serial over Bluetooth link (COM7)")]
app.display.reconnect = lambda done=None, startup=False: reconnects.append(1)
app.display.restart = lambda link=None: restarts.append(1) or False
saved_d = dict(app.settings["display"])
app.settings["display"].update(enabled=True, kind="pole", port="COM7")
app.display.ser = None; app.display.connecting = False
app.hardware_tick(); pump(0.1)
check("reconnected on the display's lane, not on the window's thread (no port list asked for either)",
      reconnects == [1] and restarts == [] and listed == [], (reconnects, restarts, listed))
app.display.connecting = True
app.hardware_tick(); pump(0.1)
check("not again while it is still connecting", reconnects == [1], reconnects)
app.display.connecting = False
pos.list_serial_ports, app.display.reconnect, app.display.restart = real_ports, real_reconnect, real_restart
app.settings["display"].clear(); app.settings["display"].update(saved_d)
app.display.restart(); pump(0.2)

print("== round 7: at start-up the register gets the keyboard after the customer screen is shown")
forced = []
real_focus_get, real_focus_force = root.focus_get, root.focus_force
root.focus_get = lambda: None
root.focus_force = lambda: forced.append(1)
cs = pos.CustomerScreen(root, (1366, 0, 400, 300), 20); pump(0.3)
root.focus_get, root.focus_force = real_focus_get, real_focus_force
check("the register window is made the active one", len(forced) >= 1, forced)
cs.close()

print("== round 7: a scanner stopped while Windows opens its port does not keep the port")
closed = []
class SlowPort:
    def __init__(self, *a, **k): time.sleep(0.3)
    def read(self, n=1): time.sleep(0.05); return b""
    in_waiting = 0
    def close(self): closed.append(1)
real_serial = pos.serial
pos.serial = _types.SimpleNamespace(Serial=SlowPort)
sc7 = pos.SerialScanner("COM5"); sc7.begin(); sc7.stop()
sc7._thread.join(2)
pos.serial = real_serial
check("the port is closed once it is open", closed == [1] and not sc7.running, closed)

print("== round 7: a scanner waiting to reconnect lets go of the port the drawer is tested on")
app.settings["scanner"].update(mode="serial", port="COM5")
app.scanner_retry_job = root.after(60000, lambda: None)
went_on = []
pos.free_port_for_drawer(app, "com5", lambda: went_on.append(1))
check("its retry is stopped, and the drawer test goes on", app.scanner_retry_job is None and went_on == [1])
app.settings["scanner"].update(saved_scanner)

print("== round 7: a customer screen that is dropped is closed")
cs = pos.CustomerScreen(root, (1366, 0, 400, 300), 20); pump(0.3)
disp = app.display
saved = (disp.kind, disp.ser)
disp.kind, disp.ser = "screen", cs
cs.moved = True
disp._screen(lambda: disp.ser.show("a", "b")); pump(0.1)
check("its window is gone", disp.ser is None and not cs.win.winfo_exists())
disp.kind, disp.ser = saved
check("no errors inside the app", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
