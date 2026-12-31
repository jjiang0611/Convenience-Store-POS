"""The store's name and receipt lines can be changed (Hardware Setup > Store & receipt > Change): the
register's header and the receipt. Until they are changed, both are exactly as they always were."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(120, exit=True)
import importlib.util, json, os, sys, tempfile, time, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
popups = []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

printed = []
class Raw:
    def __init__(self, name): pass
    def text(self, t): printed.append(t)
    def cut(self): pass
    def cashdraw(self, pin): pass
    def open(self): pass             # OpenPrinter + StartDoc (Win32Raw opens on first use otherwise)
    def close(self): pass
pos.Win32Raw = Raw
pos.win32print = None            # no Windows printer list here: the printer is taken as installed
pos.check_printer = lambda name: None

os.chdir(tempfile.mkdtemp())
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def buttons(w):
    out, todo = {}, [w]
    while todo:
        x = todo.pop()
        for c in x.winfo_children():
            if isinstance(c, tk.Button): out.setdefault(c.cget("text"), []).append(c)
            todo.append(c)
    return out
def receipt():
    printed.clear()
    for ch in "249": app.button_press(ch)
    app.add_product(); app.finish_sale(); pump()
    app.print_last_receipt(); app.wait_devices(); pump()
    return "".join(printed)

print("== nothing changed: header and receipt as they always were")
app = pos.POSApp(root); pump(0.5)
check("header: EXAMPLE MART", app.store_label.cget("text") == "EXAMPLE MART")
r = receipt()
import re
OLD = ("EXAMPLE MART\n123 Main Street\nAnytown, NY, 12345\n(555) 555-0100\n----------------------\n"
       "Time of Transaction:\n<time>\n\n1 Item 1  $2.49\n$2.49 each\n----------------------\nTOTAL: $2.49\n\n"
       "All Purchases are final and cannot be\nsubject to returns or refunds\nThank you for shopping with us!\n")   # wrapped to 42, as before
stamp = lambda t: re.sub(r"\d\d-\d\d-\d{4} \d\d:\d\d:\d\d", "<time>", t)
check("the whole receipt is exactly as it always was", stamp(r) == OLD, stamp(r))
check("receipt_chunks without a name: the old first line",
      pos.receipt_chunks({"products": [], "total_amount": 0})[0] == "EXAMPLE MART\n")

print("== the editor")
hs = app.open_hardware_setup(); pump()
check("Hardware Setup has a 'Store name' row", hs.rows["store"].cget("text").startswith("EXAMPLE MART"))
hs.start_store(); pump(); dlg = hs.store
check("it opens with the current name", dlg.vars["name"].get() == "EXAMPLE MART")
dlg.vars["name"].set(""); pump()
check("an empty name is refused", dlg.error.cget("text") == "Type the store's name.")
dlg.vars["name"].set("Bodega Niño"); pump()
check("letters a receipt printer cannot print are refused", dlg.error.cget("text").startswith("Store name: Receipt printers can only show")
      and "'ñ'" in dlg.error.cget("text"), dlg.error.cget("text"))
dlg.vars["name"].set("A" * 33); pump()
check("more than 32 characters is refused, count in red", "33 characters" in dlg.error.cget("text")
      and dlg.counts["name"].cget("fg") == pos.RED_HOVER, dlg.error.cget("text"))
dlg.save(); pump()
check("...and not saved", dlg.win.winfo_exists() and not os.path.exists(pos.SETTINGS_FILE))
dlg.cancel(); pump()
check("Cancel changes nothing", app.store_label.cget("text") == "EXAMPLE MART" and not os.path.exists(pos.SETTINGS_FILE))

print("== save a new name")
hs.start_store(); pump(); dlg = hs.store
dlg.vars["name"].set("  Corner   Market  Deli ")
buttons(dlg.win)["Save"][0].invoke(); pump()
saved = json.load(open(pos.SETTINGS_FILE))
check("saved in pos_settings.json, spaces tidied", saved["store"]["name"] == "Corner Market Deli", saved.get("store"))
check("the header shows it at once", app.store_label.cget("text") == "Corner Market Deli")
check("Hardware Setup shows it and says it was saved", hs.rows["store"].cget("text").startswith("Corner Market Deli")
      and hs.result.cget("text").startswith("Saved."))
r = receipt()
check("the next receipt starts with the new name, the rest unchanged",
      r.startswith("Corner Market Deli\n123 Main Street\n") and "Thank you for shopping with us!" in r, r[:60])
print("== address, phone and the bottom lines")
hs.start_store(); pump(); dlg = hs.store
check("the editor shows the address, phone and bottom lines", dlg.vars["address1"].get() == "123 Main Street"
      and dlg.vars["phone"].get() == "(555) 555-0100" and dlg.vars["footer2"].get() == "Thank you for shopping with us!")
check("the preview is the receipt at the printer's 42 characters",
      dlg.preview.cget("text").startswith("Corner Market Deli\n123 Main Street") and
      "All Purchases are final and cannot be\nsubject to returns or refunds" in dlg.preview.cget("text"), dlg.preview.cget("text"))
dlg.vars["phone"].set("(212) 555-0100 ©"); pump()
check("a character the printer cannot print is refused, naming the line",
      dlg.error.cget("text").startswith("Phone: Receipt printers can only show"), dlg.error.cget("text"))
dlg.vars["phone"].set("(212) 555-0100"); dlg.vars["address1"].set("12 Main Street"); dlg.vars["address2"].set("")
dlg.vars["footer1"].set("Returns within 7 days with receipt"); dlg.vars["footer2"].set("See you soon!")
dlg.vars["footer2"].set("x" * 121); pump()
check("a bottom line over 120 characters is refused", dlg.error.cget("text").startswith("Bottom line 2: It has 121"), dlg.error.cget("text"))
dlg.vars["footer2"].set("See you soon!"); pump()
buttons(dlg.win)["Save"][0].invoke(); pump()
st = json.load(open(pos.SETTINGS_FILE))["store"]
check("all saved", st == {"name": "Corner Market Deli", "address1": "12 Main Street", "address2": "",
                          "phone": "(212) 555-0100", "footer1": "Returns within 7 days with receipt",
                          "footer2": "See you soon!"}, st)
check("Hardware Setup shows the name and address", hs.rows["store"].cget("text") == "Corner Market Deli\n12 Main Street, (212) 555-0100",
      hs.rows["store"].cget("text"))
r = stamp(receipt())
check("the receipt uses them; the empty city line is left off; items and total unchanged",
      r == "Corner Market Deli\n12 Main Street\n(212) 555-0100\n----------------------\nTime of Transaction:\n<time>\n\n"
           "1 Item 1  $2.49\n$2.49 each\n----------------------\nTOTAL: $2.49\n\nReturns within 7 days with receipt\nSee you soon!\n", r)
check("the hardware settings did not change", saved["display"]["port"] == "COM3" and saved["printer"]["name"] == "EPSON PRINTER100")

print("== other saves keep it; Standard name")
hs.start_advanced(); pump(); hs.advanced.save(); pump()
check("Advanced Setup's Save keeps the name", json.load(open(pos.SETTINGS_FILE))["store"]["name"] == "Corner Market Deli"
      and app.store_label.cget("text") == "Corner Market Deli")
hs.start_greeting(); pump(); hs.greeting.vars[0].set("Hello"); hs.greeting.save(); pump()
check("saving the greeting keeps the name", json.load(open(pos.SETTINGS_FILE))["store"]["name"] == "Corner Market Deli")
hs.start_store(); pump(); buttons(hs.store.win)["Standard text"][0].invoke(); pump()
check("Standard text puts every old line back", {k: v.get() for k, v in hs.store.vars.items()} == pos.DEFAULT_STORE)
hs.store.save(); pump()
r = receipt()
check("back to the standard text: the receipt is again exactly as it always was", stamp(r) == OLD, stamp(r))
hs.start_store(); pump(); hs.store.vars["name"].set("Corner Market Deli"); hs.store.save(); pump()
hs.close(); pump()

print("== saved text is never undone by the hardware windows")
def saved():
    f = json.load(open(pos.SETTINGS_FILE))
    return f["store"]["name"], f["display"]["greeting1"]
def shown():
    return app.store_label.cget("text"), app.display.greeting[0], app.settings["store"]["name"]
def change_text(name, greeting):
    hs.start_store(); pump(); hs.store.vars["name"].set(name); hs.store.save(); pump()
    hs.start_greeting(); pump(); hs.greeting.vars[0].set(greeting); hs.greeting.save(); pump()
hs = app.open_hardware_setup(); pump()
hs.start_wizard(); pump()
change_text("ACME MART", "Hi there")                     # saved while Auto-detect & Test is open
hs.wizard.save(); pump()
check("Auto-detect & Test's Save keeps a name and greeting saved while it was open",
      saved() == ("ACME MART", "Hi there") and shown() == ("ACME MART", "Hi there", "ACME MART"), (saved(), shown()))
hs.start_wizard(); pump()
change_text("BETA MART", "Hello")
hs.wizard.cancel(); pump()
check("Auto-detect & Test's Cancel keeps them too", saved() == ("BETA MART", "Hello")
      and shown() == ("BETA MART", "Hello", "BETA MART"), (saved(), shown()))
hs.start_advanced(); pump()
change_text("GAMMA MART", "Good day")                    # saved while Advanced Setup is open
hs.close(); pump()                                       # closing Hardware Setup cancels Advanced Setup
check("closing Hardware Setup with Advanced Setup open keeps them (header, greeting, file)",
      saved() == ("GAMMA MART", "Good day") and shown() == ("GAMMA MART", "Good day", "GAMMA MART"), (saved(), shown()))
r = receipt()
check("...and the next receipt prints the new name", r.startswith("GAMMA MART\n"), r[:30])
hs = app.open_hardware_setup(); pump()
hs.start_advanced(); pump()
hs.start_store(); pump(); hs.store.vars["address1"].set("1 New Road"); hs.store.save(); pump()
hs.advanced.save(); pump()
check("Advanced Setup's Save keeps an address saved while it was open",
      json.load(open(pos.SETTINGS_FILE))["store"]["address1"] == "1 New Road" and app.settings["store"]["address1"] == "1 New Road")
hs.start_store(); pump(); buttons(hs.store.win)["Standard text"][0].invoke(); hs.store.vars["name"].set("Corner Market Deli"); hs.store.save(); pump()
hs.close(); pump()

print("== after a restart")
app.on_close()
root = tk.Tk(); root.geometry("1366x768+0+0")
root.report_callback_exception = lambda *exc: errors.append(exc)
app = pos.POSApp(root); pump(0.5)
check("the saved name is in the header", app.store_label.cget("text") == "Corner Market Deli")
s = json.load(open(pos.SETTINGS_FILE)); s["store"]["name"] = "Ünïcode Störe"; json.dump(s, open(pos.SETTINGS_FILE, "w"))
loaded, problem = pos.load_settings()
check("a name in the file that cannot be printed falls back to the standard name",
      loaded["store"]["name"] == "EXAMPLE MART" and problem is None)
s = json.load(open(pos.SETTINGS_FILE)); del s["store"]["phone"]; s["store"]["footer1"] = 5; json.dump(s, open(pos.SETTINGS_FILE, "w"))
loaded, problem = pos.load_settings()
check("a missing or broken receipt line falls back to its standard text, the rest are kept",
      loaded["store"]["phone"] == "(555) 555-0100" and loaded["store"]["footer1"].startswith("All Purchases")
      and loaded["store"]["name"] == "EXAMPLE MART", loaded["store"])
check("no errors inside the app, no error pop-ups", not errors and not [p for p in popups if p[0] == "showerror"], (errors[:1], popups))
print(f"ALL {n} CHECKS PASSED")
