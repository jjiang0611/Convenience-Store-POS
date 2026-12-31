"""Run every test of the POS app and print a summary.

    python tests/run_all.py                 (tests the app file next to this folder)
    python tests/run_all.py path/to/app.py  (tests another copy, e.g. a backup)

Needs Python with Tkinter, plus reportlab for the PDF tests (pip install -r requirements.txt).
The tests open real (hidden) windows: on Linux without a screen they are started under
xvfb-run automatically if it is installed. They never touch your real data: every test
works in its own temporary folder, with a simulated customer display and printer.
"""
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "..", "FDisplay 8-27-26.py")

TESTS = [   # (file, seconds allowed)
    ("test_catalog.py", 90), ("test_scanner.py", 150), ("test_barcode_forms.py", 90),
    ("test_nopayment.py", 90), ("test_display.py", 90), ("test_idle_timing.py", 90),
    ("test_display_off.py", 120), ("test_monthly_backup.py", 90), ("test_products_backup.py", 60),
    ("test_single.py", 60), ("test_pdf_pagination.py", 400), ("test_reports.py", 200),
    ("test_monthly_live.py", 150), ("test_idle_hold.py", 100), ("test_display_window.py", 70),
    ("test_restart_display.py", 90), ("test_startup_display.py", 70), ("test_cases.py", 120),
    ("test_stock_removal.py", 120),
    ("test_dates.py", 60),
    ("test_sales_file.py", 90),
    ("test_hardware_status.py", 90),
    ("test_greeting.py", 120),
    ("test_store_name.py", 120),
    ("test_review_fixes.py", 150),
    ("test_device_lane.py", 60),
    ("test_printer_lane.py", 90),
    ("test_display_lane.py", 90),
    ("test_setup_lanes.py", 120),
    ("test_print_queue.py", 150),
    ("test_feedback.py", 120),
    ("test_error_log.py", 120),       # pos_errors.log: boxes, device outages, crashes, size cap        # the click and light of every press; Total without a box     # the Windows print queue watch and Hardware Setup > Status
    ("test_acceptance_slow.py", 240),   # a whole session with every device answering after 3 s
    ("test_sim_drawers.py", 120),
    ("test_sim_printers.py", 180),
    ("test_sim_scanners.py", 600),      # every simulated scanner model, 2-4 minutes
    ("test_sim_displays.py", 300),
]

def command(script):
    cmd = [sys.executable, "-u", os.path.join(HERE, script), APP]
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a", "-s", "-screen 0 1366x768x24"] + cmd
    return cmd

def main():
    print(f"Testing {APP}\n")
    env = dict(os.environ, POS_SRC=APP)
    failed = []
    for script, limit in TESTS:
        t0 = time.time()
        try:
            r = subprocess.run(command(script), capture_output=True, text=True, timeout=limit, env=env, cwd=HERE)
            ok, out = r.returncode == 0, r.stdout + r.stderr
        except subprocess.TimeoutExpired as e:
            ok, out = False, f"timed out after {limit} s\n{e.stdout or ''}"
        last = [l for l in out.strip().splitlines() if l.strip()][-1:] or [""]
        print(f"{'PASS' if ok else 'FAIL'}  {script:<26} {time.time() - t0:5.1f} s   {last[0][:70]}")
        if not ok:
            failed.append((script, out))
    print(f"\n{len(TESTS) - len(failed)} of {len(TESTS)} test files passed.")
    for script, out in failed:
        print(f"\n===== {script} =====\n{out[-3000:]}")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
