"""Press feedback and Total without a box: every button on the screen (and every choice, tick box
and list) clicks when touched and a pressed key lights up for a moment; a key typed on the
keyboard or keypad clicks and lights up its key on the screen; a barcode scanner's burst of keys
clicks at most once. Hardware Setup > Key sound switches the click off and on (saved). Total
saves the sale with no box to close: the total stays on the register with a 'Saved' line saying
what the customer display shows. The click itself is checked with a stand-in for Windows' winsound."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(120, exit=True)
import importlib.util, json, os, sys, tempfile, time, types, wave, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.display_off_allowed = lambda t: False
popups = []
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, (lambda n: lambda t, m, **k: popups.append((n, t, m)))(name))
messagebox.askyesno = lambda *a, **k: False
class Ser:
    def write(s, b): pass
    def flush(s): pass
    def close(s): pass
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: Ser())
pos.list_ports = None
clicks = []
pos.play_click = lambda: clicks.append(time.monotonic())
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

os.chdir(tempfile.mkdtemp())
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.005)
app = pos.POSApp(root); app.wait_devices(10); pump(0.3)
root.focus_force(); app.entry.focus_force(); pump(0.2)
def touch(widget):
    """A finger on the screen: the press (the click and the light come here), then what the
    release does (synthetic releases do not run a Tk button's command, so it is invoked)."""
    widget.event_generate("<ButtonPress-1>", x=5, y=5)
    if isinstance(widget, (tk.Button, tk.Checkbutton, tk.Radiobutton)):
        widget.invoke()
def lit(button): return button.cget("bg") == pos.PRESSED_BG
def heard(): pump(0.08); return len(clicks)

print("== a button touched on the screen clicks and lights up")
seven = app.key_buttons["7"]
before = heard(); touch(seven)
check("the 7 key lights up at once", lit(seven), seven.cget("bg"))
check("and clicks", heard() == before + 1, clicks)
check("the key still works (7 in the price box)", app.current_input.get() == "0.07", app.current_input.get())
pump(0.25)
check(f"it goes back to its colour after {pos.KEY_FLASH_MS} ms", seven.cget("bg") == pos.KEY and seven.cget("fg") == pos.TEXT,
      (seven.cget("bg"), seven.cget("fg")))
before = heard(); touch(app.key_buttons["Total"])
check("Total (a coloured button) clicks and lights up too", heard() == before + 1)
pump(0.25)
check("...and gets its green back", app.key_buttons["Total"].cget("bg") == pos.GREEN, app.key_buttons["Total"].cget("bg"))
app.clear_input(); popups.clear(); pump(0.1)
touch(seven); touch(seven); pump(0.25)
check("pressed twice fast: it still ends with its own colour", seven.cget("bg") == pos.KEY, seven.cget("bg"))
app.clear_input()

print("== buttons in other windows, choices and tick boxes click too")
hs = app.open_hardware_setup(); pump(0.2)
buttons = [w for w in hs.win.winfo_children() if isinstance(w, tk.Button)]
before = heard(); touch(buttons[0])
check("a Hardware Setup button clicks", heard() == before + 1)
adv = (hs.start_advanced(), hs.advanced)[1]; app.wait_devices(5); pump(0.2)
def find(w, kind):
    out = [w] if isinstance(w, kind) else []
    for c in w.winfo_children(): out += find(c, kind)
    return out
ticks = find(adv.win, tk.Checkbutton)
before = heard(); touch(ticks[0]); pump(0.05)
check("a tick box clicks", ticks and heard() == before + 1, len(ticks))
adv.cancel(); app.wait_devices(5); pump(0.1)

print("== Hardware Setup > Key sound")
check("it says the sound is on", hs.rows["sound"].cget("text").startswith("On:") and hs.sound_button.cget("text") == "Turn off",
      hs.rows["sound"].cget("text"))
hs.toggle_sound(); pump(0.1)
check("Turn off: saved in pos_settings.json, the row says Off",
      json.load(open(pos.SETTINGS_FILE))["sound"]["keys"] is False and hs.rows["sound"].cget("text").startswith("Off:"))
before = heard(); touch(seven); still_lights = lit(seven)
check("now a touch is silent, but the key still lights up", heard() == before and still_lights)
pump(0.25); app.clear_input()
hs.toggle_sound(); pump(0.1)
before = heard(); touch(seven)
check("Turn on: it clicks again", heard() == before + 1 and json.load(open(pos.SETTINGS_FILE))["sound"]["keys"] is True)
pump(0.25); app.clear_input()
s = pos.default_settings(); s["sound"]["keys"] = False
app.apply_settings(s); app.wait_devices(5)
check("a hardware save (Advanced Setup, the wizard) does not change the key sound", app.settings["sound"]["keys"] is True)
hs.close(); pump(0.1)

print("== keys typed on the keyboard or keypad")
app.entry.focus_force(); pump(0.1)
before = heard()
app.entry.event_generate("<KeyPress>", keysym="5"); pump(0.03)
check("a digit key clicks and lights up the 5 on the screen", lit(app.key_buttons["5"]) and heard() == before + 1,
      (app.key_buttons["5"].cget("bg"), len(clicks) - before))
check("and types it", app.current_input.get() == "0.05", app.current_input.get())
pump(0.25)
before = heard(); app.entry.event_generate("<KeyPress>", keysym="Escape"); pump(0.03)
check("Escape lights up C and clears", lit(app.key_buttons["C"]) and app.current_input.get() == "" and heard() == before + 1)
pump(0.25)
before = heard(); app.entry.event_generate("<KeyPress>", keysym="BackSpace")
check("Backspace (no key on the screen) clicks", heard() == before + 1)
pump(0.15)
scanned = []
app.handle_barcode = scanned.append          # what a scan leads to is tested elsewhere (test_scanner)
before = heard()
for ch in "012345678905":
    app.entry.event_generate("<KeyPress>", keysym=ch)
    root.update(); time.sleep(0.004)
app.entry.event_generate("<KeyPress>", keysym="Return"); pump(0.2)
check("a scanner's burst of 12 digits and Enter clicks at most once", heard() - before <= 1, len(clicks) - before)
check("the scan was still taken as a scan (nothing in the price box)",
      scanned == ["012345678905"] and app.current_input.get() == "", (scanned, app.current_input.get()))

print("== Total: no box to close")
for w in root.winfo_children():
    if isinstance(w, tk.Toplevel): w.destroy()
app.products.clear(); app.update_product_list(); popups.clear()
for ch in "449": app.button_press(ch)
app.add_product(); pump(0.1)
app.finish_sale(); pump(0.1)
check("no box (no 'Saved' message) after Total", not popups, popups)
check("the register keeps showing the sale's total in big letters", app.total_label.cget("text").endswith(": $4.49")
      and app.total_label.cget("text").startswith("Sale #"), app.total_label.cget("text"))
check("with a line: saved, and the customer display shows the total",
      app.sale_note.cget("text") == "Saved. The customer display shows TOTAL $4.49.", app.sale_note.cget("text"))
check("the cart is empty for the next customer", not app.products and app.product_list.size() == 0)
for ch in "100": app.button_press(ch)
app.add_product(); pump(0.05)
check("the next item: back to 'Total:' and the line goes", app.total_label.cget("text") == "Total: $1.00"
      and app.sale_note.cget("text") == "", (app.total_label.cget("text"), app.sale_note.cget("text")))
app.display._sent(app.display.ser, OSError("unplugged")); app.wait_devices(5)
app.finish_sale(); pump(0.1)
check("display unplugged: the line says to tell the customer the total",
      "customer display is not connected: tell the customer the total" in app.sale_note.cget("text"), app.sale_note.cget("text"))

print("== the click on Windows (a stand-in for winsound)")
played = []
pos.winsound = types.SimpleNamespace(SND_FILENAME=0x20000, SND_ASYNC=0x1, SND_NODEFAULT=0x2,
                                     PlaySound=lambda path, flags: played.append((path, flags)))
pos2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos2)     # its own play_click (not the test's)
pos2.winsound = pos.winsound
pos2.play_click()
path, flags = played[-1]
check("it plays a .wav file in the background (SND_ASYNC), never Windows' default sound",
      path.endswith(".wav") and flags & 0x1 and flags & 0x20000 and flags & 0x2, played)
with wave.open(path) as w:
    secs = w.getnframes() / w.getframerate()
check("the file is a short click (mono, 30 ms)", w.getnchannels() == 1 and 0.02 < secs < 0.05, secs)
pos2.winsound = types.SimpleNamespace(SND_FILENAME=0x20000, SND_ASYNC=0x1, SND_NODEFAULT=0x2,
                                      PlaySound=lambda path, flags: time.sleep(1.0))
fb = pos2.PressFeedback(); fb.attach(root)
t0 = time.monotonic(); fb.press(); took = time.monotonic() - t0
check("a sound card that hangs does not freeze the register (the click is on its own lane)", took < 0.05, took)
fb.close()

app.on_close()
check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
os._exit(0)
