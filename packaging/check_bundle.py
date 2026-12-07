"""Sanity-check a PyInstaller build of Example POS before it is published.

    python packaging/check_bundle.py "dist/Example POS.exe" --windows

Exits with code 1 if anything is wrong. Uses only the standard library.

What it can and cannot see: file names inside a PyInstaller one-file build are
stored as plain text, so data files and DLLs can be checked here. Pure-Python
libraries (pyserial, reportlab...) are compressed inside the archive and are
covered by the "start it and make sure it stays running" step instead.
"""
import struct
import sys

path = sys.argv[1]
windows = "--windows" in sys.argv[2:]
data = open(path, "rb").read()
problems = []


def check(label, ok):
    print(("  ok    " if ok else "  FAIL  ") + label)
    if not ok:
        problems.append(label)


def contains(*names):
    """True if any spelling of the name is in the file (Windows builds use backslashes)."""
    return any(n.encode() in data for name in names for n in (name, name.replace("/", "\\")))


print(f"{path}: {len(data):,} bytes")

if windows:
    is_pe = data[:2] == b"MZ"
    check("is a Windows program", is_pe)
    if is_pe:
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        check("valid Windows (PE) header", data[pe:pe + 4] == b"PE\0\0")
        check("64-bit (x86-64)", struct.unpack_from("<H", data, pe + 4)[0] == 0x8664)
        # Subsystem 2 = GUI, 3 = console. 2 means --noconsole took effect.
        check("GUI program, no console window", struct.unpack_from("<H", data, pe + 24 + 68)[0] == 2)
    check("pywin32 printer module bundled (win32print)", contains("win32print"))
    # the DLL is named like pywintypes312.dll; plain "pywintypes" would also match PyInstaller's own hook script
    check("pywin32 core DLL bundled (pywintypes3xx.dll)", contains("pywintypes3"))

check("python-escpos data file bundled (escpos/capabilities.json)", contains("escpos/capabilities.json"))
check("Tkinter bundled (_tkinter)", contains("_tkinter"))
check("HTTPS support bundled (_ssl), needed for the barcode lookup", contains("_ssl"))
check("Tcl/Tk data bundled (init.tcl)", contains("init.tcl"))

if problems:
    print(f"\n{len(problems)} problem(s): this build is NOT good to publish.")
    sys.exit(1)
print("\nAll checks passed.")
