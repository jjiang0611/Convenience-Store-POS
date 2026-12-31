import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import importlib.util, subprocess, sys
SRC = APP
spec = importlib.util.spec_from_file_location("pos", SRC)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
CHILD = ("import importlib.util as u;s=u.spec_from_file_location('pos',%r);m=u.module_from_spec(s);s.loader.exec_module(m);"
         "print('GOT' if m.acquire_single_instance_lock() else 'BLOCKED')" % SRC)
def child(): return subprocess.run([sys.executable, "-c", CHILD], capture_output=True, text=True).stdout.strip()

a = pos.acquire_single_instance_lock()
print("first  :", "GOT" if a else "BLOCKED");           assert a
print("second :", r := child());                        assert r == "BLOCKED"
a.close()                                               # first copy exits / crashes
print("after first exits:", r := child());              assert r == "GOT"
print("PASS")
