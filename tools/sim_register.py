"""Run the real register app with SIMULATED hardware, to try it without a pole display, receipt
printer, cash drawer or scanner plugged in.

    python tools/sim_register.py            (Windows: py tools\\sim_register.py)

A second window, "Virtual hardware", shows what the hardware would do:
  - the customer display (a Partner Tech CD-7220 on COM3, 20 characters per line),
  - the receipt paper of the printer "EPSON PRINTER100",
  - the cash drawer (plugged into the printer; it opens when the app kicks it),
  - a barcode scanner: type a barcode, or press a sample product, and it is "scanned".
You can also unplug the display or switch the printer to "out of paper" / "offline" to see
how the app copes.

The app keeps its files (settings, products, sales) in the folder sim_data next to this
file, never in the real store's folder, and the real printer and COM ports are never used.
These are simulations (tests/sim_displays.py, tests/sim_printers.py): they behave like the
real devices as far as the tests know, but they are not the real devices.

--control DIR: also run commands put in DIR as cmd_*.py files (used to drive the simulation
from a script); the output goes to the matching .out file.
"""
import argparse, glob, importlib.util, io, os, sys, time, traceback, tkinter as tk
from contextlib import redirect_stdout
from tkinter import ttk

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tests"))
import sim_displays
import sim_printers

SAMPLE_PRODUCTS = [   # sample catalog for the simulation (names and barcodes are only examples)
    ("049000028911", "Coca-Cola 2 Liter", 2.49, 24),
    ("3017620422003", "Nutella 13oz", 5.99, 10),
    ("028400090858", "Lays Classic 8oz", 4.29, 15),
    ("041196910759", "Spring Water 1 Liter", 1.25, 48),
    ("012000161155", "Orange Juice 52oz", 4.99, 6),
]
UNKNOWN_SAMPLE = "036000291452"      # not in the catalog: the app asks you to add it


def load_app(path):
    sim_printers.install()                 # fake Windows printing before the app is loaded
    spec = importlib.util.spec_from_file_location("pos_app", path)
    pos = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pos)
    if pos.Win32Raw is None:               # python-escpos not installed: the same bytes, simulated
        pos.Win32Raw = sim_printers.Win32Raw
    pos.monthly_backup_and_report = lambda *a, **k: ("skipped", None)   # no monthly files from the simulation
    pos.display_off_allowed = lambda t: False                             # the display is never blanked here
    return pos


class Bus(sim_displays.SerialBus):
    """COM ports whose cable can be pulled out."""
    def Serial(self, device, baudrate=9600, timeout=None, **kw):
        port = self.ports.get(device)
        if port is not None and getattr(port, "unplugged", False):
            raise OSError(f"could not open port '{device}': FileNotFoundError(2, 'The system cannot find "
                          "the file specified.', None, 2)")
        return super().Serial(device, baudrate, timeout, **kw)

    def comports(self):
        return [p for p in super().comports() if not getattr(self.ports[p.device], "unplugged", False)]


_write = sim_displays.FakeSerial.write
def _unpluggable_write(self, data):
    if getattr(self.port, "unplugged", False):
        raise OSError("WriteFile failed (PermissionError(13, 'The device does not recognize the command.', None, 22))")
    return _write(self, data)
sim_displays.FakeSerial.write = _unpluggable_write


class VirtualHardware:
    def __init__(self, root, app, pos, display, port, printer):
        self.app, self.pos, self.display, self.port, self.printer = app, pos, display, port, printer
        self.drawer_seen = printer.drawer_opened
        self.jobs_seen = -1
        win = self.win = tk.Toplevel(root)
        win.title("Virtual hardware")
        win.configure(bg="#e5e7eb", padx=12, pady=10)
        win.protocol("WM_DELETE_WINDOW", lambda: None)       # closing the app closes this too
        head = dict(font=("Arial", 12, "bold"), bg="#e5e7eb", anchor="w")
        note = dict(font=("Arial", 9), bg="#e5e7eb", fg="#4b5563", anchor="w")

        tk.Label(win, text="Customer display", **head).pack(fill="x")
        tk.Label(win, text=f"{display.name} on {port.device}, {display.baud} baud, {display.width} characters",
                 **note).pack(fill="x")
        self.lcd = tk.Label(win, font=("Courier New", 20, "bold"), bg="#06140c", fg="#34d399", padx=10, pady=6,
                            justify="left")
        self.lcd.pack(anchor="w", pady=(2, 2))
        self.plug = tk.Button(win, text="Unplug display", command=self.toggle_plug, font=("Arial", 9))
        self.plug.pack(anchor="w", pady=(0, 8))

        tk.Label(win, text="Cash drawer", **head).pack(fill="x")
        row = tk.Frame(win, bg="#e5e7eb"); row.pack(fill="x", pady=(2, 8))
        self.drawer = tk.Label(row, text="CLOSED", font=("Arial", 14, "bold"), width=16, bg="#9ca3af", fg="white")
        self.drawer.pack(side="left")
        tk.Button(row, text="Push drawer closed", command=self.close_drawer, font=("Arial", 9)).pack(side="left", padx=8)

        tk.Label(win, text="Barcode scanner", **head).pack(fill="x")
        tk.Label(win, text="Type a barcode and press Scan, or press a sample product:", **note).pack(fill="x")
        row = tk.Frame(win, bg="#e5e7eb"); row.pack(fill="x", pady=2)
        self.barcode = tk.Entry(row, font=("Arial", 12), width=18)
        self.barcode.pack(side="left")
        self.barcode.bind("<Return>", lambda e: self.scan_typed())
        tk.Button(row, text="Scan", command=self.scan_typed, font=("Arial", 10, "bold")).pack(side="left", padx=6)
        grid = tk.Frame(win, bg="#e5e7eb"); grid.pack(fill="x", pady=(2, 8))
        for i, (code, name, price, _) in enumerate(SAMPLE_PRODUCTS + [(UNKNOWN_SAMPLE, "New product (not in list)", None, 0)]):
            label = f"{name}" + (f"  ${price:.2f}" if price else "")
            tk.Button(grid, text=label, font=("Arial", 9), anchor="w", width=30,
                      command=lambda c=code: self.scan(c)).grid(row=i // 2, column=i % 2, sticky="w", padx=1, pady=1)

        tk.Label(win, text="Receipt printer", **head).pack(fill="x")
        row = tk.Frame(win, bg="#e5e7eb"); row.pack(fill="x")
        tk.Label(row, text=f"\"{printer.name}\" ({printer.brand} {printer.model.split(' queue')[0]}, "
                 f"{printer.paper} mm)  State:", **note).pack(side="left")
        self.state = ttk.Combobox(row, values=["ready", "paper_out", "offline", "paused"], width=10, state="readonly")
        self.state.set(printer.state)
        self.state.bind("<<ComboboxSelected>>", lambda e: self.set_printer_state())
        self.state.pack(side="left", padx=4)
        self.paper = tk.Text(win, font=("Courier New", 9), width=printer.columns + 2, height=24, bg="#fffdf5",
                             relief="flat", padx=6, pady=4)
        self.paper.pack(anchor="w", pady=(4, 0), fill="both", expand=True)
        self.held = tk.Label(win, text="", **note)
        self.held.pack(fill="x")
        self.tick()

    # --- the devices, shown
    def tick(self):
        lines = self.display.lines()
        self.lcd.config(text="\n".join(line.ljust(self.display.width)[:self.display.width] for line in lines[:2])
                        if not getattr(self.port, "unplugged", False) else " " * self.display.width + "\n")
        if self.printer.drawer_opened != self.drawer_seen:
            self.drawer_seen = self.printer.drawer_opened
            self.drawer.config(text="OPEN", bg="#16a34a")
        if len(self.printer.jobs) != self.jobs_seen:
            self.jobs_seen = len(self.printer.jobs)
            self.paper.config(state="normal")
            self.paper.delete("1.0", "end")
            for job in self.printer.jobs:
                self.paper.insert("end", job.text().rstrip("\n") + "\n")
                self.paper.insert("end", ("- - - - paper cut - - - -" if job.cut else "") + "\n\n")
            self.paper.see("end")
            self.paper.config(state="disabled")
        waiting = len(self.printer.held)
        self.held.config(text=f"{waiting} job(s) waiting in the Windows print queue" if waiting else "")
        self.win.after(150, self.tick)

    def toggle_plug(self):
        self.port.unplugged = not getattr(self.port, "unplugged", False)
        if self.port.unplugged and self.port.handle is not None:
            self.port.handle = None
        else:
            self.display.power_on()                  # plugged back in: the display starts blank
        self.plug.config(text="Plug display back in" if self.port.unplugged else "Unplug display")

    def close_drawer(self):
        self.drawer.config(text="CLOSED", bg="#9ca3af")

    def set_printer_state(self):
        state = self.state.get()
        if state == "ready":
            self.printer.release()                   # Windows sends the jobs that were waiting
        else:
            self.printer.state = state

    # --- a keyboard scanner: digits typed very fast into the register, then Enter
    def scan_typed(self):
        code = "".join(c for c in self.barcode.get() if c.isdigit())
        self.barcode.delete(0, "end")
        if code:
            self.scan(code)

    def scan(self, code):
        self.win.after(20, lambda: self._scan(code))     # after this button press has finished

    def _scan(self, code):
        entry = self.app.entry
        entry.focus_force()
        entry.update()
        for digit in code:
            entry.event_generate("<KeyPress>", keysym=digit)
        entry.event_generate("<KeyPress>", keysym="Return")


def seed(pos):
    if os.path.exists(pos.PRODUCTS_FILE):
        return
    products = []
    for code, name, price, stock in SAMPLE_PRODUCTS:
        products.append(pos.new_product(products, code, name, price, stock))
    pos.save_products(products)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", default=os.path.join(REPO, "FDisplay 8-27-26.py"))
    ap.add_argument("--data", default=os.path.join(REPO, "sim_data"), help="folder for the app's files")
    ap.add_argument("--control", help="folder of cmd_*.py files to run (drive the simulation from a script)")
    args = ap.parse_args()

    pos = load_app(os.path.abspath(args.app))
    os.makedirs(args.data, exist_ok=True)
    os.chdir(args.data)
    seed(pos)
    display = sim_displays.CD7220()
    port = sim_displays.PROLIFIC("COM3", display)
    Bus([port]).install(pos)
    machine = sim_printers.use(sim_printers.Machine(["epson_printer100"]))
    printer = machine.printer("EPSON PRINTER100")

    root = tk.Tk()
    first_start = not os.path.exists(pos.SETTINGS_FILE)
    app = pos.POSApp(root)
    sw = root.winfo_screenwidth()
    root.geometry(f"{min(1366, sw - 560)}x{min(768, root.winfo_screenheight() - 60)}+0+0")
    hw = VirtualHardware(root, app, pos, display, port, printer)
    hw.win.geometry(f"+{min(1366, sw - 560) + 8}+0")
    if first_start:
        root.after(900, app.offer_first_setup)
    if args.control:
        Control(args.control, root, app, pos, hw).poll()
    root.mainloop()


class Control:
    """Runs cmd_*.py files dropped in a folder, with helpers to press buttons and type."""
    def __init__(self, folder, root, app, pos, hw):
        self.folder, self.root = folder, root
        os.makedirs(folder, exist_ok=True)
        self.ns = dict(app=app, pos=pos, hw=hw, root=root, tk=tk, find=self.find, click=self.click,
                       keys=self.keys, windows=self.windows, fields=self.fields, set_field=self.set_field,
                       texts=self.texts, popup=self.popup)

    def windows(self):
        out = [self.root]
        todo = [self.root]
        while todo:
            for c in todo.pop().winfo_children():
                if isinstance(c, tk.Toplevel) and c.winfo_exists() and c.winfo_viewable():
                    out.append(c)
                todo.append(c)
        return out

    def widgets(self, top):
        todo, out = [top], []
        while todo:
            w = todo.pop(0)
            out.append(w)
            todo.extend(c for c in w.winfo_children() if not isinstance(c, tk.Toplevel))
        return out

    def find(self, text, kinds=None):
        """Widgets showing this text (exact, else starting with it), newest window first."""
        hits = []
        for top in reversed(self.windows()):
            for w in self.widgets(top):
                try:
                    t = str(w.cget("text"))
                except tk.TclError:
                    continue
                if t == text or t.replace("\n", " ") == text:
                    hits.insert(0, w)
                elif t.startswith(text):
                    hits.append(w)
        return hits

    def popup(self):
        """The message box on screen (Tk's own, not a Python widget): its text and buttons, or None."""
        tk_ = self.root.tk
        if not int(tk_.call("winfo", "exists", ".__tk__messagebox")):
            return None
        kids = tk_.splitlist(tk_.call("winfo", "children", ".__tk__messagebox"))
        msg = ".__tk__messagebox.msg"
        text = tk_.call(msg, "cget", "-text") if msg in kids else ""
        buttons = {}
        for w in kids:
            if tk_.call("winfo", "class", w) in ("Button", "TButton"):
                buttons[str(tk_.call(w, "cget", "-text")).replace("&", "")] = w
        return text, buttons

    def click(self, text, n=0):
        """Press a button (it runs just after this command ends, so a pop-up it opens does not block)."""
        pop = self.popup()
        if pop and text in pop[1]:
            self.root.after(50, lambda: self.root.tk.call(pop[1][text], "invoke"))
            return f"clicked {text!r} in the pop-up"
        w = [w for w in self.find(text) if hasattr(w, "invoke") or w.bind("<Button-1>")][n]
        if hasattr(w, "invoke"):
            self.root.after(50, w.invoke)
        else:
            self.root.after(50, lambda: w.event_generate("<Button-1>"))
        return f"clicked {text!r} in {w.winfo_toplevel().title()!r}"

    KEYSYMS = {".": "period", "+": "plus", "=": "equal", " ": "space", "-": "minus", "\n": "Return",
               ",": "comma", "/": "slash", "&": "ampersand", "'": "apostrophe", "(": "parenleft", ")": "parenright"}

    def keys(self, text, widget=None):
        w = widget or self.root.focus_get() or self.ns["app"].entry
        def press():
            for ch in text:
                w.event_generate("<KeyPress>", keysym=self.KEYSYMS.get(ch, ch))
        self.root.after(50, press)
        return f"typed {text!r} into {w.winfo_class()} in {w.winfo_toplevel().title()!r}"

    def fields(self, top=None):
        top = top or self.windows()[-1]
        return [w for w in self.widgets(top) if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox))]

    def set_field(self, i, value, top=None):
        w = self.fields(top)[i]
        if isinstance(w, ttk.Combobox) and str(w.cget("state")) == "readonly":
            w.set(value); w.event_generate("<<ComboboxSelected>>")
        else:
            w.delete(0, "end"); w.insert(0, value)
        return f"field {i} = {value!r}"

    def texts(self, top=None):
        top = top or self.windows()[-1]
        out = []
        for w in self.widgets(top):
            try:
                t = str(w.cget("text")).strip()
            except tk.TclError:
                continue
            if t:
                out.append(f"{w.winfo_class()}: {t}")
        return "\n".join(out)

    def poll(self):
        self.root.after(150, self.poll)      # first, so commands still run while a pop-up waits
        for path in sorted(glob.glob(os.path.join(self.folder, "cmd_*.py"))):
            code = open(path, encoding="utf-8").read()
            os.remove(path)
            buf = io.StringIO()
            try:
                with redirect_stdout(buf):
                    exec(compile(code, path, "exec"), self.ns)
            except Exception:
                buf.write(traceback.format_exc())
            open(path[:-3] + ".out", "w", encoding="utf-8").write(buf.getvalue() or "ok\n")


if __name__ == "__main__":
    main()
