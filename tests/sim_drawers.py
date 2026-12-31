"""Virtual cash drawers for the tests, with the receipt printers and COM ports they hang on.

Nothing here touches real hardware. It stands in for:

  * Windows' printer API (win32print, pywintypes, win32ui, win32con), so the REAL python-escpos
    Win32Raw class runs unchanged and its bytes land in a virtual receipt printer. The printer
    decodes the ESC/POS byte stream itself (it knows nothing about the app), and a drawer in its
    DK socket opens only when the printer receives a drawer-kick pulse for the pin the drawer's
    cable is wired to, long enough to fire the solenoid.
  * pyserial (serial.Serial and serial.tools.list_ports), with COM ports described the way
    Windows describes them. A drawer with its own USB-serial / RS-232 interface opens only when
    its open code arrives at its own speed. Like on Windows, a COM port can be opened by only one
    program at a time.

Every drawer counts how many times it opened (drawer.opens).

Use:
    import sim_drawers as sim
    sim.install()                       # before the app (and python-escpos) is imported
    machine = sim.Machine(); sim.use(machine)
    pos.serial, pos.list_ports = sim.serial_module, sim.list_ports_module   # after loading the app
"""
import os
import sys
import threading
import time
import types

# ======================================================================================
# The drawers
# ======================================================================================
class PrinterDrawer:
    """A drawer whose RJ11/RJ12 cable goes into the receipt printer's DK (drawer kick) socket.
    The printer drives the drawer's solenoid with a 24 V pulse on connector pin 2 or pin 5;
    which one fires this drawer depends on how its cable is wired."""
    kind = "printer"

    def __init__(self, model, pin, min_pulse_ms=50, locked=False):
        self.model, self.pin, self.min_pulse_ms = model, pin, min_pulse_ms
        self.locked = locked        # locked with its key: the solenoid fires, the drawer stays shut
        self.opens = 0
        self.pulses = []            # every (pin, on_ms) the printer put on the DK socket

    def pulse(self, pin, on_ms):
        self.pulses.append((pin, on_ms))
        if pin == self.pin and on_ms >= self.min_pulse_ms and not self.locked:
            self.opens += 1

    def __repr__(self):
        return f"<{self.model}: printer DK socket, pin {self.pin}, opened {self.opens}x>"


class SerialDrawer:
    """A drawer with its own interface (USB-serial adapter or RS-232 cable) on a COM port.
    It opens when its open code arrives at its own speed; at another speed the bytes arrive
    garbled and nothing happens."""
    kind = "serial"

    def __init__(self, model, code, baudrate=9600):
        self.model, self.code, self.baudrate = model, bytes(code), baudrate
        self.opens = 0
        self.buffer = b""
        self.received = []          # every (baudrate, bytes) that reached the interface

    def receive(self, data, baudrate):
        self.received.append((baudrate, bytes(data)))
        if baudrate != self.baudrate:
            self.buffer = b""
            return
        self.buffer += bytes(data)
        while self.code in self.buffer:
            self.opens += 1
            self.buffer = self.buffer[self.buffer.index(self.code) + len(self.code):]
        self.buffer = self.buffer[-(len(self.code) - 1):] if len(self.code) > 1 else b""

    def __repr__(self):
        return f"<{self.model}: own port, code {list(self.code)} at {self.baudrate} baud, opened {self.opens}x>"


class PoleDisplay:
    """A simple 2-line customer display (standard command set) so the wizard's display step
    has something real to find. It only tells whether a text is shown clearly."""

    def __init__(self, model="Pole display", baudrate=9600, width=20):
        self.model, self.baudrate, self.width = model, baudrate, width
        self.screen = b""

    def receive(self, data, baudrate):
        if baudrate != self.baudrate:
            self.screen = b"\xff"                   # garbage on the screen
            return
        data = bytes(data)
        if b"\x0c" in data:
            data = data[data.rindex(b"\x0c") + 1:]
            self.screen = b""
        self.screen += data

    def shows(self, text):
        clean = not any(c in self.screen for c in (0x1b, 0x1f, 0xff)) and b"!#" not in self.screen
        lines = [l.strip() for l in self.screen.split(b"\r\n")]
        return clean and any(text.encode() in l and len(l) <= self.width for l in lines)


# ======================================================================================
# The receipt printers
# ======================================================================================
def parse_escpos(data):
    """Decode an ESC/POS byte stream the way a receipt printer does.
    Returns (printed text, drawer pulses [(pin, on_ms)], cuts, unknown commands)."""
    text, pulses, unknown = bytearray(), [], []
    cuts, i, n = 0, 0, len(data)
    while i < n:
        b = data[i]
        if b == 0x1B and i + 1 < n:                          # ESC
            c = data[i + 1]
            if c in b"@2":
                i += 2
            elif c == ord("p") and i + 4 < n:                # ESC p m t1 t2: drawer kick pulse
                m, t1, t2 = data[i + 2], data[i + 3], data[i + 4]
                if m in (0, 48):
                    pulses.append((2, t1 * 2))
                elif m in (1, 49):
                    pulses.append((5, t1 * 2))
                else:
                    unknown.append(bytes(data[i:i + 5]))
                i += 5
            elif c in b"tdJ!EaM-G3RVe{" and i + 2 < n:
                if c in b"dJe":
                    text += b"\n" * (data[i + 2] if c in b"de" else 1)
                i += 3
            else:
                unknown.append(bytes(data[i:i + 2]))
                i += 2
        elif b == 0x1D and i + 1 < n:                        # GS
            c = data[i + 1]
            if c == ord("V"):
                m = data[i + 2] if i + 2 < n else 0
                i += 4 if m in (65, 66, 97, 98) else 3
                cuts += 1
            elif c in b"!BHfhwk" and i + 2 < n:
                i += 3
            elif c in b"LW" and i + 3 < n:
                i += 4
            else:
                unknown.append(bytes(data[i:i + 2]))
                i += 2
        elif b == 0x10 and i + 4 < n and data[i + 1] == 0x14 and data[i + 2] == 1:   # DLE DC4 1 m t
            m, t = data[i + 3], data[i + 4]
            pulses.append((2 if m == 0 else 5, t * 100))
            i += 5
        elif b in (0x0A, 0x0D) or 0x20 <= b < 0x7F:
            if b != 0x0D:
                text.append(b)
            i += 1
        else:
            unknown.append(bytes([b]))
            i += 1
    return text.decode("ascii"), pulses, cuts, unknown


class Job:
    def __init__(self, name, datatype):
        self.name, self.datatype = name, datatype
        self.data = bytearray()
        self.lines = []             # for a job printed through the Windows driver (GDI)
        self.text, self.pulses, self.cuts, self.unknown = "", [], 0, []


class VirtualPrinter:
    """A receipt printer installed in Windows under `name`.
    language "escpos": raw jobs are ESC/POS (Epson TM, Bixolon, Citizen, most generic printers).
    language "starline": a Star printer in Star Line mode; raw ESC/POS comes out as garbage and
    its own drawer command is BEL (drawer 1 = pin 2) or FS (drawer 2 = pin 5).
    Jobs printed through the Windows driver (normal printing) can make the driver kick the drawer
    at the end of each document, if that option is turned on in the driver (driver_kick)."""

    def __init__(self, name, language="escpos", dk=None, driver_kick=False):
        self.name, self.language, self.dk, self.driver_kick = name, language, dk, driver_kick
        self.jobs = []

    def finish(self, job):
        self.jobs.append(job)
        if job.datatype == "RAW":
            if self.language == "escpos":
                job.text, job.pulses, job.cuts, job.unknown = parse_escpos(bytes(job.data))
            else:
                job.text = "(garbled)" if b"\x1b" in job.data or b"\x1d" in job.data else bytes(job.data).decode("ascii", "replace")
                job.pulses = [(2, 100) for b in job.data if b == 0x07] + [(5, 100) for b in job.data if b == 0x1C]
        else:
            job.text = "\n".join(job.lines)
            if self.driver_kick:
                job.pulses = [(self.dk.pin if self.dk else 2, 200)]
        for pin, ms in job.pulses:
            if self.dk is not None:
                self.dk.pulse(pin, ms)

    @property
    def kicks(self):
        return [p for job in self.jobs for p in job.pulses]


# ======================================================================================
# The computer: installed printers and COM ports
# ======================================================================================
class Port:
    """A COM port Windows lists. `device` is what is plugged into it (or None);
    `held_by` is another program that has it open (or None)."""

    def __init__(self, name, description, hwid, device=None, held_by=None):
        self.name, self.description, self.hwid = name, description, hwid
        self.device, self.held_by = device, held_by
        self.holder = None          # the app's own open Serial, if any
        self.present = True


PORT_KINDS = {   # how Windows describes common adapters
    "motherboard": ("Communications Port ({port})", "ACPI\\PNP0501\\1"),
    "prolific": ("Prolific USB-to-Serial Comm Port ({port})", "USB VID:PID=067B:2303 SER= LOCATION=1-1"),
    "ftdi": ("USB Serial Port ({port})", "USB VID:PID=0403:6001 SER=A50285BIA LOCATION=1-2"),
    "ch340": ("USB-SERIAL CH340 ({port})", "USB VID:PID=1A86:7523 SER= LOCATION=1-3"),
    "silabs": ("Silicon Labs CP210x USB to UART Bridge ({port})", "USB VID:PID=10C4:EA60 SER=0001 LOCATION=1-4"),
}


class Machine:
    def __init__(self):
        self.printers = {}
        self.ports = {}
        self.default_printer = None

    def add_printer(self, printer):
        self.printers[printer.name] = printer
        self.default_printer = self.default_printer or printer.name
        return printer

    def add_port(self, name, kind, device=None, held_by=None):
        desc, hwid = PORT_KINDS[kind]
        self.ports[name] = Port(name, desc.format(port=name), hwid, device, held_by)
        return self.ports[name]

    def held_by_app(self):
        return [p.name for p in self.ports.values() if p.holder is not None]


MACHINE = Machine()


def use(machine):
    global MACHINE
    MACHINE = machine
    return machine


# ======================================================================================
# Fake pywin32
# ======================================================================================
class PyWinError(Exception):
    """pywintypes.error(winerror, funcname, strerror)"""
    def __init__(self, winerror, funcname, strerror):
        super().__init__(winerror, funcname, strerror)
        self.winerror, self.funcname, self.strerror = winerror, funcname, strerror


class _PrinterHandle:
    def __init__(self, printer):
        self.printer, self.job, self.closed = printer, None, False


def _lookup_printer(name, funcname):
    printer = MACHINE.printers.get(name)
    if printer is None:
        raise PyWinError(1801, funcname, "The printer name is invalid.")
    return printer


def _make_win32print():
    m = types.ModuleType("win32print")
    m.PRINTER_ENUM_LOCAL, m.PRINTER_ENUM_CONNECTIONS, m.PRINTER_ENUM_NAME = 2, 4, 8

    def EnumPrinters(flags, name=None, level=1):
        if level == 1:
            return tuple((8388608, f"{p},{p},", p, "") for p in MACHINE.printers)
        return tuple({"pPrinterName": p, "pServerName": None, "Attributes": 64} for p in MACHINE.printers)

    def GetDefaultPrinter():
        if not MACHINE.default_printer:
            raise PyWinError(1722, "GetDefaultPrinter", "The RPC server is unavailable.")
        return MACHINE.default_printer

    def OpenPrinter(name, defaults=None):
        return _PrinterHandle(_lookup_printer(name, "OpenPrinter"))

    def StartDocPrinter(handle, level, info):
        docname, _output, datatype = info
        handle.job = Job(docname, datatype or "RAW")
        return len(handle.printer.jobs) + 1

    def StartPagePrinter(handle):
        pass

    def WritePrinter(handle, data):
        if handle.job is None:
            raise PyWinError(6, "WritePrinter", "The handle is invalid.")
        handle.job.data += bytes(data)
        return len(data)

    def EndPagePrinter(handle):
        pass

    def EndDocPrinter(handle):
        if handle.job is not None:
            if MACHINE.printers.get(handle.printer.name) is handle.printer:   # still installed
                handle.printer.finish(handle.job)
            handle.job = None

    def ClosePrinter(handle):
        handle.closed = True

    for f in (EnumPrinters, GetDefaultPrinter, OpenPrinter, StartDocPrinter, StartPagePrinter,
              WritePrinter, EndPagePrinter, EndDocPrinter, ClosePrinter):
        setattr(m, f.__name__, f)
    return m


class _DC:
    """win32ui printer device context: normal Windows printing through the printer's driver."""
    def __init__(self):
        self.printer, self.job = None, None

    def CreatePrinterDC(self, name):
        if name not in MACHINE.printers:
            raise win32ui.error("CreatePrinterDC failed")
        self.printer = MACHINE.printers[name]

    def StartDoc(self, docname, output_file=None):
        self.job = Job(docname, "GDI")

    def GetDeviceCaps(self, index):
        # 203 dpi receipt printer, 72 mm print width (HORZRES = 8)
        return {88: 203, 90: 203, 8: 203 * 72 // 25, 10: 203 * 11}.get(index, 0)

    def GetTextExtent(self, text):
        return len(text) * 12, 24      # a narrow receipt font: everything fits

    def StartPage(self): pass
    def EndPage(self): pass
    def SelectObject(self, obj): return None

    def TextOut(self, x, y, text):
        self.job.lines.append(text)

    def EndDoc(self):
        self.printer.finish(self.job)
        self.job = None

    def AbortDoc(self):
        self.job = None

    def DeleteDC(self): pass


def _make_win32ui():
    m = types.ModuleType("win32ui")
    m.error = type("error", (Exception,), {})
    m.CreateDC = _DC
    m.CreateFont = lambda spec: object()
    return m


def _make_win32con():
    m = types.ModuleType("win32con")
    m.LOGPIXELSX, m.LOGPIXELSY, m.HORZRES, m.VERTRES = 88, 90, 8, 10
    return m


win32ui = _make_win32ui()


def install():
    """Put the fake Windows printing modules in place and load the real python-escpos.
    Must run before the app file is loaded."""
    pywintypes = types.ModuleType("pywintypes")
    pywintypes.error = PyWinError
    sys.modules.update({"pywintypes": pywintypes, "win32print": _make_win32print(),
                        "win32ui": win32ui, "win32con": _make_win32con()})
    extra = os.environ.get("POS_ESCPOS_PATH")
    if extra and extra not in sys.path:
        sys.path.append(extra)
    try:
        from escpos.printer import Win32Raw
    except ImportError as e:
        raise SystemExit(f"python-escpos is needed for the cash drawer simulation ({e}).\n"
                         "Install it: pip install python-escpos (or set POS_ESCPOS_PATH to a folder that has it).")
    if not Win32Raw.is_usable():
        raise SystemExit("python-escpos was loaded before the simulated win32print: run sim_drawers.install() first.")
    return Win32Raw


def escpos_kick_bytes(pin):
    """The exact bytes python-escpos sends for cashdraw(pin), read from the library itself."""
    from escpos.printer import Dummy
    d = Dummy()
    d.cashdraw(pin)
    return d.output


# ======================================================================================
# Fake pyserial
# ======================================================================================
class SerialException(OSError):
    pass


class Serial:
    """serial.Serial on Windows: one program per port, errors worded like pyserial's."""

    def __init__(self, port=None, baudrate=9600, timeout=None, **kw):
        self.port, self.baudrate, self.timeout = port, baudrate, timeout
        self.is_open = False
        p = MACHINE.ports.get(port)
        if p is None or not p.present:
            raise SerialException(f"could not open port '{port}': FileNotFoundError(2, 'The system cannot "
                                  "find the file specified.', None, 2)")
        if p.held_by is not None or p.holder is not None:
            raise SerialException(f"could not open port '{port}': PermissionError(13, 'Access is denied.', None, 5)")
        p.holder = self
        self._p = p
        self.is_open = True

    def _check(self):
        if not self.is_open:
            raise SerialException("Attempting to use a port that is not open")
        if not self._p.present:
            raise SerialException("WriteFile failed (PermissionError(13, 'The device does not recognize "
                                  "the command.', None, 22))")

    def write(self, data):
        self._check()
        if self._p.device is not None:
            self._p.device.receive(bytes(data), self.baudrate)
        return len(data)

    def flush(self):
        self._check()

    def read(self, size=1):
        self._check()
        time.sleep(min(self.timeout or 0.05, 0.05))
        return b""

    def close(self):
        if self.is_open:
            self.is_open = False
            if self._p.holder is self:
                self._p.holder = None


class _PortInfo:
    def __init__(self, p):
        self.device, self.description, self.hwid = p.name, p.description, p.hwid
        self.name = p.name


serial_module = types.SimpleNamespace(Serial=Serial, SerialException=SerialException,
                                      SerialTimeoutException=SerialException)
list_ports_module = types.SimpleNamespace(
    comports=lambda: [_PortInfo(p) for p in MACHINE.ports.values() if p.present])


# ======================================================================================
# The drawers to test, each in the register it would be found in
# ======================================================================================
class Store:
    """One simulated register: the machine, the drawer, the printer the app is set to use,
    and where the person says the drawer's cable goes."""

    def __init__(self, key, title, machine, drawer, printer_settings, cable, display=None):
        self.key, self.title, self.machine, self.drawer = key, title, machine, drawer
        self.printer_settings, self.cable, self.display = printer_settings, cable, display


def _receipt(name):
    return {"enabled": True, "name": name, "mode": "receipt", "paper": 80, "chars": 42}


def _base(display_port="COM3"):
    """A typical register: COM1 on the motherboard (nothing plugged in) and, unless
    display_port is None, a customer display on a Prolific USB-serial cable."""
    m = Machine()
    m.add_port("COM1", "motherboard")
    display = None
    if display_port:
        display = PoleDisplay("Logic Controls PD3000 (standard mode)")
        m.add_port(display_port, "prolific", display)
    return m, display


def build_stores():
    stores = []

    def printer_store(key, title, printer_name, drawer, language="escpos", mode="receipt", driver_kick=False):
        m, disp = _base()
        m.add_printer(VirtualPrinter("Microsoft Print to PDF", "escpos"))
        m.add_printer(VirtualPrinter(printer_name, language, dk=drawer, driver_kick=driver_kick))
        ps = _receipt(printer_name)
        ps["mode"] = mode
        stores.append(Store(key, title, m, drawer, ps, "printer", disp))

    printer_store("apg-pin2", "APG Vasario VB320 in an Epson TM-T88V's DK socket (pin 2)",
                  "EPSON TM-T88V Receipt", PrinterDrawer("APG Vasario VB320-BL1616", 2))
    printer_store("mmf-pin2", "MMF Val-u Line in the DK socket of 'EPSON PRINTER100' (pin 2)",
                  "EPSON PRINTER100", PrinterDrawer("MMF Val-u Line", 2))
    printer_store("pin5", "Drawer wired to pin 5 in a Bixolon SRP-350III's DK socket",
                  "BIXOLON SRP-350III", PrinterDrawer("Drawer on a pin-5 cable", 5))
    printer_store("locked-pin5", "Drawer on pin 5 in a Citizen CT-S310II's DK socket, locked with its key "
                  "during the first try", "CITIZEN CT-S310II", PrinterDrawer("Drawer on a pin-5 cable (locked)", 5, locked=True))
    printer_store("star-driver", "Star CB-2002 behind a Star TSP143IIIU printed to through its Windows "
                  "driver (Star Line mode, drawer option off)", "Star TSP100 Cutter (TSP143)",
                  PrinterDrawer("Star CB-2002", 2), language="starline", mode="text")
    printer_store("star-driver-on", "Star CB-2002 behind a Star TSP143IIIU, the driver's drawer option "
                  "turned on", "Star TSP100 Cutter (TSP143)", PrinterDrawer("Star CB-2002", 2),
                  language="starline", mode="text", driver_kick=True)

    def serial_store(key, title, port, kind, drawer, held_by=None, display_port="COM3"):
        m, disp = _base(display_port)
        m.add_printer(VirtualPrinter("EPSON TM-T20II Receipt", "escpos"))     # nothing in its DK socket
        m.add_port(port, kind, drawer, held_by)
        stores.append(Store(key, title, m, drawer, _receipt("EPSON TM-T20II Receipt"), "computer", disp))

    serial_store("apg-usb-9600", "APG Vasario with a USBPro (Prolific PL2303) interface: code 7 at 9600",
                 "COM4", "prolific", SerialDrawer("APG Vasario + USBPro", [7], 9600))
    serial_store("serial-19200", "USB-serial (CH340) drawer that wants code 7 at 19200",
                 "COM6", "ch340", SerialDrawer("Generic USB drawer (19200)", [7], 19200))
    serial_store("multibyte", "RS-232 interface (FTDI) set by DIP switches to code 27,112,0,25,250",
                 "COM7", "ftdi", SerialDrawer("APG RS-232 interface (DIP code)", [27, 112, 0, 25, 250], 9600))
    serial_store("port-in-use", "APG USB drawer on COM5, which another program has open",
                 "COM5", "prolific", SerialDrawer("APG Vasario + USBPro (COM5)", [7], 9600), held_by="old POS software")
    serial_store("on-display-port", "APG USB drawer on COM3 (the display's port in the standard settings), "
                 "no customer display", "COM3", "prolific", SerialDrawer("APG Vasario + USBPro (COM3)", [7], 9600),
                 display_port=None)
    serial_store("before-display", "APG USB drawer on COM2, customer display on COM3 (the drawer's port "
                 "is tried first by the display step)", "COM2", "prolific",
                 SerialDrawer("APG Vasario + USBPro (COM2)", [7], 9600))

    m, disp = _base()
    m.add_printer(VirtualPrinter("EPSON TM-T88V Receipt", "escpos"))
    stores.append(Store("none", "No cash drawer", m, None, _receipt("EPSON TM-T88V Receipt"), None, disp))
    return stores
