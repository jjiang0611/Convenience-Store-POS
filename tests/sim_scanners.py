"""Virtual barcode scanners for the POS tests (simulations, not real hardware).

Two kinds, as in a real shop:

* Keyboard-wedge scanners (USB HID "keyboard" mode, the factory default of most models):
  they type the barcode's digits into whichever widget has the keyboard focus, with a
  model-specific delay between keys, then press their suffix key (Enter, Tab, keypad
  Enter, or nothing at all).

* Serial scanners (USB serial / "USB COM port emulation", or a real RS-232 cable through a
  USB adapter): they write bytes into a COM port. A fake `serial` module and a fake
  `serial.tools.list_ports` stand in for pyserial. The fake port behaves like Windows:
  one program at a time may open a port, a port that is not plugged in cannot be opened,
  reads come back in pieces (one barcode may be split over two reads, two barcodes may come
  in one read), an RS-232 scanner read at the wrong speed gives garbage, and unplugging the
  cable makes the open port fail (or, with some drivers, just go silent and vanish from the
  port list).

The model details (speeds, suffixes, port names) follow the makers' factory defaults and
programming guides as far as they are known; they are assumptions, not measurements.
"""
import queue
import random
import threading
import time
import types


def gs1(body):
    """Append the GS1 check digit (EAN-8, UPC-A, EAN-13, ITF-14)."""
    t = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - t % 10) % 10)


# Real-world barcodes (all with correct check digits) and the products they stand for.
UPC_A = "049000028911"         # Coca-Cola 12 oz can (UPC-A, 12 digits)
UPC_A_2 = "012000161155"       # Pepsi 20 oz bottle (UPC-A)
EAN_13 = "3017620422003"       # Nutella 400 g (EAN-13)
EAN_13_2 = "5449000000996"     # Coca-Cola 330 ml (EAN-13)
EAN_8 = "40170725"             # Tic Tac (EAN-8)
ITF_14 = "10036000291459"      # case of 24 of the UPC-A 036000291452 (ITF-14 case code)
PRODUCTS = [  # (barcode, name, price)
    (UPC_A, "Coca-Cola 12oz can", 1.25),
    (UPC_A_2, "Pepsi 20oz", 2.29),
    (EAN_13, "Nutella 400g", 4.99),
    (EAN_13_2, "Coca-Cola 330ml", 1.50),
    (EAN_8, "Tic Tac Mint", 1.79),
    (ITF_14, "Kleenex case of 24", 29.99),
]
MISREAD = EAN_13[:-1] + str((int(EAN_13[-1]) + 2) % 10)    # one wrong digit: the check digit fails
assert gs1(MISREAD[:-1]) != MISREAD


# ====================================================================== keyboard wedge
NUMLOCK = 0x10          # Mod2 under X: Num Lock on, so keypad keys give digits


class KeyboardScanner:
    """A scanner in USB keyboard mode. `gaps` returns the delay before each key (seconds)."""
    kind = "keyboard"

    def __init__(self, name, gaps, suffix=("Return",), keypad=False, upca_as_ean13=False, seed=1):
        self.name, self._gaps, self.suffix, self.keypad = name, gaps, tuple(suffix), keypad
        self.upca_as_ean13 = upca_as_ean13
        self.rng = random.Random(seed)
        self.lost_keys = 0          # keys typed while no widget of the app had the focus
        self.sent = []              # every barcode this scanner sent

    def describe(self):
        suffix = "+".join(self.suffix) or "no suffix"
        return f"{self.name} (USB keyboard, {suffix}{', keypad digits' if self.keypad else ''})"

    def wire_code(self, code):
        """What the scanner actually transmits for this barcode."""
        return "0" + code if self.upca_as_ean13 and len(code) == 12 else code

    def _key(self, root, keysym, state=0):
        target = root.focus_get()           # a keyboard types into whatever has the focus
        if target is None:
            self.lost_keys += 1
            return
        target.event_generate("<KeyPress>", keysym=keysym, state=state)

    def scan(self, root, code):
        code = self.wire_code(code)
        self.sent.append(code)
        for ch in code:
            time.sleep(self._gaps(self.rng))
            if self.keypad:
                self._key(root, f"KP_{ch}", NUMLOCK)
            else:
                self._key(root, ch)
            root.update()
        for key in self.suffix:
            time.sleep(self._gaps(self.rng))
            if key == "Control-j":              # LF typed as Ctrl+J
                self._key(root, "j", 0x4)
            else:
                self._key(root, key, NUMLOCK if key.startswith("KP_") else 0)
            root.update()


def wired(ms):
    return lambda rng: ms / 1000 * rng.uniform(0.8, 1.2)


def wireless(lo_ms, hi_ms, hiccup_ms=None, every=None):
    """Radio scanners: slower, uneven keys; some links stall now and then (retransmission)."""
    state = {"n": 0}

    def gap(rng):
        state["n"] += 1
        if hiccup_ms and every and state["n"] % every == 0:
            return hiccup_ms / 1000
        return rng.uniform(lo_ms, hi_ms) / 1000
    return gap


# ====================================================================== serial (fake pyserial)
class SerialException(IOError):
    """Stands in for serial.SerialException."""


class SerialTimeoutException(SerialException):
    pass


class PortInfo:
    """Like serial.tools.list_ports_common.ListPortInfo (the fields the app reads)."""

    def __init__(self, device, description, hwid):
        self.device, self.description, self.hwid = device, description, hwid
        self.name = device
        self.manufacturer = None

    def __iter__(self):           # pyserial's ListPortInfo also unpacks as (device, description, hwid)
        return iter((self.device, self.description, self.hwid))

    def __repr__(self):
        return f"{self.device} - {self.description}"


class SerialDevice:
    """Something plugged into a COM port. `baud` None = USB serial emulation (any speed works);
    a number = a real RS-232 link that only reads right at that speed."""

    def __init__(self, port, description, hwid, baud=None, open_error=None):
        self.port, self.description, self.hwid, self.baud = port, description, hwid, baud
        self.open_error = open_error            # e.g. a Bluetooth port with nothing paired
        self.connected = True
        self.bus = None
        self.written = []                       # bytes the app wrote to this port

    def garble(self, data, read_baud):
        """Bytes as a UART set to the wrong speed sees them: framing errors, high bits, no CR/LF."""
        out = bytearray()
        for b in data:
            out.append(0x00 if (b ^ read_baud) & 1 else 0xF8)
            out.append(0x80 | ((b * 7 + read_baud // 100) & 0x7F))
        return bytes(out)


class SerialBus:
    """The COM ports of the simulated computer: devices, the fake pyserial and list_ports."""

    def __init__(self):
        self.devices = {}
        self.handles = {}           # port -> the FakeSerial that has it open
        self.lock = threading.Condition()
        bus = self

        class FakeSerial:
            def __init__(self, port=None, baudrate=9600, timeout=None, **kw):
                self.port, self.baudrate, self.timeout = port, baudrate, timeout
                self.is_open = False
                self.broken = False
                self.chunks = []
                with bus.lock:
                    dev = bus.devices.get(port)
                    if dev is None or not dev.connected:
                        raise SerialException(f"could not open port '{port}': FileNotFoundError(2, "
                                              "'The system cannot find the file specified.', None, 2)")
                    if dev.open_error:
                        raise SerialException(f"could not open port '{port}': {dev.open_error}")
                    if port in bus.handles:
                        raise SerialException(f"could not open port '{port}': PermissionError(13, "
                                              "'Access is denied.', None, 5)")
                    self.device = dev
                    bus.handles[port] = self
                    self.is_open = True

            def _check(self):
                if not self.is_open:
                    raise SerialException("Attempting to use a port that is not open")
                if self.broken:
                    raise SerialException("ClearCommError failed (PermissionError(13, 'The device does not "
                                          "recognize the command.', None, 22))")

            @property
            def in_waiting(self):
                with bus.lock:
                    self._check()
                    return sum(len(c) for c in self.chunks)

            def read(self, size=1):
                deadline = None if self.timeout is None else time.monotonic() + self.timeout
                with bus.lock:
                    while True:
                        self._check()
                        if self.chunks:
                            first = self.chunks[0]
                            data, rest = first[:size], first[size:]
                            if rest:
                                self.chunks[0] = rest
                            else:
                                self.chunks.pop(0)
                            return data
                        left = None if deadline is None else deadline - time.monotonic()
                        if left is not None and left <= 0:
                            return b""
                        bus.lock.wait(left if left is not None else 0.5)

            def write(self, data):
                with bus.lock:
                    self._check()
                    self.device.written.append(bytes(data))
                return len(data)

            def flush(self):
                pass

            def reset_input_buffer(self):
                with bus.lock:
                    self.chunks = []

            def close(self):
                with bus.lock:
                    if bus.handles.get(self.port) is self:
                        del bus.handles[self.port]
                    self.is_open = False
                    bus.lock.notify_all()

        self.Serial = FakeSerial
        self.serial_module = types.SimpleNamespace(
            Serial=FakeSerial, SerialException=SerialException,
            SerialTimeoutException=SerialTimeoutException)
        self.list_ports_module = types.SimpleNamespace(comports=self.comports)

    # --- the computer
    def plug(self, device):
        with self.lock:
            device.bus = self
            device.connected = True
            self.devices[device.port] = device
            self.lock.notify_all()
        return device

    def unplug(self, port, silent=False):
        """Pull the cable. Windows' usbser driver makes the open port fail; with `silent`,
        the open port just stops receiving (some adapter drivers) and the port vanishes."""
        with self.lock:
            dev = self.devices.get(port)
            if dev is not None:
                dev.connected = False
            handle = self.handles.get(port)
            if handle is not None and not silent:
                handle.broken = True
            if handle is not None and silent:
                handle.device = SerialDevice(port, "gone", "")     # nothing will ever arrive
            self.lock.notify_all()

    def replug(self, port):
        with self.lock:
            dev = self.devices[port]
            dev.connected = True
            self.lock.notify_all()

    def comports(self):
        with self.lock:
            return [PortInfo(d.port, d.description, d.hwid) for d in self.devices.values() if d.connected]

    def open_handle(self, port):
        with self.lock:
            return self.handles.get(port)

    def deliver(self, device, chunks):
        """Bytes arrive from a device. Returns False if no program has the port open (lost)."""
        with self.lock:
            handle = self.handles.get(device.port)
            if handle is None or handle.broken or handle.device is not device or not device.connected:
                return False
            for chunk in chunks:
                if device.baud is not None and handle.baudrate != device.baud:
                    chunk = device.garble(chunk, handle.baudrate)
                handle.chunks.append(chunk)
            self.lock.notify_all()
            return True


class SerialScanner(SerialDevice):
    """A scanner that writes barcodes to a COM port, framed the way its model is set up."""
    kind = "serial"

    def __init__(self, name, port, description, hwid, prefix=b"", suffix=b"\r", baud=None,
                 split=False, char_ms=0.0, seed=1):
        super().__init__(port, description, hwid, baud)
        self.name, self.prefix, self.suffix, self.split = name, prefix, suffix, split
        self.char_ms = char_ms
        self.rng = random.Random(seed)
        self.sent = []
        self.lost = 0

    def describe(self):
        if self.prefix == b"\x02":
            framing = "STX ... ETX"
        else:
            framing = {b"\r": "CR", b"\r\n": "CR LF", b"\n": "LF", b"": "no terminator"}.get(self.suffix, repr(self.suffix))
        link = f"RS-232 {self.baud} baud" if self.baud else "USB serial"
        return f"{self.name} ({link}, {framing}) on {self.port}"

    def frame(self, code):
        return self.prefix + code.encode("ascii") + self.suffix

    def scan(self, code, split=None):
        """One barcode. With `split`, it reaches the computer in two pieces a few ms apart."""
        self.sent.append(code)
        data = self.frame(code)
        if split if split is not None else self.split:
            cut = self.rng.randint(1, len(data) - 1)
            ok = self.bus.deliver(self, [data[:cut]])
            time.sleep(0.004 + self.char_ms / 1000 * cut)
            ok = self.bus.deliver(self, [data[cut:]]) and ok
        else:
            ok = self.bus.deliver(self, [data])
        if not ok:
            self.lost += 1
        return ok

    def scan_two_in_one_read(self, a, b):
        """Two barcodes that reach the program in a single read (a slow reader, or a scanner
        sending from its memory)."""
        self.sent += [a, b]
        return self.bus.deliver(self, [self.frame(a) + self.frame(b)])

    def scan_partial_then_unplug(self, code, silent=False):
        """Half a barcode, then the cable is pulled."""
        data = self.frame(code)
        self.bus.deliver(self, [data[: len(data) // 2]])
        time.sleep(0.01)
        self.bus.unplug(self.port, silent=silent)


# ====================================================================== the models
def keyboard_models():
    return [
        KeyboardScanner("Honeywell Voyager 1250g", wired(4), suffix=("Return",), seed=11),
        KeyboardScanner("Zebra (Symbol) LS2208", wired(2), suffix=("Return",), seed=12),
        KeyboardScanner("Zebra DS2208 (Tab suffix)", wired(3), suffix=("Tab",), seed=13),
        KeyboardScanner("Datalogic QuickScan QD2430 (no suffix)", wired(5), suffix=(), seed=14),
        KeyboardScanner("Inateck BCST-70 2.4 GHz wireless", wireless(25, 40), suffix=("Return",), seed=15),
        KeyboardScanner("Tera HW0002 Bluetooth (link stalls)", wireless(20, 40, hiccup_ms=65, every=5),
                        suffix=("Return",), seed=16),
        KeyboardScanner("Zebra DS2208 keypad emulation (KP_ digits, keypad Enter)", wired(3),
                        suffix=("KP_Enter",), keypad=True, seed=17),
        KeyboardScanner("Generic USB scanner, CR LF suffix (Enter + Ctrl+J), UPC-A sent as EAN-13",
                        wired(3), suffix=("Return", "Control-j"), upca_as_ean13=True, seed=18),
    ]


def serial_models():
    return [
        SerialScanner("Honeywell Voyager 1250g, USB serial emulation", "COM5",
                      "Honeywell 1250g USB Serial (COM5)", "USB VID:PID=0C2E:0B61 SER=17344B0B21",
                      suffix=b"\r", split=True, seed=21),
        SerialScanner("Zebra DS2208, USB CDC host", "COM6", "USB Serial Device (COM6)",
                      "USB VID:PID=05E0:1701 SER=S/N:F4D7", suffix=b"\r\n", split=True, seed=22),
        # on COM2: listed before the display's COM3, so Auto-detect tries the display on it first
        SerialScanner("Datalogic QuickScan QD2430, USB-COM", "COM2", "Datalogic USB-COM (COM2)",
                      "USB VID:PID=05F9:4204", suffix=b"\n", seed=23),
        SerialScanner("Newland NLS-HR22, USB COM, no terminator", "COM8", "USB Serial Device (COM8)",
                      "USB VID:PID=1EAB:0D06", suffix=b"", split=True, seed=24),
        SerialScanner("Metrologic MS9540, RS-232 STX/ETX framing", "COM4",
                      "Prolific USB-to-Serial Comm Port (COM4)", "USB VID:PID=067B:2303",
                      prefix=b"\x02", suffix=b"\x03", baud=9600, char_ms=1.04, split=True, seed=25),
        SerialScanner("Zebra LS2208, RS-232 at 9600 baud", "COM9",
                      "USB-SERIAL CH340 (COM9)", "USB VID:PID=1A86:7523", suffix=b"\r", baud=9600,
                      char_ms=1.04, seed=26),
        SerialScanner("Honeywell Voyager 1250g, RS-232 at 115200 baud", "COM10",
                      "USB Serial Port (COM10)", "USB VID:PID=0403:6001 SER=FT5X1Q2A", suffix=b"\r\n",
                      baud=115200, char_ms=0.09, split=True, seed=27),
    ]


def background_ports():
    """Ports every simulated computer has: the motherboard's COM1 (nothing on it), the
    customer display's USB adapter on COM3, and a Bluetooth port that cannot be opened."""
    return [
        SerialDevice("COM1", "Communications Port (COM1)", "ACPI\\PNP0501\\0"),
        SerialDevice("COM3", "Prolific USB-to-Serial Comm Port (COM3)", "USB VID:PID=067B:2303", baud=9600),
        SerialDevice("COM12", "Standard Serial over Bluetooth link (COM12)",
                     "BTHENUM\\{00001101-0000-1000-8000-00805F9B34FB}", open_error=
                     "OSError(22, 'The semaphore timeout period has expired.', None, 121)"),
    ]
