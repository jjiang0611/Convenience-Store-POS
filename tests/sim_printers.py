"""VIRTUAL RECEIPT PRINTERS: a simulated Windows computer with printers of several brands.

This lets the real printer code of the app run on any computer, without a printer:

    import sim_printers as sim
    sim.install()                       # BEFORE loading the app: fake win32print, win32ui, win32con, pywintypes
    pos = <load the app>                # the app's own code now talks to the virtual printers
    if pos.Win32Raw is None:            # python-escpos not installed here: use the copy below,
        pos.Win32Raw = sim.Win32Raw     # which sends the same bytes as python-escpos 3.1
    pc = sim.Machine(["epson_tm_t88vi", "hp_laserjet"]); sim.use(pc)
    ... print ...
    pc.printer("EPSON TM-T88VI Receipt").jobs      # what came out on paper, line by line

What is simulated (it is a model, not the real devices):
  * win32print: EnumPrinters, GetDefaultPrinter, OpenPrinter, GetPrinter (Status and Attributes as
    Windows reports them: offline, out of paper, "Use Printer Offline"), StartDocPrinter (RAW),
    WritePrinter, EndDocPrinter... A job sent to a printer that is not ready waits in the queue
    and prints nothing, exactly like Windows does.
  * win32ui / win32con: the GDI calls the app's print_text_lines() makes (CreateDC,
    CreatePrinterDC, StartDoc, GetDeviceCaps, CreateFont, GetTextExtent, TextOut, ...). The
    driver draws the text at the font size asked for; whatever goes past the printable width of
    the paper is cut off (GDI does not wrap). Courier New is 0.6 em wide per character.
  * Win32Raw: same interface and same bytes as python-escpos 3.1 (ESC t 0 before the first
    text, ESC d 6 + GS V 0 for cut(), ESC p 0/1 50 50 for cashdraw(2/5)). When the real
    python-escpos is installed, the app uses the real one against the fake win32print instead.
  * Each printer interprets the bytes it receives as its firmware would:
      escpos     Epson, Bixolon, Citizen, Xprinter, Star in ESC/POS emulation: text wraps at the
                 printer's column count, GS V cuts (if it has a cutter), ESC p kicks the drawer.
      star_line  a Star in Star Line mode: ESC/POS commands it does not know come out as stray
                 letters, and there is no cut (the paper is "garbled").
      raster     a Star TSP100-series in its default Star mode: raster graphics only, so raw text
                 prints nothing at all.
      pcl        an office laser printer: text without carriage returns stair-steps across the
                 page (garbled).
      reject     Microsoft Print to PDF / XPS: Windows refuses a RAW job (error 1804).
    and each driver handles normal Windows (GDI) printing:
      gdi        draws the text; receipt drivers cut at the end of the document if the printer
                 has a cutter.
      text_only  "Generic / Text Only": turns the text back into plain characters for the printer.
      file       Microsoft Print to PDF, XPS, OneNote, Fax: without an output file Windows opens
                 a "Save as" (or Fax) window; Machine.dialog_answer says what the person does.
"""
import os
import sys
import types

# ---------------------------------------------------------------- Windows constants
PRINTER_ENUM_LOCAL, PRINTER_ENUM_CONNECTIONS, PRINTER_ENUM_NAME = 0x2, 0x4, 0x8
PRINTER_STATUS = {"paused": 0x1, "error": 0x2, "paper_jam": 0x8, "paper_out": 0x10, "offline": 0x80,
                  "not_available": 0x1000, "door_open": 0x400000}
PRINTER_ATTRIBUTE_LOCAL, PRINTER_ATTRIBUTE_WORK_OFFLINE = 0x40, 0x400
# How Windows shows a job waiting in the queue of a printer in each state (JOB_INFO_1 Status):
# "Error - Printing" for a printer that is off or has a problem, "Paper out" when the driver
# says so, plain "waiting" while the queue is paused, and for "silent": a printer that cannot
# print (out of paper, say) but whose driver tells Windows nothing at all.
HELD_JOB_STATUS = {"offline": 0x12, "paper_out": 0x42, "paper_jam": 0x12, "door_open": 0x12, "error": 0x12,
                   "not_available": 0x12, "paused": 0, "use_offline": 0, "silent": 0}
JOB_CONTROL_DELETE = 5
_NEXT_JOB = [100]


def _new_job_id():
    _NEXT_JOB[0] += 1
    return _NEXT_JOB[0]
HORZSIZE, VERTSIZE, HORZRES, VERTRES, LOGPIXELSX, LOGPIXELSY = 4, 6, 8, 10, 88, 90
PHYSICALWIDTH, PHYSICALHEIGHT, PHYSICALOFFSETX, PHYSICALOFFSETY = 110, 111, 112, 113
CODEPAGES = {0: "cp437", 2: "cp850", 3: "cp860", 4: "cp863", 5: "cp865", 16: "cp1252", 17: "cp866",
             18: "cp852", 19: "cp858"}
COURIER_WIDTH = 0.6         # Courier New: every character is 0.6 em wide
COURIER_CELL = 1.1328       # ascent + descent of Courier New, in em (a positive font height is the cell)
READABLE_PT = 6             # smaller text than this cannot be read on a receipt


class PyWinError(Exception):
    """pywintypes.error: (winerror, funcname, strerror)."""
    def __init__(self, winerror, funcname, strerror):
        super().__init__(winerror, funcname, strerror)
        self.winerror, self.funcname, self.strerror = winerror, funcname, strerror


class Win32uiError(Exception):
    """win32ui.error"""


# ---------------------------------------------------------------- the models
# columns = characters per line in the printer's standard font (Font A, 12 x 24 dots) = dots // 12
MODELS = {
    "epson_tm_t88vi": dict(name="EPSON TM-T88VI Receipt", brand="Epson", model="TM-T88VI", paper=80,
                           dpi=180, dots=512, raw="escpos", driver="gdi", cutter=True, page_mm=297),
    "epson_tm_t20iii": dict(name="EPSON TM-T20III Receipt", brand="Epson", model="TM-T20III", paper=80,
                            dpi=203, dots=576, raw="escpos", driver="gdi", cutter=True, page_mm=297),
    "star_tsp143_star": dict(name="Star TSP143IIIU", brand="Star", model="TSP143IIIU (Star Line mode, as shipped)",
                             paper=80, dpi=203, dots=576, raw="star_line", driver="gdi", cutter=True, page_mm=3276),
    "star_tsp100_raster": dict(name="Star TSP100 Cutter (TSP143)", brand="Star", model="TSP143 (Star graphic mode)",
                               paper=80, dpi=203, dots=576, raw="raster", driver="gdi", cutter=True, page_mm=3276),
    "star_tsp143_escpos": dict(name="Star TSP143IIIU", brand="Star", model="TSP143IIIU (switched to ESC/POS)",
                               paper=80, dpi=203, dots=576, raw="escpos", driver="gdi", cutter=True, page_mm=3276),
    "bixolon_srp350iii": dict(name="BIXOLON SRP-350III", brand="Bixolon", model="SRP-350III", paper=80,
                              dpi=180, dots=512, raw="escpos", driver="gdi", cutter=True, page_mm=297),
    "citizen_cts310ii": dict(name="CITIZEN CT-S310II", brand="Citizen", model="CT-S310II", paper=80,
                             dpi=203, dots=576, raw="escpos", driver="gdi", cutter=True, page_mm=297),
    "xprinter_xp58": dict(name="XP-58", brand="Xprinter", model="XP-58 (58 mm, no cutter)", paper=58,
                          dpi=203, dots=384, raw="escpos", driver="gdi", cutter=False, page_mm=210),
    "generic_pos80_text_only": dict(name="POS-80C", brand="Generic (Rongta/Munbyn)", model="80 mm, 'Generic / Text Only' driver",
                                    paper=80, dpi=203, dots=576, raw="escpos", driver="text_only", cutter=True,
                                    page_mm=297),
    "hp_laserjet": dict(name="HP LaserJet Pro M404-M405 PCL 6", brand="HP", model="LaserJet Pro M404 (office, letter paper)",
                        paper=216, dpi=600, dots=4900, raw="pcl", driver="gdi", cutter=False, page_mm=271,
                        receipt=False),
    "ms_pdf": dict(name="Microsoft Print to PDF", brand="Microsoft", model="Print to PDF (makes a file)", paper=216,
                   dpi=600, dots=5100, raw="reject", driver="file", cutter=False, page_mm=279, receipt=False,
                   paperless=True),
    "ms_xps": dict(name="Microsoft XPS Document Writer", brand="Microsoft", model="XPS Document Writer", paper=216,
                   dpi=600, dots=5100, raw="reject", driver="file", cutter=False, page_mm=279, receipt=False,
                   paperless=True),
    "onenote": dict(name="OneNote (Desktop)", brand="Microsoft", model="Send to OneNote", paper=216, dpi=600,
                    dots=5100, raw="reject", driver="file", cutter=False, page_mm=279, receipt=False, paperless=True),
    "fax": dict(name="Fax", brand="Microsoft", model="Windows Fax", paper=216, dpi=200, dots=1700, raw="reject",
                driver="file", cutter=False, page_mm=279, receipt=False, paperless=True),
    "epson_offline": dict(name="EPSON TM-T88V Receipt", brand="Epson", model="TM-T88V, switched off (offline)",
                          paper=80, dpi=180, dots=512, raw="escpos", driver="gdi", cutter=True, page_mm=297,
                          state="offline"),
    "epson_printer100": dict(name="EPSON PRINTER100", brand="Epson", model="TM-T88V queue named EPSON PRINTER100 (the store's)",
                             paper=80, dpi=180, dots=512, raw="escpos", driver="gdi", cutter=True, page_mm=297),
}
WINDOWS_EXTRAS = ("ms_pdf", "ms_xps", "onenote", "fax")      # on (almost) every Windows 10/11 computer


class Job:
    """One print job as it came out on paper."""
    def __init__(self, kind, name):
        self.kind, self.name = kind, name        # kind: "raw" or "gdi"
        self.lines = []          # the paper, one string per printed line
        self.cut = False         # the paper was cut after this job
        self.garbled = False     # stray characters / wrong layout: a person would call it garbled
        self.wrapped = 0         # lines the printer had to break because they were wider than the paper
        self.clipped = 0         # characters cut off at the right edge (GDI text past the paper)
        self.smallest_pt = None  # the smallest text size used (GDI), in points
        self.drawer = []         # drawer pins kicked
        self.unknown = []        # commands this printer did not understand
        self.leftover = ""       # text sent without a final line feed (stays in the printer's buffer)
        self.output_file = None
        self.pages = 0
        self.job_id = None       # its id in the Windows queue

    @property
    def printed(self):
        return any(line.strip() for line in self.lines)

    @property
    def readable(self):
        small = self.smallest_pt is not None and self.smallest_pt < READABLE_PT
        return self.printed and not self.garbled and not small

    def text(self):
        return "\n".join(self.lines)


class VirtualPrinter:
    def __init__(self, key, name, brand, model, paper, dpi, dots, raw, driver, cutter, page_mm,
                 receipt=True, paperless=False, state="ready"):
        self.key, self.name, self.brand, self.model = key, name, brand, model
        self.paper, self.dpi, self.dots, self.page_mm = paper, dpi, dots, page_mm
        self.columns = dots // 12 if receipt else 80      # Font A is 12 dots wide
        self.raw, self.driver, self.cutter = raw, driver, cutter
        self.receipt, self.paperless, self.state = receipt, paperless, state
        self.jobs = []           # printed
        self.held = []           # waiting in the Windows queue (printer not ready)
        self.deleted = []        # taken out of the queue (SetJob JOB_CONTROL_DELETE)
        self.drawer_pin = 2      # the pin a cash drawer plugged into this printer opens on
        self.drawer_opened = 0
        self.reported = 0        # extra Status bits Windows shows although the printer works (e.g. SNMP "Offline")
        self.port = "USB001" if receipt else ("PORTPROMPT:" if paperless else "IP_192.168.1.20")

    def __repr__(self):
        return f"<{self.brand} {self.model} '{self.name}'>"

    # --- what Windows reports
    @property
    def status(self):
        return PRINTER_STATUS.get(self.state, 0) | self.reported

    @property
    def attributes(self):
        return PRINTER_ATTRIBUTE_LOCAL | (PRINTER_ATTRIBUTE_WORK_OFFLINE if self.state == "use_offline" else 0)

    def ready(self):
        return self.state == "ready"

    def finish(self, job, data=None, gdi=None):
        """The job reaches the printer (or waits in the queue if the printer is not ready)."""
        if not self.ready():
            self.held.append((job, data, gdi))
            return
        if data is not None:
            {"escpos": self._escpos, "star_line": self._star_line, "raster": self._raster,
             "pcl": self._pcl}[self.raw](data, job)
        if gdi is not None:
            self._render_gdi(gdi, job)
        for pin in job.drawer:
            if pin == self.drawer_pin:
                self.drawer_opened += 1
        self.jobs.append(job)

    def release(self):
        """The printer is ready again: Windows sends it the jobs that were waiting."""
        self.state = "ready"
        held, self.held = self.held, []
        for job, data, gdi in held:
            self.finish(job, data, gdi)

    def mark(self):
        return len(self.jobs)

    def since(self, mark):
        return self.jobs[mark:]

    # --- firmware: ESC/POS
    def _escpos(self, data, job):
        cols, buf, cp, i = self.columns, [], "cp437", 0

        def newline(auto=False):
            job.lines.append("".join(buf))
            buf.clear()
            if auto:
                job.wrapped += 1

        def arg(k):
            return data[i + k] if i + k < len(data) else 0
        while i < len(data):
            b = data[i]
            if b == 0x0A:
                newline()
                i += 1
            elif b in (0x0D, 0x00):
                i += 1
            elif b == 0x0C:                   # form feed: in standard mode, print what is in the buffer
                if buf:
                    newline()
                i += 1
            elif b == 0x09:
                buf.extend(" " * (8 - len(buf) % 8))
                i += 1
            elif b == 0x1B:
                c = arg(1)
                if c == 0x40:                 # ESC @ initialise
                    buf.clear()
                    cp = "cp437"
                    i += 2
                elif c == ord("t"):           # ESC t n  character code table
                    cp = CODEPAGES.get(arg(2), cp)
                    if arg(2) not in CODEPAGES:
                        job.unknown.append(f"ESC t {arg(2)}")
                    i += 3
                elif c == ord("d"):           # ESC d n  print and feed n lines
                    if buf:
                        newline()
                    job.lines.extend([""] * arg(2))
                    i += 3
                elif c == ord("J"):
                    if buf:
                        newline()
                    i += 3
                elif c == ord("p"):           # ESC p m t1 t2  drawer kick
                    m = arg(2)
                    job.drawer.append(2 if m in (0, 48) else 5 if m in (1, 49) else None)
                    i += 5
                elif c in (ord("!"), ord("E"), ord("a"), ord("-"), ord("M"), ord("G"), ord("{"), ord("R")):
                    i += 3
                else:
                    job.unknown.append(f"ESC {c:#04x}")
                    job.garbled = True
                    i += 2
            elif b == 0x1D:
                c = arg(1)
                if c == ord("V"):             # GS V m [n]  cut
                    m = arg(2)
                    i += 4 if m in (65, 66, 97, 98, 103, 104) else 3
                    if buf:
                        newline()
                    if self.cutter:
                        job.cut = True
                elif c in (ord("!"), ord("B"), ord("L"), ord("W")):
                    i += 3 if c in (ord("!"), ord("B")) else 4
                else:
                    job.unknown.append(f"GS {c:#04x}")
                    job.garbled = True
                    i += 2
            elif b < 0x20:
                job.unknown.append(f"control {b:#04x}")
                job.garbled = True
                i += 1
            else:
                if len(buf) >= cols:          # the line is full: the printer moves to the next one
                    newline(auto=True)
                buf.append(bytes([b]).decode(cp))
                i += 1
        job.leftover = "".join(buf)

    # --- firmware: Star Line mode (receives ESC/POS bytes it does not speak)
    def _star_line(self, data, job):
        cols, buf, i = self.columns, [], 0

        def newline(auto=False):
            job.lines.append("".join(buf))
            buf.clear()
            if auto:
                job.wrapped += 1
        while i < len(data):
            b = data[i]
            if b == 0x0A:
                newline()
                i += 1
            elif b == 0x1B and i + 1 < len(data) and data[i + 1] == ord("d") and i + 2 < len(data) and data[i + 2] in (0, 1, 2, 3, 48, 49, 50, 51):
                if buf:
                    newline()
                job.cut = self.cutter
                i += 3
            elif b == 0x1B and i + 1 < len(data) and data[i + 1] == ord("@"):
                buf.clear()
                i += 2
            elif b in (0x1B, 0x1D):           # not a Star command: the bytes after it print as letters
                job.unknown.append(f"{b:#04x} {data[i + 1] if i + 1 < len(data) else 0:#04x}")
                job.garbled = True
                i += 1
            elif b < 0x20:
                i += 1
            else:
                if len(buf) >= cols:
                    newline(auto=True)
                buf.append(bytes([b]).decode("cp437"))
                i += 1
        job.leftover = "".join(buf)

    def _raster(self, data, job):
        """Raster-only firmware: text and ESC/POS commands are ignored. Nothing comes out."""
        job.unknown.append(f"{len(data)} bytes of non-raster data ignored")

    def _pcl(self, data, job):
        """An office laser printer: plain text prints, but a line feed without a carriage return
        moves down without going back to the left edge (stair-stepping)."""
        col, line, i = 0, "", 0
        while i < len(data):
            b = data[i]
            if b == 0x0A:
                job.lines.append(line)
                line = " " * col
                if col:
                    job.garbled = True
                i += 1
            elif b == 0x0D:
                col = 0
                line = ""
                i += 1
            elif b == 0x1B:                   # PCL escape it does not know: skipped, with its letter
                job.unknown.append(f"ESC {data[i + 1] if i + 1 < len(data) else 0:#04x}")
                i += 2
            elif b < 0x20:
                i += 1
            else:
                ch = bytes([b]).decode("cp437")
                line += ch
                col += 1
                i += 1
        if line.strip():
            job.lines.append(line)

    # --- driver: GDI
    def page_px(self):
        return self.dots, int(self.page_mm * self.dpi / 25.4)

    def _render_gdi(self, gdi, job):
        """gdi: list of pages, each a list of (x, y, text, font_height)."""
        width, height = self.page_px()
        job.pages = len(gdi)
        if self.driver == "text_only":       # Generic / Text Only: plain characters again, CR LF, form feed
            data = b"".join(text.encode("cp437", "replace") + b"\r\n" for page in gdi for _, _, text, _ in sorted(page, key=lambda t: t[1])) + b"\x0c"
            self._escpos(data, job)
            job.cut = False                  # the generic driver sends no cut command
            return
        for page in gdi:
            for x, y, text, h in sorted(page, key=lambda t: t[1]):
                em = h / COURIER_CELL if h > 0 else -h
                advance = max(int(round(em * COURIER_WIDTH)), 1)
                pt = em * 72 / self.dpi
                job.smallest_pt = pt if job.smallest_pt is None else min(job.smallest_pt, pt)
                if y < 0 or y + abs(h) > height:
                    job.clipped += len(text)
                    continue
                fits = max((width - x) // advance, 0)
                if len(text.rstrip()) > fits:
                    job.clipped += len(text.rstrip()) - fits
                job.lines.append(text[:fits].rstrip())
        if self.driver == "gdi" and self.receipt and self.cutter:
            job.cut = True                   # receipt drivers cut at the end of the document


class Machine:
    """A Windows computer with some printers installed."""
    def __init__(self, keys, default=None, extras=WINDOWS_EXTRAS, states=None):
        self.printers = []
        for key in list(keys) + [k for k in extras if k not in keys]:
            spec = dict(MODELS[key])
            if states and key in states:
                spec["state"] = states[key]
            self.printers.append(VirtualPrinter(key, **spec))
        self.default = default or (self.printers[0].name if self.printers else None)
        self.dialogs = []            # "Save as" / Fax windows Windows opened
        self.dialog_answer = None    # what the person does in such a window: a file path, or None = Cancel

    def printer(self, name_or_key):
        for p in self.printers:
            if name_or_key in (p.key, p.name) or str(name_or_key).lower() == p.name.lower():
                return p
        return None

    def mark(self):
        return {p.name: p.mark() for p in self.printers}

    def since(self, mark):
        return {p.name: p.since(mark.get(p.name, 0)) for p in self.printers if p.since(mark.get(p.name, 0))}


_CURRENT = [None]


def use(machine):
    _CURRENT[0] = machine
    return machine


def _machine():
    if _CURRENT[0] is None:
        raise RuntimeError("no virtual machine in use (call sim_printers.use(machine))")
    return _CURRENT[0]


def _find(name):
    p = _machine().printer(name) if name else None
    return p


# ---------------------------------------------------------------- fake win32print
class _Handle:
    def __init__(self, printer):
        self.printer, self.job, self.data, self.closed = printer, None, b"", False


def EnumPrinters(flags, name=None, level=1):
    out = []
    for p in _machine().printers:
        if level == 1:
            out.append((0x00800000, f"{p.name},{p.brand} {p.model},", p.name, ""))
        elif level == 2:
            out.append(GetPrinter(_Handle(p), 2))
        elif level == 4:
            out.append({"pPrinterName": p.name, "pServerName": None, "Attributes": p.attributes})
        else:
            raise PyWinError(124, "EnumPrinters", "The system call level is not correct.")
    return tuple(out)


def GetDefaultPrinter():
    m = _machine()
    if not m.default:
        raise PyWinError(2, "GetDefaultPrinter", "The system cannot find the file specified.")
    return m.default


def OpenPrinter(name, defaults=None):
    p = _find(name)
    if p is None:
        raise PyWinError(1801, "OpenPrinter", "The printer name is invalid.")
    return _Handle(p)


def ClosePrinter(handle):
    handle.closed = True


def GetPrinter(handle, level=2):
    p = handle.printer
    return {"pServerName": None, "pPrinterName": p.name, "pShareName": "", "pPortName": p.port,
            "pDriverName": f"{p.brand} {p.model}", "pComment": "", "pLocation": "", "pDevMode": None,
            "pSepFile": "", "pPrintProcessor": "winprint", "pDatatype": "RAW", "pParameters": "",
            "pSecurityDescriptor": None, "Attributes": p.attributes, "Priority": 1, "DefaultPriority": 0,
            "StartTime": 0, "UntilTime": 0, "Status": p.status, "cJobs": len(p.held), "AveragePPM": 0}


def StartDocPrinter(handle, level, docinfo):
    docname, output, datatype = docinfo
    p = handle.printer
    if datatype == "RAW" and p.raw == "reject":
        raise PyWinError(1804, "StartDocPrinter", "The specified datatype is invalid.")
    handle.job, handle.data = Job("raw", docname), b""
    handle.job.job_id = _new_job_id()
    return handle.job.job_id            # the job id, as Windows returns it


def StartPagePrinter(handle):
    if handle.job is None:
        raise PyWinError(6, "StartPagePrinter", "The handle is invalid.")


def WritePrinter(handle, data):
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("WritePrinter: a bytes-like object is required")
    if handle.job is None:
        raise PyWinError(6, "WritePrinter", "The handle is invalid.")
    handle.data += bytes(data)
    return len(data)


def EndPagePrinter(handle):
    pass


def EndDocPrinter(handle):
    if handle.job is None:
        raise PyWinError(6, "EndDocPrinter", "The handle is invalid.")
    job, data, handle.job = handle.job, handle.data, None
    handle.printer.finish(job, data=data)


def _job_info(printer, job):
    return {"JobId": job.job_id, "pPrinterName": printer.name, "pDocument": job.name, "pDatatype": "RAW",
            "pStatus": None, "Status": HELD_JOB_STATUS.get(printer.state, 0x12), "TotalPages": 1, "PagesPrinted": 0}


def EnumJobs(handle, first, count, level=1):
    held = handle.printer.held[first:first + count]
    return tuple(_job_info(handle.printer, j) for j, _, _ in held)


def GetJob(handle, job_id, level=1):
    for j, _, _ in handle.printer.held:
        if j.job_id == job_id:
            return _job_info(handle.printer, j)
    raise PyWinError(87, "GetJob", "The parameter is incorrect.")      # not in the queue (any more)


def SetJob(handle, job_id, level, info, command):
    p = handle.printer
    for entry in p.held:
        if entry[0].job_id == job_id:
            if command == JOB_CONTROL_DELETE:
                p.held.remove(entry)
                p.deleted.append(entry[0])
            return
    raise PyWinError(87, "SetJob", "The parameter is incorrect.")


# ---------------------------------------------------------------- fake win32ui (GDI)
class _Font:
    def __init__(self, spec):
        self.spec = dict(spec)
        self.height = int(spec.get("height", 0)) or -12

    def advance(self, dpi):
        em = self.height / COURIER_CELL if self.height > 0 else -self.height
        return max(int(round(em * COURIER_WIDTH)), 1), int(round(em * COURIER_CELL))


class _DC:
    def __init__(self):
        self.printer = None
        self.font = _Font({"name": "System", "height": 50})
        self.pages = None
        self.page = None
        self.doc = None
        self.output_file = None
        self.deleted = False

    def CreatePrinterDC(self, name=None):
        p = _find(name) if name else _find(GetDefaultPrinter())
        if p is None:
            raise Win32uiError("CreatePrinterDC failed")
        self.printer = p

    def GetDeviceCaps(self, index):
        p = self.printer
        width, height = p.page_px()
        return {LOGPIXELSX: p.dpi, LOGPIXELSY: p.dpi, HORZRES: width, VERTRES: height,
                HORZSIZE: int(width * 25.4 / p.dpi), VERTSIZE: int(height * 25.4 / p.dpi),
                PHYSICALWIDTH: width, PHYSICALHEIGHT: height, PHYSICALOFFSETX: 0, PHYSICALOFFSETY: 0}[index]

    def StartDoc(self, docname, output_file=None):
        p = self.printer
        if p.driver == "file" and not output_file:
            m = _machine()
            m.dialogs.append((p.name, docname))       # Windows opens "Save Print Output As" (or the Fax window)
            if not m.dialog_answer:
                raise Win32uiError("StartDoc failed")  # the person pressed Cancel
            output_file = m.dialog_answer
        self.doc, self.pages, self.output_file = Job("gdi", docname), [], output_file
        self.doc.job_id = _new_job_id()
        # pywin32's win32ui StartDoc returns None (not the job id)

    def StartPage(self):
        if self.doc is None:
            raise Win32uiError("StartPage failed")
        self.page = []

    def EndPage(self):
        if self.page is None:
            raise Win32uiError("EndPage failed")
        self.pages.append(self.page)
        self.page = None

    def SelectObject(self, obj):
        old, self.font = self.font, obj
        return old

    def GetTextExtent(self, text):
        adv, cell = self.font.advance(self.printer.dpi)
        return len(text) * adv, cell

    def TextOut(self, x, y, text):
        if self.page is None:
            raise Win32uiError("TextOut outside a page")
        self.page.append((x, y, text, self.font.height))

    def EndDoc(self):
        if self.doc is None:
            raise Win32uiError("EndDoc failed")
        job, pages, self.doc = self.doc, self.pages, None
        p = self.printer
        if p.driver == "file":
            job.output_file = self.output_file
            lines = [t for page in pages for _, _, t, _ in sorted(page, key=lambda e: e[1])]
            with open(self.output_file, "wb") as f:     # stands in for the PDF/XPS the driver writes
                f.write(b"%PDF-1.7\n% virtual printer output\n" + "\n".join(lines).encode("utf-8") + b"\n%%EOF\n")
        p.finish(job, gdi=pages)

    def AbortDoc(self):
        self.doc, self.pages, self.page = None, None, None

    def DeleteDC(self):
        self.deleted = True


def CreateDC():
    return _DC()


def CreateFont(spec):
    return _Font(spec)


# ---------------------------------------------------------------- python-escpos 3.1 Win32Raw (same bytes)
class DeviceNotFoundError(Exception):
    pass


class Win32Raw:
    """Stands in for escpos.printer.Win32Raw (python-escpos 3.1) when it is not installed:
    same calls to win32print, same bytes for text(), cut() and cashdraw()."""

    def __init__(self, printer_name="", *args, **kwargs):
        self.printer_name = printer_name
        self._device = False
        self._codepage_sent = False

    @property
    def device(self):
        if self._device is False:
            self._device = None
            self.open()
        return self._device

    def open(self, job_name="python-escpos", raise_not_found=True):
        win32print = sys.modules["win32print"]
        try:
            self.printer_name = self.printer_name or win32print.GetDefaultPrinter()
            names = {p["pPrinterName"] for p in win32print.EnumPrinters(PRINTER_ENUM_NAME, "", 4)}
            assert self.printer_name in names, "Incorrect printer name"
            self._device = win32print.OpenPrinter(self.printer_name)
            self.current_job = win32print.StartDocPrinter(self._device, 1, (job_name, "", "RAW"))
            win32print.StartPagePrinter(self._device)
        except (AssertionError, PyWinError) as e:
            self._device = None
            if raise_not_found:
                raise DeviceNotFoundError(f"Unable to start a print job for the printer {self.printer_name}:\n{e}")

    def close(self):
        if self._device is False or self._device is None:
            return
        win32print = sys.modules["win32print"]
        win32print.EndPagePrinter(self._device)
        win32print.EndDocPrinter(self._device)
        win32print.ClosePrinter(self._device)
        self._device = False

    def _raw(self, msg):
        if not self.device:
            raise DeviceNotFoundError("Printer job not opened")
        sys.modules["win32print"].WritePrinter(self.device, msg)

    def text(self, txt):
        data = str(txt).encode("cp437", "replace")
        if not self._codepage_sent:
            data = b"\x1bt\x00" + data
            self._codepage_sent = True
        self._raw(data)

    def cut(self, mode="FULL", feed=True):
        self._raw((b"\x1bd\x06" if feed else b"") + (b"\x1dV\x00" if mode.upper() != "PART" else b"\x1dV\x01"))

    def cashdraw(self, pin):
        if pin not in (2, 5):
            raise ValueError("Valid pin must be set to send pulse: 2 or 5")
        self._raw(b"\x1bp" + (b"\x00" if pin == 2 else b"\x01") + b"\x32\x32")


# ---------------------------------------------------------------- installing the fakes
def install():
    """Put fake win32print, win32ui, win32con and pywintypes into sys.modules (before the app is
    loaded). Harmless to call twice."""
    if getattr(sys.modules.get("win32print"), "_virtual", False):
        return
    pywintypes = types.ModuleType("pywintypes")
    pywintypes.error = PyWinError
    win32print = types.ModuleType("win32print")
    for fn in (EnumPrinters, GetDefaultPrinter, OpenPrinter, ClosePrinter, GetPrinter, StartDocPrinter,
               StartPagePrinter, WritePrinter, EndPagePrinter, EndDocPrinter, EnumJobs, GetJob, SetJob):
        setattr(win32print, fn.__name__, fn)
    win32print.PRINTER_ENUM_LOCAL, win32print.PRINTER_ENUM_CONNECTIONS = PRINTER_ENUM_LOCAL, PRINTER_ENUM_CONNECTIONS
    win32print.PRINTER_ENUM_NAME = PRINTER_ENUM_NAME
    win32print.PRINTER_ATTRIBUTE_WORK_OFFLINE = PRINTER_ATTRIBUTE_WORK_OFFLINE
    win32print.JOB_CONTROL_DELETE = JOB_CONTROL_DELETE
    for state, bit in PRINTER_STATUS.items():
        setattr(win32print, "PRINTER_STATUS_" + state.upper(), bit)
    win32ui = types.ModuleType("win32ui")
    win32ui.CreateDC, win32ui.CreateFont, win32ui.error = CreateDC, CreateFont, Win32uiError
    win32con = types.ModuleType("win32con")
    for k in ("HORZSIZE", "VERTSIZE", "HORZRES", "VERTRES", "LOGPIXELSX", "LOGPIXELSY", "PHYSICALWIDTH",
              "PHYSICALHEIGHT", "PHYSICALOFFSETX", "PHYSICALOFFSETY"):
        setattr(win32con, k, globals()[k])
    for m in (pywintypes, win32print, win32ui, win32con):
        m._virtual = True
        sys.modules[m.__name__] = m


def real_escpos_bytes():
    """The bytes the REAL python-escpos sends for text/cut/cashdraw (None if it is not installed),
    next to what the stand-in Win32Raw sends, to check that they match."""
    try:
        from escpos.printer import Dummy
    except Exception:
        return None
    out = {}
    for label, call in (("text", lambda p: (p.text("Cola 12 oz  $1.25\n"), p.text("TOTAL: $1.25\n"))),
                        ("cut", lambda p: p.cut()), ("cashdraw2", lambda p: p.cashdraw(2)),
                        ("cashdraw5", lambda p: p.cashdraw(5))):
        real = Dummy()
        call(real)

        class Mine(Win32Raw):
            def __init__(self):
                super().__init__("x")
                self.output = b""

            def _raw(self, msg):
                self.output += msg
        mine = Mine()
        call(mine)
        out[label] = (real.output, mine.output)
    return out


def describe(machine):
    return ", ".join(f"{p.name}" for p in machine.printers)
