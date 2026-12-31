import os as _os, sys as _sys  # which app file to test: POS_SRC, else the first argument, else the one next to tests/
APP = _os.environ.get("POS_SRC") or (_sys.argv[1] if len(_sys.argv) > 1 else _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "FDisplay 8-27-26.py"))
import datetime as _dt, importlib.util, json, os, tempfile
from tkinter import messagebox
spec = importlib.util.spec_from_file_location("pos", APP)
pos = importlib.util.module_from_spec(spec); spec.loader.exec_module(pos)
class FakeDT(_dt.datetime):
    @classmethod
    def now(cls, tz=None): return cls(2026, 12, 5, 9, 0, 0)
pos.datetime = FakeDT; os.chdir(tempfile.mkdtemp())
pos.TRANSACTION_FILE = "tx.json"; pos.LAST_BACKUP_FILE = "last.json"; pos.print_report = lambda t, **k: None
msgs = []; messagebox.showinfo = lambda t, m, **k: msgs.append(m)
json.dump([{"id": 1, "datetime": "2026-11-20 10:00:00", "total_amount": 5.0, "products": []}], open("tx.json", "w"))
# 1) with a product file
p = pos.new_product([], "049000028911", "Cola", 1.25, 9); pos.save_products([p])
pos.monthly_backup_and_report()
print("files:", sorted(f for f in os.listdir(".") if "backup" in f))
assert os.path.exists("products_backup_2026-12.csv") and os.path.exists("transactions_backup_2026-12.json")
assert open("products_backup_2026-12.csv", "rb").read() == open("products.csv", "rb").read()
assert "products_backup_2026-12.csv" in msgs[-1] and "transactions_backup_2026-12.json" in msgs[-1]
print("1) products.csv is copied with the monthly backup, byte for byte; both names are in the message")
# 2) without a product file (a register that never scanned)
for f in os.listdir("."): os.remove(f)
json.dump([{"id": 1, "datetime": "2026-11-20 10:00:00", "total_amount": 5.0, "products": []}], open("tx.json", "w"))
msgs.clear(); pos.monthly_backup_and_report()
assert not any(f.startswith("products_backup") for f in os.listdir(".")) and "products" not in msgs[-1]
print("2) no product file -> no products backup, and the message does not mention one\nPASS")
