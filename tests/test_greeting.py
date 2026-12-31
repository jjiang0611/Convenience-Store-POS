"""The idle greeting can be changed (Hardware Setup > Idle greeting > Change): checked on a simulated
CD-7220 (tests/sim_displays.py), so what is checked is what the display really shows."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(120, exit=True)
import importlib.util, json, os, sys, tempfile, time, tkinter as tk
from tkinter import messagebox
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_displays as sim

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.display_off_allowed = lambda t: False      # the display is never blanked during the test
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, lambda *a, **k: None)
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

folder = tempfile.mkdtemp(); os.chdir(folder)
model = sim.CD7220()
sim.SerialBus([sim.PROLIFIC("COM3", model)]).install(pos)
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.01)
def shows(top, bottom, width=16):
    l = model.lines()
    return l[0][:width] == top.center(width)[:width] and l[1][:width] == bottom.center(width)[:width], l
def buttons(w):
    out, todo = {}, [w]
    while todo:
        x = todo.pop()
        for c in x.winfo_children():
            if isinstance(c, tk.Button): out[c.cget("text")] = c
            todo.append(c)
    return out

print("== nothing changed: the greeting is the one it always was")
app = pos.POSApp(root); pump(0.8)
app.display.show_welcome(); pump()
ok, l = shows("Welcome To", "EXAMPLE MART")
check("greeting on the display: Welcome To / EXAMPLE MART", ok, l)
check("no settings file was written by just starting", not os.path.exists(pos.SETTINGS_FILE))
hs = app.open_hardware_setup(); pump()
check("Hardware Setup has an 'Idle greeting' row with the greeting and a Change button",
      hs.rows["greeting"].cget("text") == "Welcome To\nEXAMPLE MART" and "Change" in buttons(hs.win))

print("== the editor")
hs.start_greeting(); pump()
dlg = hs.greeting
check("it opens with the current greeting", [v.get() for v in dlg.vars] == ["Welcome To", "EXAMPLE MART"])
check("the preview is cut to this display's 16 characters", dlg.preview.cget("text") == "[   Welcome To   ]\n[  EXAMPLE MART  ]", dlg.preview.cget("text"))
dlg.vars[0].set("Thanks for shopping!"); pump()
check("a line longer than the display (20 > 16) is refused, with the count in red",
      "Line 1 has 20 characters" in dlg.error.cget("text") and dlg.counts[0].cget("text") == "20 of 16"
      and dlg.counts[0].cget("fg") == pos.RED_HOVER, dlg.error.cget("text"))
dlg.save(); pump()
check("...and Save does not save it", dlg.win.winfo_exists() and not os.path.exists(pos.SETTINGS_FILE))
dlg.vars[0].set("Café Hours 9-5"); pump()
check("letters a display cannot show are refused", "Line 1: customer displays can only show" in dlg.error.cget("text")
      and "'é'" in dlg.error.cget("text"), dlg.error.cget("text"))
dlg.vars[0].set("  "); dlg.vars[1].set(""); pump()
check("both lines empty is refused", dlg.error.cget("text") == "Type at least one line.")

print("== try it on the display, then cancel")
dlg.vars[0].set("Thank You!"); dlg.vars[1].set("Come Again"); pump()
check("a good greeting: no error, preview centered", dlg.error.cget("text") == "" and
      dlg.preview.cget("text") == "[   Thank You!   ]\n[   Come Again   ]", dlg.preview.cget("text"))
buttons(dlg.win)["Show on display"].invoke(); pump()
ok, l = shows("Thank You!", "Come Again")
check("Show on display: the customer display shows it", ok, l)
dlg.cancel(); pump()
check("Cancel: nothing saved, the try is taken off the display", not os.path.exists(pos.SETTINGS_FILE)
      and not shows("Thank You!", "Come Again")[0], model.lines())
app.display.show_welcome(); pump()
ok, l = shows("Welcome To", "EXAMPLE MART")
check("the idle loop still shows the old greeting", ok, l)

print("== save")
hs.start_greeting(); pump(); dlg = hs.greeting
dlg.vars[0].set("  Thank You!  "); dlg.vars[1].set("Come Again")
buttons(dlg.win)["Save"].invoke(); pump()
saved = json.load(open(pos.SETTINGS_FILE))["display"]
check("saved in pos_settings.json (spaces trimmed)", (saved["greeting1"], saved["greeting2"]) == ("Thank You!", "Come Again"), saved)
ok, l = shows("Thank You!", "Come Again")
check("the display shows the new greeting at once (cart empty)", ok, l)
check("Hardware Setup shows it and says it was saved", hs.rows["greeting"].cget("text") == "Thank You!\nCome Again"
      and hs.result.cget("text").startswith("Saved."))
check("the hardware settings did not change", saved["port"] == "COM3" and saved["width"] == 16 and saved["protocol"] == "plain")
app.display.start_idle(); pump()
check("idle loop: date/time first", model.lines()[0][:16].strip() == pos.datetime.now().strftime("%m/%d/%Y"), model.lines())
app.display.show_welcome(); pump()
ok, l = shows("Thank You!", "Come Again")
check("then the new greeting", ok, l)

print("== during a sale")
for ch in "249": app.button_press(ch)
app.add_product(); pump()
hs.start_greeting(); pump(); dlg = hs.greeting
dlg.vars[0].set("Open 24 Hours"); dlg.vars[1].set("")
dlg.show(); pump()
dlg.save(); pump()
check("saving during a sale brings the item back, not the greeting",
      model.lines()[0][:16].strip() == "Item 1 x1" and model.lines()[1][:16].strip() == "$2.49", model.lines())
app.finish_sale(); pump()
app.display.show_welcome(); pump()
ok, l = shows("Open 24 Hours", "")
check("one line is allowed (the other stays empty)", ok, l)

print("== other ways of saving keep the greeting")
hs.start_advanced(); pump(); hs.advanced.save(); pump()
check("Advanced Setup's Save keeps it", json.load(open(pos.SETTINGS_FILE))["display"]["greeting1"] == "Open 24 Hours")
hs.start_greeting(); pump(); buttons(hs.greeting.win)["Standard greeting"].invoke(); pump()
check("Standard greeting puts the old text back in the boxes",
      [v.get() for v in hs.greeting.vars] == list(pos.DEFAULT_GREETING))
hs.greeting.cancel(); pump()
hs.close(); pump()

print("== after a restart")
app.on_close()
model.power_on()
root = tk.Tk(); root.geometry("1366x768+0+0")
root.report_callback_exception = lambda *exc: errors.append(exc)
app = pos.POSApp(root); pump(0.8)
app.display.show_welcome(); pump()
ok, l = shows("Open 24 Hours", "")
check("the saved greeting is used after the app is restarted", ok, l)

print("== a settings file with a greeting a display cannot show")
s = json.load(open(pos.SETTINGS_FILE))
s["display"]["greeting1"] = "Bienvenue à l'épicerie"; s["display"]["greeting2"] = "x" * 25
json.dump(s, open(pos.SETTINGS_FILE, "w"))
loaded, problem = pos.load_settings()
check("it falls back to the standard greeting, nothing else changes",
      (loaded["display"]["greeting1"], loaded["display"]["greeting2"]) == pos.DEFAULT_GREETING
      and loaded["display"]["port"] == "COM3" and problem is None, loaded["display"])
check("no errors inside the app", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
