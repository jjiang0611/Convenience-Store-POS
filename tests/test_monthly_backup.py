import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import datetime as _dt, importlib.util, json, os, shutil, sys, tempfile, time, tkinter as tk
from tkinter import messagebox

SRC = APP
spec = importlib.util.spec_from_file_location("pos", SRC)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)

class FakeDT(_dt.datetime):
    _now = None
    @classmethod
    def now(cls, tz=None): return cls._now
def set_today(y, m, d): FakeDT._now = FakeDT(y, m, d, 9, 0, 0)
pos.datetime = FakeDT

work = tempfile.mkdtemp(); os.chdir(work)
pos.TRANSACTION_FILE = "tx.json"; pos.LAST_BACKUP_FILE = "last_backup.json"
popups, pdfs, errors = [], [], []
messagebox.showinfo = lambda t, m, **k: popups.append((t, m))
messagebox.showerror = lambda t, m, **k: errors.append((t, m))
pos.print_report = lambda txs, **k: pdfs.append(len(txs))
DATA = [{"id": 1, "datetime": "2026-11-20 10:00:00", "total_amount": 5.0, "payment_method": "EBT",
         "products": [{"name": "Item 1", "price": 5.0, "qty": 1}]}]
def write_data(): json.dump(DATA, open("tx.json", "w"))
def backups(): return sorted(f for f in os.listdir(".") if f.startswith("transactions_backup_"))
def reset_counters(): popups.clear(); pdfs.clear(); errors.clear()
def last(): return json.load(open("last_backup.json"))["last_backup_month"] if os.path.exists("last_backup.json") else None

def case(name, day, expect_backup, expect_files, expect_last):
    reset_counters(); set_today(*day); pos.monthly_backup_and_report()
    ok = (bool(popups) == expect_backup and bool(pdfs) == expect_backup and backups() == expect_files
          and last() == expect_last and not errors)
    print(f"{'ok ' if ok else 'BAD'} {name:<58} backup={'yes' if popups else 'no ':<3} files={backups()} marker={last()}")
    return ok

results = []
# no data file yet (fresh install): quietly do nothing, do NOT mark the month done
results.append(case("fresh install, no data file (Nov 11)", (2026, 11, 11), False, [], None))
write_data()
# THE FIX: first start of the month on a day that is NOT the 1st
results.append(case("first start this month is the 5th (was: skipped)", (2026, 12, 5), True, ["transactions_backup_2026-12.json"], "2026-12"))
assert json.load(open("transactions_backup_2026-12.json")) == DATA, "backup content differs from the data file"
results.append(case("same month again (Dec 20): no second backup", (2026, 12, 20), False, ["transactions_backup_2026-12.json"], "2026-12"))
results.append(case("next month, first start on the 3rd (Jan 3)", (2027, 1, 3), True, ["transactions_backup_2026-12.json", "transactions_backup_2027-01.json"], "2027-01"))
shutil.rmtree(work); os.makedirs(work); os.chdir(work); write_data()
results.append(case("original case still works: started on the 1st", (2026, 12, 1), True, ["transactions_backup_2026-12.json"], "2026-12"))
# marker file damaged -> treated as 'never backed up' -> backs up again rather than skipping
open("last_backup.json", "w").write("{not json")
results.append(case("marker file corrupt -> backs up (safe direction)", (2026, 12, 9), True, ["transactions_backup_2026-12.json"], "2026-12"))

# a failed backup must NOT be marked done, and must retry at the next start-up
os.remove("last_backup.json"); os.remove("transactions_backup_2026-12.json")
real_copy = shutil.copy
shutil.copy = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
reset_counters(); set_today(2026, 12, 9); pos.monthly_backup_and_report()
failed_ok = bool(errors) and last() is None and not popups
shutil.copy = real_copy
print(f"{'ok ' if failed_ok else 'BAD'} backup fails (disk full): error shown={bool(errors)}, month NOT marked done={last() is None}")
results.append(failed_ok)
results.append(case("...next start-up retries and succeeds", (2026, 12, 9), True, ["transactions_backup_2026-12.json"], "2026-12"))

# real start-up path: POSApp schedules it 500ms after the window opens
shutil.rmtree(work); os.makedirs(work); os.chdir(work); write_data(); reset_counters(); set_today(2026, 12, 17)
root = tk.Tk(); app = pos.POSApp(root)
end = time.time() + 1.2
while time.time() < end: root.update(); time.sleep(0.02)
ok = bool(popups) and backups() == ["transactions_backup_2026-12.json"]
print(f"{'ok ' if ok else 'BAD'} app start-up on Dec 17 triggers it by itself: popup={popups[0][1].splitlines()[0] if popups else None!r}")
results.append(ok)
print("\nRESULT:", "PASS" if all(results) else "FAIL"); sys.exit(0 if all(results) else 1)
