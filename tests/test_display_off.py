import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import importlib.util, time, types, tkinter as tk
from tkinter import messagebox
spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
import sys as _s2, os as _o2; _s2.path.insert(0, _o2.path.dirname(_o2.path.abspath(__file__)))
import sync_lanes; sync_lanes.install(pos)      # these checks are about what the display shows, not threading
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
messagebox.showinfo = lambda *a, **k: None
pos.DISPLAY_OFF_AFTER_MS = 1500; pos.IDLE_SCREEN_MS = 300   # short, for the test only
pos.DISPLAY_OFF_START_HOUR, pos.DISPLAY_OFF_END_HOUR = 0, 24     # any time of day counts, so the timing can be tested now

class Fake:
    def __init__(s): s.log = []
    def write(s, b): s.log.append("CLEAR" if b == b"\x0c" else "text:" + b.decode().strip())
    def flush(s): s.log.append("FLUSH")
    def close(s): s.log.append("CLOSE")
fake = Fake()
pos.serial = types.SimpleNamespace(Serial=lambda *a, **k: fake)

def pump(r, t):
    e = time.time() + t
    while time.time() < e: r.update(); time.sleep(0.02)

root = tk.Tk(); app = pos.POSApp(root); d = app.display
assert d.ser is fake and fake.log == ["CLEAR"]; print("0. opened display, cleared it once")

# 1) idle loop runs, then the display turns itself off after DISPLAY_OFF_AFTER_MS of no use
d.start_idle(); pump(root, 1.0)
assert any(l.startswith("text:Welcome") or "Welcome" in l for l in fake.log), fake.log
print("1. idle loop active before the timeout:", [l for l in fake.log if l.startswith("text:")][:3], "...")
pump(root, 1.2)
assert d.is_off and fake.log[-1] == "CLEAR", (d.is_off, fake.log[-3:])
n = len(fake.log); pump(root, 3.0)
assert len(fake.log) == n, "idle loop kept writing to a display that should be off: %s" % fake.log[n:]
print("   -> turned off after the timeout (last write = CLEAR) and stayed silent for 3s (loop stopped)")

# 2) a tap wakes it (existing handlers must keep working too)
app.entry.event_generate("<ButtonPress-1>", x=5, y=5); pump(root, 0.2)
assert not d.is_off and any(l.startswith("text:") and "/" in l for l in fake.log[n:]), fake.log[n:]
print("2. tap while off -> woke up, greeting back:", [l for l in fake.log[n:] if l.startswith("text:")][:2])
pump(root, 2.8)
assert d.is_off, "idle loop redraws must NOT keep postponing the off timer"
print("   -> and with no more activity it turned off again (loop redraws don't count as use)")

# 3) ringing an item while off wakes the display
for ch in "199": app.button_press(ch)
app.add_product(); pump(root, 0.1)
assert not d.is_off and ["text:Item 1 x1", "text:$1.99"] == [l for l in fake.log if l.startswith("text:")][-2:]
print("3. item rung up while off -> display on, showing the item")

# 4) key presses keep it on for longer than the timeout, and normal key handling still works
app.clear_input(); root.update(); app.entry.focus_force(); root.update()
t_end = time.time() + 3.2; digits = 0
while time.time() < t_end:
    app.entry.event_generate("<KeyPress>", keysym="1"); digits += 1; pump(root, 0.4)
    assert not d.is_off, "turned off while the cashier was typing"
print(f"4. {digits} key presses over 3.2s (> {pos.DISPLAY_OFF_AFTER_MS/1000}s timeout) -> stayed on; entry shows {app.current_input.get()!r}")
assert app.current_input.get() != "", "existing key binding stopped working"
pump(root, 2.0); assert d.is_off; print("   -> then off again 1.5s after the last key")

# 5) closing the window: blank, flush, release the port, destroy
assert root.protocol("WM_DELETE_WINDOW"), "close handler not installed"
app.on_close()
assert fake.log[-3:] == ["CLEAR", "FLUSH", "CLOSE"], fake.log[-4:]
assert d.ser is None
try: root.winfo_exists(); raise AssertionError("window still exists")
except tk.TclError: pass
d.shutdown(); d.shutdown(); n2 = len(fake.log); d.turn_off(); d.note_activity()
assert len(fake.log) == n2
print("5. window close -> CLEAR, FLUSH, CLOSE, window destroyed; calling shutdown again does nothing")
print("PASS")
