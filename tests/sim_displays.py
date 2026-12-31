"""Virtual customer displays for the tests: they plug in where the app expects real hardware
and react to the bytes they receive the way that kind of display would (as far as the
manuals and common knowledge of these displays go: these are simulations, not the real
devices).

    bus = SerialBus([SimPort("COM3", "Prolific USB-to-Serial Comm Port (COM3)", display=CD7220())])
    bus.install(pos)          # pos.serial and pos.list_ports now talk to the simulated ports
    ...
    bus.ports["COM3"].display.lines()    -> ['  TEST 1  ...', '  Example POS  ...']

Pole displays (a 2-line screen behind a serial port):
  * a command-set "firmware" (CD5220 family, Epson ESC/POS display commands, AEDEX), chosen
    by the display's switches; bytes of another command set are shown as stray characters
    or ignored, as they would be;
  * a speed (baud); bytes sent at another speed arrive scrambled: most become strange
    symbols, some are lost, some become control bytes (which can leave the display half-way
    through a command or in another mode, as on a real display);
  * a line length (20 or 16), a power-on mode (overwrite or vertical scroll) and what the
    cursor does after the last column (wrap at the next letter, or at once).
Plus a second monitor (the app's full-screen window on that screen) and an Epson DM-D type
display plugged into a receipt printer's display socket (reached through a fake Windows
print queue, win32print).
"""
import hashlib
import types

GLYPHS = "░▒▓█▄▀▌▐■□▪▫▲►▼◄○●◘◙☺☻♠♣♥♦♪♫☼§¶¤"


def glyph(b):
    """How a display shows a byte outside plain ASCII: some symbol from its character table."""
    return chr(b) if 0x20 <= b < 0x7F else GLYPHS[b % len(GLYPHS)]


class Screen:
    """2 rows x width cells, a cursor, and the display mode."""

    def __init__(self, width, mode="overwrite", wrap="deferred"):
        self.width, self.power_mode, self.wrap = width, mode, wrap
        self.init()

    def init(self):                     # power on / ESC @
        self.mode = self.power_mode
        self.clear()

    def clear(self):
        self.rows = [[" "] * self.width for _ in range(2)]
        self.home()

    def home(self):
        self.r, self.c = 0, 0

    def cr(self):
        self.c = 0

    def _down(self):
        if self.mode == "vscroll" and self.r == 1:
            self.rows = [self.rows[1], [" "] * self.width]       # scroll up
        else:
            self.r = 1 - self.r                                   # overwrite: bottom -> top

    def lf(self):
        self._down()

    def bs(self):
        self.c = max(0, self.c - 1)

    def right(self):
        self.c = min(self.width, self.c + 1)

    def move(self, col, row):
        if 0 <= col < self.width and 0 <= row < 2:
            self.r, self.c = row, col

    def put(self, b):
        if self.c >= self.width:            # a letter after the last column
            if self.mode == "hscroll":
                self.rows[self.r] = self.rows[self.r][1:] + [" "]
                self.c = self.width - 1
            else:
                self.c = 0
                self._down()
        self.rows[self.r][self.c] = glyph(b)
        self.c += 1
        if self.c >= self.width and self.wrap == "immediate" and self.mode != "hscroll":
            self.c = 0
            self._down()

    def set_line(self, row, data):
        text = "".join(glyph(b) for b in data if b >= 0x20)
        self.rows[row] = list(text[:self.width].ljust(self.width))

    def lines(self):
        return ["".join(row) for row in self.rows]


class CD5220Firmware:
    """CD5220 family (Partner Tech CD-7220 / CD5220, Logic Controls in CD5220 mode, VFD220,
    Birch DSP-800...): FF clear, CR, LF, BS, HT, VT home, ESC @, ESC Q A/B/D text CR, ESC l x y,
    ESC DC1/DC2/DC3 modes, ESC * n brightness. Other control bytes are ignored."""
    name = "CD5220"

    def __init__(self, screen):
        self.s, self.state = screen, None

    def feed(self, b):
        s, st = self.s, self.state
        if st is None:
            if b == 0x1B:
                self.state = ["esc"]
            elif b == 0x0C:
                s.clear()
            elif b == 0x0B:
                s.home()
            elif b == 0x0D:
                s.cr()
            elif b == 0x0A:
                s.lf()
            elif b == 0x08:
                s.bs()
            elif b == 0x09:
                s.right()
            elif b >= 0x20 and b != 0x7F:
                s.put(b)
        elif st[0] == "esc":
            self.state = None
            if b == 0x40:
                s.init()
            elif b == 0x51:
                self.state = ["escQ"]
            elif b == 0x6C:
                self.state = ["params", 2, [], lambda p: s.move(p[0] - 1, p[1] - 1)]
            elif b in (0x11, 0x12, 0x13):
                s.mode = {0x11: "overwrite", 0x12: "vscroll", 0x13: "hscroll"}[b]
            elif b == 0x2A:
                self.state = ["params", 1, [], lambda p: None]
        elif st[0] == "escQ":
            self.state = ["string", 0 if b in (0x41, 0x44) else 1, bytearray()] if b in (0x41, 0x42, 0x44) else None
        elif st[0] == "string":
            if b == 0x0D:
                s.set_line(st[1], st[2])
                self.state = None
            elif len(st[2]) < 40:
                st[2].append(b)
        elif st[0] == "params":
            st[2].append(b)
            if len(st[2]) == st[1]:
                self.state = None
                st[3](st[2])


class EpsonFirmware:
    """Epson ESC/POS customer display commands (DM-D series and compatibles): CLR 0x0C, HOM,
    CR, LF, BS, HT, ESC @, ESC = n, US $ x y (cursor), US MD1/MD2/MD3 (0x1F 01/02/03: overwrite,
    vertical scroll, horizontal scroll), US CR (clear the cursor line), US C/E/X n."""
    name = "Epson"

    def __init__(self, screen):
        self.s, self.state = screen, None

    def feed(self, b):
        s, st = self.s, self.state
        if st is None:
            if b == 0x1B:
                self.state = ["esc"]
            elif b == 0x1F:
                self.state = ["us"]
            elif b == 0x0C:
                s.clear()
            elif b == 0x0B:
                s.home()
            elif b == 0x0D:
                s.cr()
            elif b == 0x0A:
                s.lf()
            elif b == 0x08:
                s.bs()
            elif b == 0x09:
                s.right()
            elif b >= 0x20 and b != 0x7F:
                s.put(b)
        elif st[0] == "esc":
            self.state = None
            if b == 0x40:
                s.init()
            elif b in (0x3D, 0x52, 0x74):                   # ESC = n, ESC R n, ESC t n
                self.state = ["params", 1, [], lambda p: None]
        elif st[0] == "us":
            self.state = None
            if b == 0x24:
                self.state = ["params", 2, [], lambda p: s.move(p[0] - 1, p[1] - 1)]
            elif b in (0x01, 0x02, 0x03):
                s.mode = {0x01: "overwrite", 0x02: "vscroll", 0x03: "hscroll"}[b]
            elif b == 0x0D:
                s.rows[s.r] = [" "] * s.width
                s.c = 0
            elif b in (0x43, 0x45, 0x58):
                self.state = ["params", 1, [], lambda p: None]
        elif st[0] == "params":
            st[2].append(b)
            if len(st[2]) == st[1]:
                self.state = None
                st[3](st[2])


class AedexFirmware:
    """AEDEX: '!#1' text CR = upper line, '!#2' = lower line, '!#4' = both (2 x width
    characters). There is no clear byte; everything outside a command is ignored."""
    name = "AEDEX"

    def __init__(self, screen):
        self.s, self.state = screen, None

    def feed(self, b):
        st = self.state
        if st is None:
            self.state = ["bang"] if b == 0x21 else None
        elif st[0] == "bang":
            self.state = ["sharp"] if b == 0x23 else (["bang"] if b == 0x21 else None)
        elif st[0] == "sharp":
            self.state = ["cmd", b, bytearray()] if 0x30 <= b <= 0x39 else None
        elif st[0] == "cmd":
            if b == 0x0D:
                self.state = None
                w, data = self.s.width, st[2]
                if st[1] == 0x31:
                    self.s.set_line(0, data)
                elif st[1] == 0x32:
                    self.s.set_line(1, data)
                elif st[1] == 0x34:
                    self.s.set_line(0, data[:w])
                    self.s.set_line(1, data[w:2 * w])
            elif len(st[2]) < 80:
                st[2].append(b)


FIRMWARES = {"cd5220": CD5220Firmware, "epson": EpsonFirmware, "aedex": AedexFirmware}


class PoleDisplay:
    """A virtual 2-line pole display."""

    def __init__(self, name, commands, baud=9600, width=20, mode="overwrite", wrap="deferred", note=""):
        self.name, self.commands, self.baud, self.width = name, commands, baud, width
        self.mode, self.wrap, self.note = mode, wrap, note
        self.received = 0
        self.power_on()

    def power_on(self):
        self.screen = Screen(self.width, self.mode, self.wrap)
        self.firmware = FIRMWARES[self.commands](self.screen)

    def receive(self, data, baud):
        """Bytes arriving on the cable, sent at `baud`."""
        if baud != self.baud:
            data = self.scramble(data, baud)
        for b in data:
            self.firmware.feed(b)

    def scramble(self, data, baud):
        """At the wrong speed the display samples the wrong bits: deterministic garbage."""
        out = bytearray()
        for b in data:
            self.received += 1
            h = hashlib.sha256(f"{b}/{baud}/{self.baud}/{self.received}".encode()).digest()
            if h[0] < 60:
                continue                        # framing error: the byte is lost
            out.append(h[1] | 0x80 if h[2] < 170 else h[1])     # mostly symbols, sometimes control bytes
        return bytes(out)

    def lines(self):
        return self.screen.lines()

    def __repr__(self):
        return f"{self.name} ({FIRMWARES[self.commands].name} commands, {self.baud} baud, {self.width} wide, {self.mode})"


class Bystander:
    """Something on a COM port that is not a display (a serial scanner, a modem): ignores data."""

    def __init__(self, name):
        self.name = name

    def receive(self, data, baud):
        pass


class SimPort:
    def __init__(self, device, description, display=None, hwid="", open_error=None, busy=False):
        self.device, self.description, self.hwid = device, description, hwid
        self.display, self.open_error, self.busy = display, open_error, busy
        self.handle = None              # the open FakeSerial, if any


class FakeSerial:
    def __init__(self, port, baudrate):
        self.port, self.baudrate, self.closed = port, baudrate, False
        self.writes = []                # every write() payload, in order

    def write(self, data):
        if self.closed:
            raise OSError("port is closed")
        self.writes.append(bytes(data))
        if self.port.display is not None:
            self.port.display.receive(bytes(data), self.baudrate)
        return len(data)

    def flush(self):
        pass

    def close(self):
        self.closed = True
        if self.port.handle is self:
            self.port.handle = None


class SerialBus:
    """The COM ports of a simulated computer."""

    def __init__(self, ports):
        self.ports = {p.device: p for p in ports}
        self.opened = []                # every FakeSerial ever opened

    def Serial(self, device, baudrate=9600, timeout=None, **kw):
        port = self.ports.get(device)
        if port is None:
            raise OSError(f"could not open port '{device}': FileNotFoundError(2, 'The system cannot find "
                          "the file specified.', None, 2)")
        if port.open_error:
            raise OSError(f"could not open port '{device}': {port.open_error}")
        if port.busy or port.handle is not None:
            raise OSError(f"could not open port '{device}': PermissionError(13, 'Access is denied.', None, 5)")
        port.handle = FakeSerial(port, baudrate)
        self.opened.append(port.handle)
        return port.handle

    def comports(self):
        return [types.SimpleNamespace(device=p.device, description=p.description, hwid=p.hwid)
                for p in self.ports.values()]

    def install(self, pos):
        pos.serial = types.SimpleNamespace(Serial=self.Serial)
        pos.list_ports = types.SimpleNamespace(comports=self.comports)


# ---------- a display behind a receipt printer ----------
class SimPrinter:
    """A receipt printer in the Windows queue. ESC = n selects where data goes: bit 1 = the
    display plugged into it, bit 0 = the paper (ESC = 1 at power on)."""

    def __init__(self, name, display=None):
        self.name, self.display = name, display
        self.selected = 1
        self.paper = bytearray()        # everything that reached the paper
        self.jobs = []

    def receive_job(self, data, datatype):
        self.jobs.append((datatype, bytes(data)))
        if datatype != "RAW":
            self.paper += b"<a non-raw job>"
            return
        i = 0
        while i < len(data):
            if data[i] == 0x1B and data[i + 1:i + 2] == b"=" and i + 2 < len(data):
                self.selected = data[i + 2]
                i += 3
                continue
            if self.selected & 2 and self.display is not None:
                self.display.receive(data[i:i + 1], self.display.baud)
            if self.selected & 1:
                self.paper.append(data[i])
            i += 1


class Win32PrintSim:
    """Enough of pywin32's win32print for the app: list the printers and send raw jobs."""
    PRINTER_ENUM_LOCAL, PRINTER_ENUM_CONNECTIONS = 2, 4

    def __init__(self, printers, default=None):
        self.printers = {p.name: p for p in printers}
        self.default = default

    def EnumPrinters(self, flags, *a):
        return [(0, name, name, "") for name in self.printers]

    def GetDefaultPrinter(self):
        if self.default is None:
            raise RuntimeError("no default printer")
        return self.default

    def OpenPrinter(self, name, *a):
        if name not in self.printers:
            raise RuntimeError(f"(1801, 'OpenPrinter', 'The printer name is invalid.') [{name}]")
        return types.SimpleNamespace(printer=self.printers[name], job=None, datatype=None)

    def ClosePrinter(self, handle):
        pass

    def StartDocPrinter(self, handle, level, info):
        handle.job, handle.datatype = bytearray(), info[2]
        return 1

    def StartPagePrinter(self, handle):
        pass

    def WritePrinter(self, handle, data):
        handle.job += data
        return len(data)

    def EndPagePrinter(self, handle):
        pass

    def EndDocPrinter(self, handle):
        handle.printer.receive_job(bytes(handle.job), handle.datatype)
        handle.job = None


# ---------- a second monitor ----------
class SecondMonitor:
    """A monitor that Windows treats as another screen. What it shows is whatever window
    covers it: the app's customer screen window, read from its labels."""
    width = 20      # the app draws 20-character lines there

    def __init__(self, name, x, y, w, h):
        self.name, self.area = name, (x, y, w, h)
        self.root = None

    def window(self):
        x, y, w, h = self.area
        want = f"{w}x{h}{x:+d}{y:+d}"
        for top in self.root.winfo_children():
            if top.winfo_class() == "Toplevel" and top.winfo_exists() and top.wm_overrideredirect() \
                    and top.wm_geometry() == want and top.wm_state() == "normal":
                return top
        return None

    def lines(self):
        top = self.window()
        if top is None:
            return ["", ""]
        labels = []
        stack = [top]
        while stack:
            w = stack.pop(0)
            for child in w.winfo_children():
                if child.winfo_class() == "Label":
                    labels.append(child.cget("text"))
                stack.append(child)
        return (labels + ["", ""])[:2]


# ---------- the models ----------
def CD7220():
    return PoleDisplay("Partner Tech CD-7220", "cd5220", 9600, 20,
                       note="the store's display; its own command set is CD5220-compatible")


def DMD110():
    return PoleDisplay("Epson DM-D110", "epson", 9600, 20, mode="vscroll",
                       note="assumed set to vertical scroll mode, so the standard test scrolls away")


def PD3000():
    return PoleDisplay("Logic Controls PD3000", "cd5220", 9600, 20, mode="vscroll",
                       note="CD5220 emulation, vertical scroll mode")


def PD2600():
    return PoleDisplay("Posiflex PD-2600", "aedex", 9600, 20, note="AEDEX emulation")


def VFD220():
    return PoleDisplay("Generic VFD220 / Birch DSP-800", "cd5220", 9600, 20, wrap="immediate",
                       note="cursor jumps to the next line as soon as a line is full")


def CD5220_4800():
    return PoleDisplay("CD5220 set to 4800 baud", "cd5220", 4800, 20)


def EPSON_38400():
    return PoleDisplay("Epson-type display at 38400 baud", "epson", 38400, 20)


def LCD16():
    return PoleDisplay("2 x 16 LCD pole display", "cd5220", 9600, 16)


def BCD1100():
    return PoleDisplay("Bixolon BCD-1100", "epson", 9600, 20)


COM1 = lambda display=None: SimPort("COM1", "Communications Port (COM1)", display, hwid="ACPI\\PNP0501\\1")
PROLIFIC = lambda dev, display=None, **k: SimPort(dev, f"Prolific USB-to-Serial Comm Port ({dev})", display,
                                                  hwid="USB VID:PID=067B:2303 SER= LOCATION=1-2", **k)
CH340 = lambda dev, display=None, **k: SimPort(dev, f"USB-SERIAL CH340 ({dev})", display,
                                               hwid="USB VID:PID=1A86:7523 SER= LOCATION=1-3", **k)
CP210X = lambda dev, display=None, **k: SimPort(dev, f"Silicon Labs CP210x USB to UART Bridge ({dev})", display,
                                                hwid="USB VID:PID=10C4:EA60 SER=0001 LOCATION=1-4", **k)
FTDI = lambda dev, display=None, **k: SimPort(dev, f"USB Serial Port ({dev})", display,
                                              hwid="USB VID:PID=0403:6001 SER=A1B2C3 LOCATION=1-1", **k)


def scenarios():
    """Each scenario: a computer (ports, printers, screens), the display the person has, and
    what they will pick when asked which kind of display it is."""
    S = []

    def add(name, ports=(), display=None, printers=(), screens=None, choose="Pole display", expect=None, **extra):
        S.append(dict(name=name, ports=list(ports), display=display, printers=list(printers), screens=screens,
                      choose=choose, expect=expect or {}, **extra))

    d = CD7220()
    add("Partner Tech CD-7220 on COM3 (the store)", [COM1(), PROLIFIC("COM3", d)], d,
        expect=dict(kind="pole", port="COM3", baudrate=9600, protocol="plain"))
    d = DMD110()
    add("Epson DM-D110 (Epson commands)", [CP210X("COM4", d)], d,
        expect=dict(kind="pole", port="COM4", baudrate=9600, protocol="epson"))
    d = PD3000()
    add("Logic Controls PD3000 (CD5220 emulation)", [CH340("COM5", d)], d,
        expect=dict(kind="pole", port="COM5", baudrate=9600, protocol="cd5220"))
    d = PD2600()
    add("Posiflex PD-2600 (AEDEX)", [PROLIFIC("COM6", d)], d,
        expect=dict(kind="pole", port="COM6", baudrate=9600, protocol="aedex"))
    d = VFD220()
    add("Generic VFD220 / Birch DSP-800 on the RS-232 port COM1", [COM1(d), CH340("COM5")], d,
        expect=dict(kind="pole", port="COM1", baudrate=9600))
    d = CD5220_4800()
    add("CD5220 set to 4800 baud", [CH340("COM4", d)], d, expect=dict(kind="pole", port="COM4", baudrate=4800))
    d = EPSON_38400()
    add("Epson-type display at 38400 baud", [COM1(), CP210X("COM9", d)], d,
        expect=dict(kind="pole", port="COM9", baudrate=38400))
    d = LCD16()
    add("16-character LCD display", [FTDI("COM5", d)], d, expect=dict(kind="pole", port="COM5", width=16))
    d = BCD1100()
    add("Display on COM7 among other ports", [
        COM1(), SimPort("COM3", "USB Serial Device (COM3)", Bystander("serial barcode scanner"),
                        hwid="USB VID:PID=05E0:1701"),
        SimPort("COM4", "Standard Serial over Bluetooth link (COM4)", hwid="BTHENUM\\{00001101}",
                open_error="OSError(22, 'The semaphore timeout period has expired.', None, 121)"),
        PROLIFIC("COM7", d)], d, expect=dict(kind="pole", port="COM7", baudrate=9600))
    d = CD7220()
    add("Display port in use by another program", [COM1(), PROLIFIC("COM3", d, busy=True)], d,
        expect=dict(kind="pole", port="COM3", baudrate=9600), release="COM3")
    add("No display connected", [COM1()], None, expect=dict(enabled=False))
    add("No COM ports at all", [], None, expect=dict(enabled=False))
    m = SecondMonitor("Second monitor 1024 x 600", 1366, 0, 1024, 600)
    add("Second monitor (1024 x 600, right of the main screen)", [COM1()], m,
        screens=[(0, 0, 1366, 768, True), (1366, 0, 1024, 600, False)], choose="Second screen",
        expect=dict(kind="screen", screen=2, width=20))
    d = PoleDisplay("Epson DM-D110 behind the printer", "epson", 9600, 20)
    printer = SimPrinter("EPSON TM-T88V Receipt", display=d)
    add("Epson DM-D110 plugged into a TM-T88V printer", [COM1()], d,
        printers=[printer, SimPrinter("Microsoft Print to PDF")], choose="Plugged into the printer",
        expect=dict(kind="printer"), printer=printer)
    return S
