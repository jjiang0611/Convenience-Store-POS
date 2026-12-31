"""DeviceLane: one background worker per device, so Windows or a device that does not answer
never freezes the register. Checked here on its own: jobs keep their order, answers come back on
the window's thread, a newer display screen replaces a waiting one, a drawer kick that waited
too long is not sent, an error comes back as an answer, and one stuck device holds up only its
own lane while the window keeps answering."""
import os as _os, sys as _sys
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import faulthandler; faulthandler.dump_traceback_later(60, exit=True)
import importlib.util, os, sys, tempfile, threading, time, tkinter as tk

spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
n = 0
def check(label, cond, detail=""):
    global n; n += 1
    print(("  ok   " if cond else "  FAIL ") + label + (f"   [{detail}]" if not cond and detail else ""))
    if not cond: sys.exit(1)

os.chdir(tempfile.mkdtemp())
root = tk.Tk()
errors = []
root.report_callback_exception = lambda *exc: errors.append(exc)
main = threading.current_thread()

print("== jobs run in order, in the background; answers come back on the window's thread")
lane = pos.DeviceLane(root, "printer")
ran, answers = [], []
def job(name, seconds=0.0):
    time.sleep(seconds)
    ran.append((name, threading.current_thread() is not main))
    return name.upper()
def done(result, error):
    answers.append((result, error, threading.current_thread() is main))
t0 = time.monotonic()
lane.run(job, "receipt", 0.3, done=done)
lane.run(job, "drawer", done=done)
took = time.monotonic() - t0
check("run() returns at once while the job takes 0.3 s", took < 0.05, took)
check("the lane is busy meanwhile", lane.busy())
check("everything is done in time", lane.wait_idle(5))
check("in the order given, not on the window's thread", ran == [("receipt", True), ("drawer", True)], ran)
check("the answers came back on the window's thread, in order",
      answers == [("RECEIPT", None, True), ("DRAWER", None, True)], answers)

print("== an error is an answer, and the lane goes on")
answers.clear()
def broken():
    raise OSError("the printer is offline")
lane.run(broken, done=done)
lane.run(job, "next", done=done)
lane.wait_idle(5)
check("the error is handed back", answers[0][0] is None and isinstance(answers[0][1], OSError)
      and "offline" in str(answers[0][1]), answers)
check("the next job still runs", answers[1] == ("NEXT", None, True), answers)

print("== display screens: a newer one replaces one still waiting")
display = pos.DeviceLane(root, "display")
shown, replaced = [], []
gate = threading.Event()
display.run(lambda: gate.wait(2) and shown.append("first"))      # the display is busy with a screen
end = time.monotonic() + 2
while display.waiting() and time.monotonic() < end: time.sleep(0.005)    # the worker took it up
for text in ("$1.00", "$2.00", "$3.00"):
    display.run(lambda t=text: shown.append(t), replace="screen",
                done=lambda r, e: replaced.append(type(e).__name__) if e else None)
check("only one screen is waiting", display.waiting() == 1, display.waiting())
gate.set()
display.wait_idle(5)
check("the newest screen is shown, the ones in between are not", shown == ["first", "$3.00"], shown)
check("the dropped ones were told", replaced == ["LaneTooLate", "LaneTooLate"], replaced)

print("== a drawer kick that waited too long is not sent")
kicks, told = [], []
gate = threading.Event()
lane.run(lambda: gate.wait(2))                 # the printer is busy (a long receipt)
lane.run(lambda: kicks.append("kick"), max_age=0.2, done=lambda r, e: told.append(e))
time.sleep(0.4); gate.set()
lane.wait_idle(5)
check("the late kick did not run", kicks == [], kicks)
check("and the caller was told why", len(told) == 1 and isinstance(told[0], pos.LaneTooLate), told)
kicks.clear(); told.clear()
lane.run(lambda: kicks.append("kick"), max_age=5, done=lambda r, e: told.append(e))
lane.wait_idle(5)
check("one in time is sent", kicks == ["kick"] and told == [None], (kicks, told))

print("== a stuck device holds up only its own lane; the window keeps answering")
stuck = pos.DeviceLane(root, "shared printer")
other = pos.DeviceLane(root, "pole display")
release = threading.Event()
stuck.run(lambda: release.wait(5))             # Windows does not answer about this printer
time.sleep(0.05)
got = []
other.run(lambda: "shown", done=lambda r, e: got.append(r))
gaps, last = [], [time.monotonic()]
def beat():
    now = time.monotonic(); gaps.append(now - last[0]); last[0] = now
    if len(gaps) < 40: root.after(10, beat)
root.after(10, beat)
end = time.monotonic() + 1.0
while time.monotonic() < end:
    root.update(); time.sleep(0.005)
check("the other device's job was done meanwhile", got == ["shown"], got)
check("the window answered every few ms (longest gap under 100 ms)", max(gaps) < 0.1, max(gaps))
check("the stuck lane says how long it has been waiting", 0.9 < stuck.stuck_for() < 2, stuck.stuck_for())
release.set()
check("it finishes once Windows answers", stuck.wait_idle(5) and stuck.stuck_for() == 0)

print("== review 8: the worker does not keep the last job (a window's closure) alive")
import gc, weakref
class Window: pass
w = Window(); ref = weakref.ref(w)
answered = []
lane.run(lambda: None, done=lambda r, e, w=w: answered.append(1))
check("answered", lane.wait_idle(5) and answered == [1])
del w; gc.collect()
check("once answered, the window can be freed (on the window's thread, not the worker's)", ref() is None)

print("== closing")
for l in (lane, display, stuck, other):
    l.close()
lane.run(lambda: kicks.append("after close"))
time.sleep(0.1)
check("nothing runs after close", "after close" not in kicks)
check("no errors inside the window", not errors, errors[:1])
print(f"ALL {n} CHECKS PASSED")
