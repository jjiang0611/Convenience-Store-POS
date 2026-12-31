"""Receipt printers of many brands, simulated (tests/sim_printers.py): for every model the real
Auto-detect & Test wizard is run with a simulated person who answers from what came out of the
virtual printer, the settings are saved, and real receipts are printed and checked. Also Advanced
Setup, the default settings on EPSON PRINTER100, and printers that are offline / out of paper.

These are SIMULATIONS of the printers and of Windows printing (win32print / GDI). The real GDI
path is exercised on the Windows build machine (.github/workflows/build-windows.yml)."""
import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(170, exit=True)
import importlib.util, json, os, re, sys, tempfile, time, types, tkinter as tk
from tkinter import messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_printers as sim
sim.install()                       # before the app is loaded: it imports win32print at the top

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # the wizard's answers for every model, not threading (threads: test_setup_lanes.py)
os.chdir(tempfile.mkdtemp())
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
popups = []
messagebox.showinfo = lambda t, m, **k: popups.append(("info", t, m))
messagebox.showwarning = lambda t, m, **k: popups.append(("warning", t, m))
messagebox.showerror = lambda t, m, **k: popups.append(("error", t, m))
messagebox.askyesno = lambda t, m, **k: False
class Ser:
    def write(s, b): pass
    def flush(s): pass
    def close(s): pass
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: Ser())
pos.list_ports = None               # no COM ports: the wizard's display, drawer and scanner steps are skipped

n, failed = 0, []
KEEP_GOING = os.environ.get("SIM_KEEP_GOING") == "1"    # list every failure instead of stopping at the first
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond:
        failed.append(label)
        if not KEEP_GOING: sys.exit(1)

print("== the receipt-printer commands")
if pos.Win32Raw is None:
    pos.Win32Raw = sim.Win32Raw
    print("  (python-escpos is not installed here: the stand-in with the same bytes as python-escpos 3.1 is used)")
else:
    same = sim.real_escpos_bytes()
    check("the real python-escpos is used, against the virtual win32print", pos.Win32Raw.__module__.startswith("escpos"))
    check("the stand-in sends exactly the bytes of the real python-escpos (text, cut, drawer)",
          all(real == mine for real, mine in same.values()), same)

# ---------------------------------------------------------------- receipts and checks
def tx(items):
    products = [{"id": i + 1, "name": name, "price": price, "qty": qty} for i, (name, price, qty) in enumerate(items)]
    return {"id": 1, "datetime": "2026-12-23 10:00:00", "products": products,
            "total_amount": sum(p["price"] * p["qty"] for p in products)}

RECEIPTS = {
    "short names": tx([("Cola 12 oz", 1.25, 2), ("Gum", 0.99, 1)]),
    "long names": tx([("Organic Extra Virgin Olive Oil Cold Pressed Imported From Italy 1 Liter", 12.99, 1),
                      ("Cafe Bustelo Espresso Style Dark Roast Ground Coffee 10 oz Brick", 5.49, 3),
                      ("Doritos Nacho Cheese Flavored Tortilla Chips Party Size", 5.99, 2)]),
    "a word longer than the paper": tx([("Supercalifragilisticexpialidocious-Assorted-Candy-Mega-Pack", 7.50, 1),
                                        ("Milk", 3.99, 1)]),
    "many items": tx([(f"Item {i} " + "with a longer name " * (i % 3), round(0.5 + i * 0.37, 2), 1 + i % 4)
                      for i in range(60)]),
}
STAMP = re.compile(r"\d\d-\d\d-\d{4} \d\d:\d\d:\d\d")

def receipt_problems(printer, job, t, chars, mode):
    """Everything wrong with a printed receipt (an empty list if it is right)."""
    bad = []
    expected = STAMP.sub("<time>", "".join(pos.receipt_chunks(t)))
    printed = STAMP.sub("<time>", job.text())
    if not job.readable or job.unknown or job.leftover:
        bad.append(f"garbled/unreadable (garbled={job.garbled}, unknown={job.unknown[:3]}, leftover={job.leftover!r}, pt={job.smallest_pt})")
    if "".join(expected.split()) != "".join(printed.split()):
        bad.append("the wording changed")
    longest_word = max(len(w) for w in expected.split())
    if longest_word <= chars and " ".join(expected.split()) != " ".join(printed.split()):
        bad.append("words were split or joined")
    widest = max(len(line) for line in job.lines)
    if widest > chars or (printer.receipt and widest > printer.columns):
        bad.append(f"a line is {widest} characters wide (paper: {chars} set, {printer.columns} on the printer)")
    if job.wrapped or job.clipped:
        bad.append(f"the printer had to break {job.wrapped} lines / cut off {job.clipped} characters")
    total = re.findall(r"TOTAL: \$(\d+\.\d\d)", printed)
    if total != [f"{t['total_amount']:.2f}"]:
        bad.append(f"total {total} instead of {t['total_amount']:.2f}")
    should_cut = printer.cutter and (mode == "receipt" or (printer.driver == "gdi" and printer.receipt))
    if job.cut != should_cut:
        bad.append(f"paper cut: {job.cut}, expected {should_cut}")
    return bad

def print_receipts(label, printer, expect_mode, expect_chars, drawer_pin=None):
    for name, t in RECEIPTS.items():
        mark, opened, before = printer.mark(), printer.drawer_opened, len(popups)
        app.print_receipt(t); app.wait_devices()
        errors = [p for p in popups[before:] if p[0] == "error"]
        jobs = printer.since(mark)
        check(f"{label}: receipt with {name} printed as one job, no error", len(jobs) == 1 and not errors, (jobs, errors))
        if not jobs:
            continue
        bad = receipt_problems(printer, jobs[0], t, expect_chars, expect_mode)
        check(f"{label}: receipt with {name}: same words, fits the paper, right total, cut={jobs[0].cut}", not bad,
              "; ".join(bad) + "\n" + jobs[0].text()[:1500])
        if drawer_pin:
            check(f"{label}: the cash drawer opened with the receipt (pin {drawer_pin})", printer.drawer_opened == opened + 1)

# ---------------------------------------------------------------- Tk helpers and the simulated person
def pump(t=0.0):
    end = time.time() + t
    while True:
        root.update()
        if time.time() >= end: break
        time.sleep(0.01)
def wizard_buttons(w):
    """Every button of the wizard's current step (some steps put them in rows of frames)."""
    out, todo = [], list(w.buttons.winfo_children())
    while todo:
        x = todo.pop(0)
        if isinstance(x, tk.Button):
            out.append(x)
        else:
            todo[:0] = x.winfo_children()
    return out
def press(w, prefix):
    b = next((b for b in wizard_buttons(w) if b.cget("text").startswith(prefix)), None)
    if b is None:
        raise AssertionError(f"no button '{prefix}' in step '{w.title.cget('text')}': {[x.cget('text') for x in wizard_buttons(w)]}")
    b.invoke()

class Person:
    """Answers the wizard truthfully from what the virtual printers printed."""
    def __init__(self, machine, target, paper):
        self.m, self.target, self.paper = machine, machine.printer(target) if target else None, paper
        self.mark = machine.mark()
        self.opened = self.before = self.target.drawer_opened if self.target else 0
        self.slips_elsewhere, self.seen = [], []

    def decide(self, title, msg, labels):
        has = lambda prefix: any(l.startswith(prefix) for l in labels)
        if title == "Auto-detect & Test":
            return "Start"
        if title == "Receipt printer":
            if msg.startswith("How wide"):
                return "80 mm" if self.paper == 80 else "58 mm"
            if msg.startswith("A test slip was sent"):
                new = self.m.since(self.mark)
                self.mark = self.m.mark()
                for name in new:
                    if self.target is None or name != self.target.name:
                        self.slips_elsewhere.append(name)
                jobs = new.get(self.target.name, []) if self.target else []
                ruler = ("1234567890" * 8)[:int(re.search(r"line of (\d+) numbers", msg).group(1))]
                if not jobs or not jobs[-1].readable or "If you can read this," not in jobs[-1].lines:
                    self.seen.append("nothing/garbled")
                    return "No / nothing"
                if ruler in [line.strip() for line in jobs[-1].lines]:
                    self.seen.append("yes")
                    return "Yes"
                self.seen.append(f"{len(ruler)} did not fit")
                return "Numbers"
            if "could not print" in msg:
                self.seen.append("could not print")
                return "Next"
            if "printers that make files" in msg:
                self.seen.append("only file printers")
            return "No receipt printer"         # nothing found / nothing came out right
        if title == "Cash drawer":
            if msg.startswith("Where is the cash drawer"):
                return "It plugs into the printer" if self.target and self.target.receipt else "No cash drawer"
            if "Did the drawer open?" in msg:     # the drawer is plugged into the target printer, on pin 2
                opened, self.opened = self.target.drawer_opened, self.target.drawer_opened
                return "Yes, it opened" if opened > self.before else "No"
            for choice in ("No cash drawer", "Skip", "Next"):
                if has(choice):
                    return choice
        if title == "Save these settings?":
            return "Save"
        for choice in ("Skip", "No customer display", "No scanner", "Next"):
            if has(choice):
                return choice
        raise AssertionError(f"the person does not know what to do: {title} / {msg} / {labels}")

def run_wizard(machine, target, paper):
    pos.save_settings(pos.default_settings())
    app.apply_settings(pos.default_settings())
    setup = app.open_hardware_setup()
    setup.start_wizard()
    w = setup.wizard
    person = Person(machine, target, paper)
    for _ in range(60):
        pump()
        if not w.win.winfo_exists():
            break
        title, msg = w.title.cget("text"), w.message.cget("text")
        labels = [b.cget("text") for b in wizard_buttons(w)]
        person.before = person.opened
        press(w, person.decide(title, msg, labels))
    else:
        raise AssertionError("the wizard did not finish")
    setup.close()
    pump()
    return person

def slip_ok(printer, job, chars):
    ruler = ("1234567890" * 8)[:chars]
    return job.readable and ruler in [l.strip() for l in job.lines] and not job.clipped and not job.wrapped

# ---------------------------------------------------------------- the app
pc = sim.use(sim.Machine(["epson_printer100", "hp_laserjet"], default="HP LaserJet Pro M404-M405 PCL 6"))
root = tk.Tk(); root.geometry("1366x768+0+0")
check("no pos_settings.json yet", not os.path.exists(pos.SETTINGS_FILE))
app = pos.POSApp(root)
pump(0.3)

print("== default settings (no pos_settings.json) on the store's EPSON PRINTER100")
check("the defaults: EPSON PRINTER100, receipt commands, 80 mm, 42 characters, drawer on pin 2",
      (app.settings["printer"], app.settings["drawer"]["pin"]) ==
      ({"enabled": True, "name": "EPSON PRINTER100", "mode": "receipt", "paper": 80, "chars": 42}, 2))
check("Windows' printers are listed receipt printers first, the default next, file printers last",
      pos.list_printers() == ["EPSON PRINTER100", "HP LaserJet Pro M404-M405 PCL 6", "Fax", "Microsoft Print to PDF",
                              "Microsoft XPS Document Writer", "OneNote (Desktop)"], pos.list_printers())
epson = pc.printer("EPSON PRINTER100")
print_receipts("EPSON PRINTER100 (defaults)", epson, "receipt", 42, drawer_pin=2)
app.products = [{"id": 1, "name": "Cola 12 oz", "price": 1.25, "qty": 3}, {"id": 2, "name": "Whole Milk 1 gal", "price": 3.99, "qty": 1}]
mark = epson.mark(); app.finish_sale(); app.print_last_receipt(); app.wait_devices()
jobs = epson.since(mark)
check("a real sale (Total, then Print Receipt) prints its receipt with the right total",
      len(jobs) == 1 and "TOTAL: $7.74" in jobs[0].lines and jobs[0].cut, [j.lines for j in jobs])
check("nothing went to the office printer or to a file printer",
      all(not p.jobs for p in pc.printers if p is not epson) and not pc.dialogs)
check("still no pos_settings.json (printing does not create it)", not os.path.exists(pos.SETTINGS_FILE))
app.settings["printer"]["name"] = "epson printer100"        # typed in other letters: Windows does not mind
mark = epson.mark(); before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
check("a printer name in other upper/lower case still prints (receipt commands need the exact spelling)",
      len(epson.since(mark)) == 1 and len(popups) == before, popups[before:])
app.settings["printer"]["name"] = "EPSON PRINTER100"

# ---------------------------------------------------------------- every model through the wizard
print("== Auto-detect & Test, then receipts, for every model")
SCENARIOS = [   # (model, paper the person says, expected mode, expected characters per line, other printers)
    ("epson_tm_t88vi", 80, "receipt", 42, ["hp_laserjet"]),
    ("epson_tm_t20iii", 80, "receipt", 42, ["hp_laserjet"]),
    ("star_tsp143_star", 80, "text", 42, ["hp_laserjet"]),
    ("star_tsp100_raster", 80, "text", 42, []),
    ("star_tsp143_escpos", 80, "receipt", 42, ["hp_laserjet"]),
    ("bixolon_srp350iii", 80, "receipt", 42, []),
    ("citizen_cts310ii", 80, "receipt", 42, ["hp_laserjet"]),
    ("xprinter_xp58", 58, "receipt", 32, ["hp_laserjet"]),
    ("xprinter_xp58", 80, "receipt", 32, []),          # the person picks the wrong paper: narrower until it fits
    ("generic_pos80_text_only", 80, "receipt", 42, []),
    ("hp_laserjet", 80, "text", 42, []),               # the store's only printer is an office printer
    ("epson_printer100", 80, "receipt", 42, ["hp_laserjet"]),
]
results = {}
for key, paper, mode, chars, others in SCENARIOS:
    label = f"{sim.MODELS[key]['brand']} {sim.MODELS[key]['model']}" + (" [said 80 mm]" if key == "xprinter_xp58" and paper == 80 else "")
    pc = sim.use(sim.Machine([key] + others, default=sim.MODELS[others[0]]["name"] if others else None))
    target = pc.printer(key)
    person = run_wizard(pc, target.name, paper)
    got = app.settings["printer"]
    check(f"{label}: the wizard chose it with {mode} mode, {chars} characters per line ({[s for s in person.seen if isinstance(s, str)]})",
          got == {"enabled": True, "name": target.name, "mode": mode, "paper": paper, "chars": chars}, got)
    saved = json.load(open(pos.SETTINGS_FILE))["printer"]
    check(f"{label}: saved in pos_settings.json", saved == got, saved)
    check(f"{label}: no test slip went to another printer, no Save-as window opened",
          not person.slips_elsewhere and not pc.dialogs, (person.slips_elsewhere, pc.dialogs))
    drawer = app.settings["drawer"]
    if mode == "receipt":
        check(f"{label}: the cash drawer in the printer was found on pin 2", drawer["enabled"] and drawer["connection"] == "printer" and drawer["pin"] == 2, drawer)
    print_receipts(label, target, mode, chars, drawer_pin=2 if mode == "receipt" else None)
    results[label] = "passed"

print("== Advanced Setup with each model's correct values")
ADVANCED = [(k, m, p, c) for k, p, m, c, _ in SCENARIOS if not (k == "xprinter_xp58" and p == 80)]
for key, mode, paper, chars in ADVANCED:
    label = f"{sim.MODELS[key]['brand']} {sim.MODELS[key]['model']}"
    pc = sim.use(sim.Machine([key, "hp_laserjet"] if key != "hp_laserjet" else [key]))
    target = pc.printer(key)
    app.apply_settings(pos.default_settings())
    setup = app.open_hardware_setup(); setup.start_advanced(); adv = setup.advanced; pump()
    def all_widgets(w):
        for c in w.winfo_children():
            yield c
            yield from all_widgets(c)
    listed = [v for w in all_widgets(adv.win) if w.winfo_class() == "TCombobox" for v in w.cget("values")]
    check(f"{label}: the printer is in the form's list", target.name in listed, listed)
    adv.v["display.enabled"].set(False)
    adv.v["printer.enabled"].set(True)
    adv.v["printer.name"].set(target.name.lower() if key == "bixolon_srp350iii" else target.name)
    adv.v["printer.mode"].set(pos.PRINTER_MODES[mode])
    adv.v["printer.paper"].set(str(paper))
    adv.v["printer.chars"].set(str(chars))
    mark = target.mark()
    adv.test_printer()
    slip = target.since(mark)
    check(f"{label}: Print test slip: readable, the {chars} numbers on one line",
          adv.error.cget("text").startswith("Test slip sent") and len(slip) == 1 and slip_ok(target, slip[0], chars),
          (adv.error.cget("text"), [j.lines for j in slip]))
    adv.save(); pump()
    check(f"{label}: saved with these values" + (" (name typed in lower case: saved as Windows spells it)" if key == "bixolon_srp350iii" else ""),
          app.settings["printer"] == {"enabled": True, "name": target.name, "mode": mode, "paper": paper, "chars": chars},
          app.settings["printer"])
    print_receipts(label + " (Advanced)", target, mode, chars, drawer_pin=2 if mode == "receipt" else None)
    setup.close(); pump()
    results[label + " (Advanced Setup)"] = "passed"

# ---------------------------------------------------------------- printers that are not ready
print("== a printer that is offline / out of paper shows an error instead of crashing")
pc = sim.use(sim.Machine(["epson_offline"]))
off = pc.printer("epson_offline")
person = run_wizard(pc, off.name, 80)
check("wizard: the offline printer cannot print, the person is told why, and it ends with no printer",
      person.seen.count("could not print") == 1 and app.settings["printer"]["enabled"] is False, person.seen)
check("wizard: nothing was left waiting in the Windows queue (no surprise slips later)", not off.held, off.held)
for mode in ("receipt", "text"):
    s = pos.default_settings(); s["printer"].update(name=off.name, mode=mode); app.apply_settings(s)
    before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
    new = popups[before:]
    check(f"Print Receipt on an offline printer ({mode}): an error box that says it is offline",
          len(new) == 1 and new[0][0] == "error" and "is offline" in new[0][2], new)
    check(f"... and the receipt is not queued to come out later", not off.held and not off.jobs)
setup = app.open_hardware_setup(); setup.test_printer(); pump()
check("Hardware Setup > Test on an offline printer: says it could not print, and why",
      "could not be printed" in setup.result.cget("text") and "offline" in setup.result.cget("text"), setup.result.cget("text"))
setup.close()
off.release()
before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
check("switched on again: the receipt prints", len(off.jobs) == 1 and len(popups) == before)

pc = sim.use(sim.Machine(["epson_printer100"]))
epson = pc.printer("EPSON PRINTER100")
app.apply_settings(pos.default_settings())
for state, words in (("paper_out", "out of paper"), ("use_offline", "Use Printer Offline"), ("paused", "paused"),
                     ("door_open", "cover open")):
    epson.state = state
    before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
    new = popups[before:]
    check(f"printer {state.replace('_', ' ')}: error box says '{words}', nothing queued",
          len(new) == 1 and new[0][0] == "error" and words in new[0][2] and not epson.held, new)
epson.release()
pc = sim.use(sim.Machine(["hp_laserjet"]))
hp = pc.printer("hp_laserjet"); hp.reported = sim.PRINTER_STATUS["offline"]
s = pos.default_settings(); s["printer"].update(name=hp.name, mode="text"); app.apply_settings(s)
before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
check("a network printer that Windows wrongly shows as Offline (SNMP) still gets the receipt",
      len(popups) == before and len(hp.jobs) == 1, popups[before:])
s = pos.default_settings(); s["printer"]["name"] = "EPSON PRINTER200"; app.apply_settings(s)
before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
check("a printer name that is not installed: error box says so", len(popups) == before + 1 and "not installed" in popups[-1][2], popups[before:])

# ---------------------------------------------------------------- file printers (PDF, XPS, OneNote, Fax)
print("== Microsoft Print to PDF and the other file printers")
pc = sim.use(sim.Machine([]))       # a computer with no paper printer: only Windows' own file printers
person = run_wizard(pc, None, 80)
check("wizard: file printers are not tried (no Save-as window), the person is told there is no paper printer",
      not pc.dialogs and not any(p.jobs for p in pc.printers) and app.settings["printer"]["enabled"] is False
      and "only file printers" in person.seen, (pc.dialogs, person.seen))
before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
check("Print Receipt with no printer: says none is set up", popups[before:] == [("info", "Receipt", "No receipt printer is set up.\nChoose one in Hardware Setup.")], popups[before:])
pdf = pc.printer("ms_pdf")
out = os.path.abspath("receipt-check.pdf")
pos.print_text_lines(pdf.name, ["Example POS check", "1234567890" * 4], output_file=out)
check("print_text_lines to Microsoft Print to PDF with a file name: the file is made, no window", os.path.exists(out) and not pc.dialogs and open(out, "rb").read(4) == b"%PDF")
s = pos.default_settings(); s["printer"].update(name=pdf.name, mode="text"); app.apply_settings(s)
pc.dialog_answer = os.path.abspath("saved-receipt.pdf")
before = len(popups); app.print_receipt(RECEIPTS["long names"]); app.wait_devices()
check("chosen by hand: a receipt to PDF opens Windows' Save-as window and is saved there",
      len(pc.dialogs) == 1 and os.path.exists(pc.dialog_answer) and len(popups) == before and
      not receipt_problems(pdf, pdf.jobs[-1], RECEIPTS["long names"], 42, "text"), popups[before:])
pc.dialog_answer = None
before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
check("... and pressing Cancel in that window gives an error box, not a crash", len(popups) == before + 1 and popups[-1][0] == "error", popups[before:])
s["printer"]["mode"] = "receipt"; app.apply_settings(s)
before = len(popups); app.print_receipt(RECEIPTS["short names"]); app.wait_devices()
check("receipt commands to a PDF printer: Windows refuses them, shown as an error box", len(popups) == before + 1 and popups[-1][0] == "error", popups[before:])
results["Microsoft Print to PDF (and XPS, OneNote, Fax)"] = "passed"
results["EPSON TM-T88V offline / out of paper / paused / not installed"] = "passed"

print("\n== summary")
for label, result in results.items():
    print(f"  {result:7} {label}")
root.destroy()
if failed:
    print(f"\n{len(failed)} of {n} checks FAILED.")
    sys.exit(1)
print(f"\nAll {n} checks passed.")
