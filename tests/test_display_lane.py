"""The customer display's lane (real background threads, not sync_lanes): opening its port and
everything sent to it happen there, so a port that is slow to open (a Bluetooth display that is
switched off), slow to take bytes, or stalled never freezes the register."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(120, exit=True)
import importlib.util, os, sys, tempfile, threading, time, types, tkinter as tk
from tkinter import messagebox

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)
pos.display_off_allowed = lambda t: False
for name in ("showinfo", "showwarning", "showerror"):
    setattr(messagebox, name, lambda *a, **k: None)
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

slow = {"open": 0.0, "write": 0.0, "fail": False}
ports = []                          # every port opened, newest last
class Port:
    def __init__(self, device, **kw):
        time.sleep(slow["open"])    # Windows opening it (seconds for a Bluetooth port whose device is off)
        self.device, self.kw, self.writes, self.closed = device, kw, [], False
    def write(self, b):
        time.sleep(slow["write"])
        if slow["fail"]:
            raise OSError("the device does not recognize the command")
        self.writes.append(bytes(b))
    def flush(self): time.sleep(slow["write"])
    def close(self): self.closed = True
    def text(self): return b"".join(self.writes)
def Serial(device, **kw):
    port = Port(device, **kw); ports.append(port); return port
pos.serial = types.SimpleNamespace(Serial=Serial)

os.chdir(tempfile.mkdtemp())
root = tk.Tk(); root.geometry("1366x768+0+0")
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
def pump(t=0.1):
    end = time.time() + t
    while time.time() < end: root.update(); time.sleep(0.005)
def responsive_while(seconds):
    """Run the window for this long; the longest time it did not answer."""
    gaps, last = [], [time.monotonic()]
    def beat():
        now = time.monotonic(); gaps.append(now - last[0]); last[0] = now
        root.after(10, beat)
    job = root.after(10, beat); pump(seconds); root.after_cancel(job)
    return max(gaps) if gaps else 99
def status(): return app.display_status.cget("text")

print("== start-up: the display's port is opened in the background")
slow["open"] = 1.0
t0 = time.monotonic(); app = pos.POSApp(root); took = time.monotonic() - t0
check("the register opens at once while the port takes 1 s to open", took < 0.5, took)
check("the lower left says it is connecting", "Connecting to the customer display (COM3)" in status(), status())
check("the window keeps answering meanwhile (longest gap under 100 ms)", responsive_while(0.4) < 0.1)
check("connected once the port opened", app.wait_devices(5) and app.display.ser is ports[-1], ports)
check("the port has a write time limit (a stalled adapter cannot hang a write forever)",
      ports[-1].kw.get("write_timeout") == pos.DISPLAY_WRITE_TIMEOUT_S, ports[-1].kw)
check("the note is gone, the display was cleared", status() == "" and ports[-1].writes[:1] == [b"\x0c"],
      (status(), ports[-1].writes[:2]))

print("== a slow display: the register keeps answering, the newest screen is shown")
slow["open"], slow["write"] = 0.0, 0.15
port = ports[-1]; port.writes.clear()
t0 = time.monotonic()
for i in range(1, 7):
    app.current_input.set(f"{i}.00"); app.add_product()
took = time.monotonic() - t0
check("6 items rung up at once (each screen takes the display 0.45 s)", took < 0.3, took)
app.wait_devices(10)
shown = port.text()
check("the last item is on the display", b"$6.00" in shown.split(b"\x0c")[-1], shown[-60:])
check("screens still waiting were skipped (not all 6 were sent)", shown.count(b"\x0c") < 6, shown.count(b"\x0c"))
slow["write"] = 0.0

print("== a display that stops answering is dropped; the register carries on")
slow["fail"] = True
app.current_input.set("7.00"); app.add_product()
app.wait_devices(5); pump(0.1)
check("dropped, its port closed", app.display.ser is None and port.closed)
check("the lower left says it is not found", "Customer display not found on COM3" in status(), status())
check("the sale goes on", len(app.products) == 7)
slow["fail"] = False

print("== Restart Display, with a port that takes 1 s to open")
slow["open"] = 1.0
t0 = time.monotonic(); app.restart_display(); took = time.monotonic() - t0
check("the button returns at once", took < 0.2, took)
check("it says it is restarting", "Restarting the display" in status(), status())
check("the window keeps answering meanwhile", responsive_while(0.4) < 0.1)
app.wait_devices(5); pump(0.1)
check("restarted, the item of the sale in progress is back", app.display.ser is ports[-1]
      and b"$7.00" in ports[-1].text(), ports[-1].text()[-40:])
check("it says so", "Display restarted (COM3)" in status(), status())

print("== the minute's check reconnects in the background (a switched-off Bluetooth display)")
app.display._sent(app.display.ser, OSError("gone"))     # unplugged
count = len(ports)
slow["open"] = 1.5
t0 = time.monotonic(); app.hardware_tick(); took = time.monotonic() - t0
check("the check returns at once while the port takes 1.5 s", took < 0.3, took)
check("the window keeps answering meanwhile", responsive_while(0.4) < 0.1)
app.hardware_tick()
check("a second check does not start another connection", app.display.connecting)
app.wait_devices(5)
check("one connection, reconnected", len(ports) == count + 1 and app.display.ser is ports[-1], (len(ports), count))

print("== saving other settings while a connection is still being opened")
app.display._sent(app.display.ser, OSError("gone"))
slow["open"] = 0.8
app.display.reconnect()             # still opening COM3...
pump(0.1)
settings = pos.default_settings(); settings["display"]["port"] = "COM4"
t0 = time.monotonic(); app.apply_settings(settings); took = time.monotonic() - t0
check("saving returns at once", took < 0.3, took)
app.wait_devices(5); pump(0.1)
com3 = [p for p in ports if p.device == "COM3"][-1]
check("the display uses COM4", app.display.ser is ports[-1] and ports[-1].device == "COM4", [p.device for p in ports])
check("the COM3 port opened for the old settings was closed again", com3.closed)

print("== review 8: a port that opens but does not take the first bytes is not 'found'")
slow["fail"] = True
got = []
app.display.reconnect(done=got.append); app.wait_devices(5); pump(0.1)
check("Restart / the wizard's try is told it did not answer", got == [False] and app.display.ser is None, got)
check("and that port was closed again", ports[-1].closed)
slow["fail"] = False
got.clear(); app.display.reconnect(done=got.append); app.wait_devices(5); pump(0.1)
check("once it answers, it is found", got == [True] and app.display.ser is ports[-1], got)

print("== review 8: a customer screen (a window) is closed on the window's thread")
import threading
closed_on = []
class Screen(pos.CustomerScreen):
    def __init__(self): pass
    def close(self): closed_on.append(threading.current_thread() is threading.main_thread())
    def write(self, b): pass
app.display.ser = Screen()
app.display.reconnect(); app.wait_devices(5); pump(0.1)
check("reconnecting from a second screen to a port closes the screen here, not on the worker",
      closed_on == [True], closed_on)

print("== review 8: after a save, the scanner starts once the display let go of its old port")
before = app.display.ser
seen = []
real_scanner = app.apply_scanner_settings
app.apply_scanner_settings = lambda: seen.append(before.closed)
slow["write"] = 0.3
app.current_input.set("1.00"); app.add_product()        # the display is busy writing this
settings = pos.default_settings(); settings["display"]["port"] = "COM6"
app.apply_settings(settings); app.wait_devices(5); pump(0.1)
check("the scanner was started after the old port was closed", seen == [True], seen)
app.apply_scanner_settings = real_scanner
slow["write"] = 0.0

print("== closing the app with a stalled display waits at most a moment")
slow["open"], slow["write"] = 0.0, 10.0
app.current_input.set("1.00"); app.add_product()        # the display is now stuck on this write
pump(0.1)
t0 = time.monotonic(); app.on_close(); took = time.monotonic() - t0
check(f"the app closes within {pos.DISPLAY_CLOSE_WAIT_S} s and a bit", took < pos.DISPLAY_CLOSE_WAIT_S + 0.5, took)

check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
os._exit(0)                         # the stalled write is still sleeping in its daemon thread
