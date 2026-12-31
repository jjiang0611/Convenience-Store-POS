# POS System

> This is the public copy of a point-of-sale system in daily use at a convenience store. The store's name, address and phone number have been replaced with example details ("Example Mart").

This is a side project created to use prior existing technologies to build a minimal POS system without the need for a barcode scanner.

Technologies Used: Partner Brand Customer Pole Display CD-7220, Epson Brand Receipt Printer TM-T20III, HP TouchScreen Laptop (Probably Pavilion or something I forgot the model)

Coded through Python and used libraries such as Serial, Tkinter, json, OS, datetime, platform, escpos
- Serial (pyserial) is used for standard communication with devices such as the customer display
- Tkinter is used for the majority of the User Interface
- JSON is used for storing the information recorded for each transaction
- OS is used for accessing the file system for the transaction file, reading and writing in it
- datetime is used for displaying times and recording dates for the transactions
- platform is used for robustness in using the program in different OS systems
- escpos is the most popular use for printers included with a POS system.
- reportlab is used to create the PDF financial report

## Files

| File | What it is |
|---|---|
| `FDisplay 8-27-26.py` | **The current application.** All features below describe this file. |
| `requirements.txt` | The Python packages the app needs. |
| `build.bat` | Builds `Example POS.exe` (see [Building the .exe](#building-the-exe)). |
| `.github/workflows/build-windows.yml` | Makes GitHub build, check and package `Example POS.exe` on a Windows machine (see [Download](#download-the-ready-to-run-windows-package)). |
| `packaging/` | The quick-start text that goes into the download, and the script that checks each build. |

There is no packaged `.exe` stored in the repo itself: download the ready-made package (see [Download](#download-the-ready-to-run-windows-package)), run the `.py` file (see [Setup](#setup)), or build the exe yourself with `build.bat`.

Files the app creates in the folder it is run from (they are not part of the repo):

| File | Contents |
|---|---|
| `Ftransactions.json` | Every completed sale (see [Data format](#data-format)). |
| `last_backup.json` | Remembers which month was last saved, and when. |
| `transactions_backup_YYYY-MM.json` | Monthly copy of the transaction file. |
| `financial_report_YYYYMMDD_HHMMSS.pdf` | A financial report (made by **Print Report**, and by the monthly save). |
| `products.csv` | The product list and stock counts: id, barcode (optional), name, price, stock, case_size (see [Barcode scanner and stock](#barcode-scanner-and-stock)). |
| `products.previous.csv` | The version of `products.csv` from before the latest save, kept as a safety net. |
| `products_backup_YYYY-MM.csv` | Monthly copy of `products.csv`, made together with the transaction backup. |
| `stock_removed.csv` | The record of destroyed or lost stock (see [Barcode scanner and stock](#barcode-scanner-and-stock)). |
| `stock_removed_backup_YYYY-MM.csv` | Monthly copy of `stock_removed.csv`. |
| `pos_errors.log` | The error log: what went wrong and when (see [Error log](#error-log)). When it reaches 1 MB it becomes `pos_errors.log.1` (and `.1` becomes `.2`; the oldest is dropped), so it never takes more than about 3 MB. |

## Download the ready-to-run Windows package

You do not need Python on the register. GitHub builds the Windows program for you on a real Windows machine (the workflow "Build Windows package") and packages it as a small download: `Example POS.exe`, one self-contained file, plus a `READ ME FIRST.txt` with the quick-start.

**Latest build:** on GitHub open **Actions**, then **Build Windows package**, open the newest run with a green tick, and download **`Example-POS-windows`** under *Artifacts*. You need to be signed in to GitHub, and artifacts are kept for 30 days.

**A permanent download link (a Release):** push a version tag from a computer with this repo:

```bash
git tag v1.0.0
git push origin v1.0.0
```

A few minutes later the **Releases** page has `Example-POS-windows.zip`, which anyone with access to the repo can download. Use a new tag (`v1.0.1`, ...) for every new version.

**To run it:** unzip, copy `Example POS.exe` into a folder such as `C:\POS` (not `C:\Program Files`), and double-click it. Windows may show "Windows protected your PC" because the file is not digitally signed: click *More info*, then *Run anyway*. `READ ME FIRST.txt` lists what the register needs. On the first start the app offers **Hardware Setup** to find the customer display, receipt printer, cash drawer and scanner (see below).

**Every build is checked automatically before it is offered:**
- it is a 64-bit Windows program without a console window;
- the libraries and data files the app needs are inside it, including `escpos/capabilities.json` (without it the app crashes at start-up) and the printer library;
- the program is started on the build machine and the build only passes if the main window really appears.

A build that fails a check is not published. The run also keeps a screenshot of the program on Windows (`Example-POS-windows-screenshot`).

**What these checks do not cover:** the real hardware. The build machine has no customer display, receipt printer or cash drawer, so test those on the register after installing a new version.

## Using the register

**A barcode scanner is optional.** An item is rung up in one of three ways:
- **Scan its barcode** (see [Barcode scanner and stock](#barcode-scanner-and-stock)). The item goes into the cart with its real name and price, and its stock count goes down when the sale is completed.
- **Pick it from the product list, no scanner needed:** press **Products & Stock**, search by name, click the product and press **Add to Cart** (or Enter). Press it again to add another. The product list is `products.csv`, and a product does not need a barcode, so miscellaneous items you sell often (loose candy, a deli item...) can be saved there once with their price. Stock goes down when the sale is completed, exactly as with a scan.
- **Type its price**, for one-off items. These items are named "Item 1", "Item 2", ... automatically and have no stock count.

1. For a one-off item, type the price using the on-screen keypad or the keyboard (digits only, see below). Scanned or picked items need no typing.
2. Press **+** to add a typed price to the cart. Pressing **+** with nothing typed adds one more of the last item.
3. Repeat for every item. Mistakes: **Delete Selected Item** removes the highlighted cart line, **Cancel Sale (Clear Cart)** empties the cart.
4. Press **Total** (or Enter). The sale is **saved at once**: there is no payment question and no box to close. The customer display shows the total, and the register keeps showing it in big letters (`Sale #12: $4.49`) with a line under it: `Saved. The customer display shows TOTAL $4.49.` (or, if the display is not connected, to tell the customer the total). The next item rung up clears it. If it was a mistake, **Cancel Last** removes the sale again.
5. The cart is cleared. Press **Print Receipt** to print it. The cash drawer opens as the receipt starts printing (through the printer, or on its own port at the same time). The register does not wait for the printer: "Printing receipt..." shows in the header and you can ring up the next customer meanwhile.
6. **Total waits for the last receipt.** While it is still printing, Total says so; press it again once it has printed. If the receipt did not print, Total asks: **Yes** prints it again, **No** goes on without it, **Cancel** goes back. If the printer has not answered for 10 seconds, Total offers to finish the sale without waiting. **Cancel Last** of that sale also ends the wait.

**You know a press was taken.** Every button on the screen (also in Hardware Setup and the other windows), every choice and tick box clicks when touched, and a pressed key lights up for a moment. A key typed on the keyboard or numeric keypad clicks too and lights up its key on the screen (Enter lights up Total, Escape lights up C, `=` lights up Print Receipt). A barcode scanner's keys come much faster than a person types, so a scan clicks at most once (the scanner beeps itself). Turn the click off or on in **Hardware Setup > Key sound** (the keys still light up when it is off); the volume is Windows' volume. A click is played in the background, so a sound card or Bluetooth speaker that hangs cannot freeze the register.

**Price entry.** The decimal point is placed automatically: typing `2` `4` `9` gives `2.49`, `5` gives `0.05`, `1` `2` `0` `0` gives `12.00`. The `.` key is ignored. The largest price is 99999.99 (7 digits).

**Buttons**

| Button | What it does |
|---|---|
| `0`-`9`, `C` | Enter a price / clear what has been typed |
| **+** | Add the typed price to the cart (or +1 of the last item if nothing is typed) |
| **Total** | Finish the sale: save it at once and show the total to the customer |
| **View Report** | Open the financial report window |
| **Print Receipt** | Print the receipt of the most recent sale made in this session |
| **Cancel Last** | **Deletes the most recently saved transaction from the transaction file** (it asks first) and puts its scanned items back into stock. It does not cancel the cart. |
| **Products & Stock** | Opens the product list: search, add, edit, receive stock, delete |

**Keyboard**

| Key | Action |
|---|---|
| `0`-`9` (number row or keypad) | Type a price |
| A barcode scanner | A scan is read as a barcode, not as a price: digits typed faster than a person can, followed by Enter |
| Backspace | Remove the last digit |
| `+` | Add item |
| Enter / keypad Enter | Total |
| `=` | Print receipt of the last sale |
| Esc | Clear what has been typed |

## Hardware Setup (any display, printer, cash drawer and scanner)

The app is not tied to one model. The **Hardware Setup** button (lower left corner of the register) shows what the register uses for each device, with a **Test** button for each, and two ways to change it. The choices are saved in `pos_settings.json` next to the app.

- **Auto-detect & Test** (recommended): goes through the devices one at a time. It tries each COM port, speed and command set on the customer display and asks what you see; prints a short test slip on each receipt printer, first with receipt-printer commands and then through normal Windows printing, and asks whether it came out right and whether the numbers fit on one line; opens the cash drawer through the printer (pin 2, then pin 5) or on its own USB/COM port; and asks you to scan a barcode. Nothing is saved until you press **Save** at the end; **Cancel** puts everything back.
- **Idle greeting > Change**: the two lines the customer display shows while the register is not in use. The editor shows how they will look on your display (cut to its 16 or 20 characters), **Show on display** tries them without saving, and **Standard greeting** puts back "Welcome To / EXAMPLE MART". Lines longer than the display, or with letters a pole display cannot show (such as é or emoji), are refused. During a sale the item stays on the display; the new greeting appears once the cart is empty.
- **Store & receipt > Change**: the store name (shown in the register's header, at most 32 characters), address, city line, phone, and the two lines at the bottom of the receipt. A preview shows the receipt at your printer's width; an empty line is left off; plain letters only, since receipt printers cannot print accents. **Standard text** puts back the original lines, and with them the receipt is exactly as before.
- **Receipt printer > Status**: what Windows knows about the printer: its driver and port, what it reports (Ready, Out of paper, Cover open, Offline...), whether "Use Printer Offline" is on, and what waits in its print queue, with a line on what that means. **Check again** asks once more. To learn what your printer reports, take out the paper or open the cover and press Check again: if it still says Ready, its driver does not tell Windows (Windows' "Generic / Text Only" driver never does; the printer maker's own driver usually does), and the register finds out from the print queue instead (below).
- **Error log > Open**: opens `pos_errors.log` in Notepad. The row says how many problems it holds and when the latest was (see [Error log](#error-log)).
- **Key sound > Turn off / Turn on**: the click of buttons and keys (see [Using the register](#using-the-register)); saved at once.
- **Advanced Setup**: every setting by hand, with Test display, Print test slip and Open drawer buttons. Use it when you know the settings from the device's manual.
- **First start:** on a computer with no `pos_settings.json`, the app asks whether to run Auto-detect & Test. **No** keeps the standard settings: display on `COM3` at 9600 baud, 16 characters, standard commands; printer `EPSON PRINTER100` with receipt-printer commands on 80 mm paper; cash drawer through the printer on pin 2; keyboard scanner. These are the settings the app always used, so an existing register works as before.

What it covers:

| Device | Choices |
|---|---|
| Customer display | **Kind:** pole display on a COM / USB port; a second monitor facing the customer (full screen on the screen you choose, never the register's own screen); or a pole display plugged into the receipt printer. **Command sets:** standard (clear, then two lines), CD5220, Epson ESC/POS display commands, AEDEX. Speeds 2400 to 115200 baud; 16 or 20 characters per line. |
| Receipt printer | Any printer installed in Windows, including network printers (through Windows). **Receipt-printer commands** (ESC/POS: Epson, Bixolon, Citizen, Xprinter, most generic printers; cuts the paper and can open the drawer) or **normal Windows printing** (any printer, for example a Star printer in its factory mode or an office printer; the text is made small enough to fit). 80 mm or 58 mm paper; receipt lines are wrapped to the paper width. |
| Cash drawer | Plugged into the receipt printer (pin 2 or 5), or on its own USB or COM port with the open code from its manual (usually `7`). A drawer behind a printer that uses normal Windows printing is opened by the printer driver's own drawer option. |
| Barcode scanner | Types like a keyboard (most USB scanners, no setup), or sends barcodes to a COM port (USB serial emulation or RS-232) at any common speed. |

**When a device stops working the register keeps selling.** A red line in the header names the printer or drawer that is not working (printer not installed, offline, out of paper, or the last receipt did not print; drawer port missing) and opens Hardware Setup when clicked. The customer display has its own red note in the lower left, and a COM-port scanner its own red line in the header. A display or scanner that is plugged back in is reconnected by itself (the display within a minute, the scanner within two seconds).

**A receipt counts as printed only once Windows has sent it to the printer.** Before printing, the app asks Windows about the printer (offline, out of paper, paper jam, cover open, paused, "Use Printer Offline", not installed) and says so instead of printing. After printing, it watches the receipt in the Windows print queue until it has left it (normally well under a second):
- If Windows reports a problem with it (out of paper, offline, error, needs attention), the cashier is told why at once.
- If it is still waiting after 15 seconds (`PRINT_QUEUE_WAIT_S`) although Windows reports no problem, for example a printer out of paper whose driver does not say so, the cashier is told that the printer has not taken it.
- With the cash drawer opened through the printer, a receipt still waiting when the drawer's 15 seconds are up is given up at that moment (unless it is already printing), so the drawer does not pop open later.
- In each case the receipt is **taken out of the Windows queue**, so it does not print (and open the drawer) by surprise once the printer is fixed: press **Print Receipt** to print it again. If Windows does not allow that, the message says to cancel it in Printers & scanners.
- The same goes for test slips (Hardware Setup > Test). Total waits while a receipt is in the queue, as while it prints.
- Leaving the queue means the printer took the receipt; a printer that runs out of paper half way through and does not tell Windows still cannot be noticed.

**A device that is slow to answer never freezes the register.** Windows can take many seconds to answer about a printer shared from a computer that is switched off, a Bluetooth device that is off, or a USB adapter that has stalled. Every device has its own background worker (the receipt printer, the cash drawer on its own port, the customer display, and Windows' lists of printers and ports): keys, scans and the screen keep working while it waits, and a device that hangs holds up only itself.
- The header says "Printing receipt..." and, after 10 seconds, "Waiting for Windows: receipt printer (N s)".
- A cash drawer that could not be opened within 15 seconds stays shut (it must not pop open later), and you are told to open it with its key. The 15 seconds are checked after Windows has opened the print job, just before the open code is sent; once it is sent, Windows passes it to the printer as fast as the printer takes it.
- A drawer on its own port that hangs does not hold up the receipt: Total is free as soon as the receipt has printed.
- If the customer display falls behind, it skips the screens it missed and shows the newest one. A write it cannot finish within 2 seconds counts as a lost display.
- The lower left says "Connecting to the customer display..." while its port is being opened (at start-up, after a save, Restart Display).
- In Hardware Setup, Advanced Setup and Auto-detect & Test, a test shows "Testing..." or a "please wait" step while the device answers; Cancel works meanwhile. Advanced Setup's lists of ports and printers fill in a moment after it opens.
- Closing the app waits at most 2 seconds for the display's last clear.

## Try it without hardware (simulation)

`python tools/sim_register.py` (Windows: `py tools\sim_register.py`) runs the real app with simulated hardware and opens a second window, **Virtual hardware**. It shows the customer display (a CD-7220 on COM3), the receipt paper of "EPSON PRINTER100" and the cash drawer, and has a barcode scanner: type a barcode, or press one of the sample products. You can unplug the display or put the printer out of paper / offline to see how the app copes. The app's files go in `sim_data/`, never in the store's real folder, and no real printer or COM port is used. These are simulations of the devices, not the devices.

## Customer display

The display shows two lines (16 or 20 characters each, as set in Hardware Setup). If it cannot be opened, the app still works without it.

- **Item typed by price:** shows `Item 1 x1` and its price.
- **Item scanned:** shows the product name on line 1 and the price on line 2 (`x2  $1.25` when the same item is scanned again). Product names are cut to the display's line length, so short names read best.
- **Total pressed:** shows `TOTAL` and the amount. It stays up for 3 minutes (time for the customer to pay) before the idle screens may start.
- **App opened:** the display is cleared and the greeting appears half a second later (it used to stay blank for 90 seconds).
- **Idle:** the date/time and the idle greeting (standard: "Welcome To / EXAMPLE MART") alternate, 8 seconds each (the same time for both). They **never cover an item or a total**: while there are items in the cart the last item stays on the display for as long as it takes; after Total the `TOTAL` stays for 3 minutes; after anything else (a cancelled sale, a removed item) the idle screens start 90 seconds later. A new item or a new total always replaces the idle screens at once.
- **Turns off only between 12:00 am (midnight) and 4:00 am:** in that window, after 30 minutes with no key press or tap anywhere in the app, the display is blanked and the idle screens stop. At any other time of day it is never blanked: it keeps showing the idle screens (or the item or total). If the 30 quiet minutes run out before midnight, it goes off at midnight instead. A key press, tap or item wakes it at once (with items in the cart, the last item comes back instead of the greeting), and **at 4:00 am it comes back on by itself**.
- **Restart Display** (button in the lower left corner of the register): lets go of the display (its COM port, screen or printer), opens it again (in the background: "Restarting the display..." meanwhile) and redraws the screen (the item of a sale in progress, or the greeting). Use it when the display was unplugged and plugged back in, was switched on after the app started, or shows garbage. A line next to the button says `Display restarted (COM3)` (or the display's port), or in red why the display was not found. The sale in progress is not touched.
- **App closed:** closing the window blanks the display and releases the port. It is also blanked if the program ends because of an error.

"Off" means the screen is cleared. The display itself stays powered. If your model has a real power-off command, see `DISPLAY_OFF_BYTES` below. If the program is force-killed (for example Task Manager "End task") or the power is cut, nothing can clear the display and it keeps showing its last screen.

**Only one copy of the app can run at a time.** Starting a second one shows an "Already Running" message and exits, so two copies cannot fight over the display or the transaction file.

## Barcode scanner and stock

**What the scanner must be:** most USB scanners work like a keyboard: they "type" the digits of the barcode and then press Enter (or Tab). That kind needs no driver and no setup. Scanners that send no Enter also work (the scan is accepted after a quarter of a second of quiet). A scanner set to send barcodes to a COM port (USB serial or RS-232) also works once it is chosen in Hardware Setup. Only numeric barcodes (UPC-A, EAN-8, EAN-13 and similar) are read. Keep the register window active so the scanner's keystrokes reach it.

**Scanning an item:**
- **Known product:** it goes into the cart with its name and price, the customer display shows the name and price, and scanning it again adds one more to its line.
- **Unknown barcode:** a **New product** form opens (the same form as **New Product**). The app searches the internet for the product's name in the background (the screen never freezes) and fills it in; you can change it. **You type the price**, because the internet cannot tell your selling price, and the stock you have now. **Save** adds the product to `products.csv` and puts it into the cart. If there is no internet connection or no match, the form says so and you type the name yourself.
- **Misread check:** a barcode has 8, 12, 13 or 14 digits and a check digit. If an unknown scan fails that test (for example the scanner missed a digit) you are asked before it can be added, and the answer defaults to **No**.

**12-digit and 13-digit barcodes:** a US/Canada barcode (UPC-A) has 12 digits, and the same product is also written as 13 digits with a leading `0` (EAN-13). Some scanners can be set to send either, and Open Food Facts files these products under the 13-digit form. The app treats the two as the same barcode: a product saved as `096619985012` is found when `0096619985012` is scanned, and the other way round, and the internet search asks for the 13-digit form first and then the 12-digit one.

**Where the name comes from:** [Open Food Facts](https://world.openfoodfacts.org), a free open database that needs no account or key. It is strongest for food and grocery products and weaker for non-food ones. Each search sends only the barcode, from this computer, to openfoodfacts.org. Nothing else about the shop or the sale is sent. Products it does not know are typed in by hand once and then live in your own `products.csv`.

**How the app tells a scan from typing:** a person types digits 100 milliseconds or more apart, while a wired scanner types a whole barcode in a few milliseconds and a wireless (2.4 GHz or Bluetooth) one sends a digit every 20-40 milliseconds, with an occasional pause of 60-70. Four digits in a row that fast count as a scanner: the digits are kept out of the price box, and the Enter that follows does not trigger **Total**. A price you were half way through typing is left alone. The thresholds are in the settings below.

**Stock:**
- Each completed sale subtracts the scanned items from their stock counts. **Cancel Last** puts them back.
- A sale is never blocked because a count is wrong: stock can go below zero, and the Products window shows it in red.
- Items typed by price have no stock count.
- **Stock is counted in cases when it comes in.** The form for a new product asks **how many units fit in one case**, and that number is saved with the product (type `1` for something that does not come in cases). **Cases in stock** is then typed in cases and the app multiplies: 3 cases of 24 saves a stock of 72 units. Sales subtract single units, so the stock stays an exact count of units.
- To record a delivery, open **Products & Stock**, click the product and press **Receive Stock**: you type only the **number of cases**, and the box says `cases` right next to the number and shows what it comes to in units before you confirm. The first time for a product whose case size is not known yet (for example from an older file) it also asks how many units fit in a case, once, and keeps the answer.
- **Destroyed or lost stock (breakage, expiry...):** click the product and press **Remove Stock**. Type the amount and choose the unit next to it, **units** (default, for a dropped bottle) or **cases** (offered when the case size is known), pick a **reason** (Broken / dropped, Expired, Spoiled, Other) and press **Remove**. The box shows what it comes to (`= 24 units destroyed: stock 93 → 69 units`) and refuses more than is in stock. Every removal is written to **`stock_removed.csv`** (date and time, product, units removed, how it was entered, reason, stock before and after), which is also copied in the monthly save (`stock_removed_backup_YYYY-MM.csv`). A removal is not a sale, so it does not appear in the sales reports. To undo a mistake, use **Receive Stock** or correct the count in **Edit Product**.
- **Every number box shows its unit** next to it, so nobody has to guess whether `5` means cases or single units: `$` before the price on the register, `$ per unit`, `units per case` and `cases` in the product form (with `cases (= 72 units)` as you type), and `cases`, `units` in the stock boxes. The product list headings say `Price ($)`, `Stock (units)` and `Per case (units)`.
- An existing product's count is shown in single units (**Stock**) and in cases (**In cases**, for example `2 cases + 4`), and **Edit Product** shows and corrects it in single units.

**Products & Stock window** (the **Products & Stock** button): search by name, or scan a barcode into the search box to find it; **Add to Cart**, **New Product**, **Edit Product** (name, price, units in a case, stock, barcode), **Receive Stock** (a delivery, in cases), **Remove Stock** (destroyed or lost units, with a reason), and **Delete Product** (past sales are not changed). The barcode of a product is optional.

**`products.csv`** is a plain table with one product per row. The first line is the header:

```csv
id,barcode,name,price,stock,case_size
1,049000028911,Cola 12 oz,1.25,96,24
2,041220576388,Eggs Large 12ct,3.79,30,12
3,,Loose candy,0.25,100,50
```

`stock` is a number of single units; `case_size` is how many units fit in one case (blank = not known yet). A row without a `barcode` is a product that is sold by picking it from the list. An older file without the `case_size` column still loads.

- The `id` is generated by the app and never reused for another product.
- Every save keeps the previous version as `products.previous.csv`, and the monthly backup keeps a copy too.
- Use the **Products & Stock** window to make changes. If you do open the file in Excel, do not save it from there: Excel can turn barcodes into numbers like `1.23E+11` and drop leading zeros, and it locks the file so the app cannot save while it is open (the app says so and nothing is lost). Rows it cannot understand are skipped, never silently rewritten.
- If the file exists but cannot be read, the app says so and changes nothing, so a damaged file is never replaced by an empty one.

**First check on a new register:** scan a product that is not in the list. The form should say either `Found on the internet: ...` or `Not found on the internet`. `Could not search the internet` means the register has no connection or a firewall is blocking `world.openfoodfacts.org`; products can still be added by typing the name.

## Reports and backups

**View Report** shows every transaction (with its items), then:

- Total, Today's, This Week's (last 7 days) and This Month's sales
- **Monthly totals:** transactions and sales for every month from the first sale to the last (a month without sales is listed as zero)
- **Weekly totals (Monday to Sunday):** transactions and sales for every week, with the dates of the week (a week without sales is listed as zero). A week that is still going on is shown with what has been sold so far.
- Sales that have no usable date are listed on their own line, so the tables always add up to the total.
- Only if the file contains sales from an older version that recorded EBT / Debit Card: **Sales by payment method**.

The window has **Print Report** (creates the PDF and opens it), **Clear Report** (**permanently deletes all transactions** after a confirmation and restarts the IDs at 1) and **Confirm** (closes the window).

**The PDF** starts with the total sales (and number of transactions), then the **Sales by month** table, then the **Sales by week (Monday to Sunday)** table, then every transaction with its items, and the total again at the end. Tables that run onto a second page repeat their column titles.

**Monthly save.** In each calendar month the register saves, once: `Ftransactions.json` copied to `transactions_backup_YYYY-MM.json` (named after the month it was made in), `products.csv` copied to `products_backup_YYYY-MM.csv` if there is one, and a PDF report (`financial_report_....pdf`, with the monthly and weekly totals). When it happens:

- **At start-up**, if this month has not been saved yet, on any day of the month (so a store that is closed on the 1st, or an app started on the 3rd, is still covered). This shows a "Monthly Backup" message and opens the PDF.
- **While the register is open**, it checks once a minute whether a new month has begun. So a register left on past midnight on the 1st saves by itself in the first minute of the new month. This save is **quiet**: no pop-up and no PDF window, so a sale in progress is never interrupted, and it can take a moment on a very large sales file (about 1 second for 20,000 sales).
- The register header shows **"Last monthly save: <date>"**. If a save fails, it shows **"Monthly save FAILED - will retry"** in red; the month is not marked as done and it is tried again after 10 minutes (and at the next start-up).
- If there is no `Ftransactions.json` yet (a new install), nothing is saved and the month is not marked as done, so the save is made as soon as sales exist.
- A backup file is named after the month, so a second save in the same month (for example if `last_backup.json` is deleted) overwrites the first.

## Data format

`Ftransactions.json` is a list of transactions, one per completed sale:

```json
{
    "id": 12,
    "datetime": "2026-11-09 08:15:02",
    "products": [
        {"name": "Item 1", "price": 2.49, "qty": 1},
        {"name": "Item 2", "price": 10.99, "qty": 2}
    ],
    "total_amount": 24.47
}
```

Records written by older versions may also contain a `payment_method` (`"EBT"` or `"Debit Card"`); they still load and the reports keep showing it for those sales. New sales do not record one.

**An existing `Ftransactions.json` is added to, never replaced.** Put it next to `Example POS.exe` and start the app from that folder: new sales are added after the old ones and their numbers continue. To protect it:
- If the file is there but **cannot be read** (damaged, cut off, not a list of sales, or held by another program), the app says so at start-up and refuses to save sales over it; Total, View Report and Cancel Last show the reason and change nothing, and the cart is kept. Fix it by closing the other program, or by restoring the latest `transactions_backup_YYYY-MM.json` (sales made since then are only in the damaged file), or move the damaged file out of the folder to start a new one. The monthly save also refuses to back up a file it cannot read, so a backup is never a copy of a damaged file.
- A file saved by an editor with a byte-order mark (older Windows Notepad "UTF-8") is read normally. An empty file counts as no sales.
- Every save is written to `Ftransactions.json.tmp` first and only then replaces the real file, so a power cut or crash while saving leaves the previous file intact.

The whole file is rewritten on every sale, so keep backups of it.

Items rung up by scanning also record which product they were, so a deleted sale can put its stock back:

```json
{"name": "Cola 12 oz", "price": 1.25, "qty": 3, "product_id": 1, "barcode": "049000028911"}
```

Items typed by price have no `product_id` or `barcode`; an item picked from the list has a `product_id` and an empty `barcode` if the product has none. The price saved is the price at the time of the sale, so changing a product's price later does not change past sales.

## Setup

Requires Python 3.8 or newer on Windows (Tkinter comes with the standard Windows installer of Python).

```bash
pip install -r requirements.txt
python "FDisplay 8-27-26.py"
```

`pyserial` (customer display), `python-escpos` with `pywin32` (receipt printer) and `reportlab` (PDF reports) are each optional in the sense that the app still starts without them and shows a message when the missing feature is used.

**Hardware settings** (display, printer, cash drawer, scanner) are chosen in **Hardware Setup** and saved in `pos_settings.json`; the standard settings are `DEFAULT_SETTINGS` near the top of the file. If `pos_settings.json` cannot be read, the app says so and uses the standard settings without overwriting it.

**Written directly into the code** (edit the file to change it): the receipt text (store name, address, phone) in `receipt_chunks`.

**Settings at the top of the file**

| Setting | Meaning | Default |
|---|---|---|
| `TRANSACTION_FILE` | Where sales are saved | `Ftransactions.json` |
| `AUTO_DECIMAL` | Place the decimal point automatically while typing a price | `True` |
| `MAX_PRICE_DIGITS` | Longest price that can be typed | `7` |
| `MONTHLY_CHECK_MS` | How often the open register checks whether a new month has begun | 1 minute |
| `MONTHLY_RETRY_S` | Wait before trying a failed monthly save again | 10 minutes |
| `IDLE_SCREEN_MS` | How long each idle screen (date/time and Welcome) is shown; the same for both | 8 seconds |
| `STARTUP_GREETING_MS` | When the app opens, how soon the greeting appears on the customer display | half a second |
| `IDLE_START_MS` | Quiet time (empty cart) before the idle screens start | 90 seconds |
| `TOTAL_HOLD_MS` | How long `TOTAL` stays on the display after a sale before the idle screens may start | 3 minutes |
| `DISPLAY_OFF_START_HOUR`, `DISPLAY_OFF_END_HOUR` | The hours between which the display may be blanked (it comes back on at the end hour). `24` as the end means all day | `0` and `4` (12:00 am to 4:00 am) |
| `DISPLAY_OFF_AFTER_MS` | Time without a key press or tap, inside that window, before the display blanks | 30 minutes |
| `DISPLAY_STATUS_MS` | How long the Restart Display result stays next to the button | 15 seconds |
| `HARDWARE_CHECK_MS` | How often the register checks its devices and reconnects a display that came back | 1 minute |
| `LANE_STUCK_S` | A device still not answering after this long: the header says "Waiting for Windows", and Total offers to go on without the receipt | 10 seconds |
| `DRAWER_MAX_WAIT_S` | A cash drawer that could not be opened within this time stays shut | 15 seconds |
| `DRAWER_WRITE_TIMEOUT_S` | A cash drawer port that takes longer than this to take its open code is treated as stalled | 2 seconds |
| `KEY_FLASH_MS` | How long a pressed key stays lit | 120 ms |
| `PRINT_QUEUE_WAIT_S` | A receipt or test slip still waiting in the Windows print queue after this long is reported and taken out of the queue | 15 seconds |
| `DISPLAY_WRITE_TIMEOUT_S` | A pole display port that takes longer than this to take its bytes is treated as lost | 2 seconds |
| `DISPLAY_CLOSE_WAIT_S` | Closing the app waits at most this long for the display's last clear | 2 seconds |
| `SCANNER_RETRY_MS` | How often an unplugged COM-port scanner is looked for again | 2 seconds |
| `DISPLAY_OFF_BYTES` | Extra bytes sent to the display after clearing it, for a model-specific "power off" command (see the display's manual; it depends on its emulation mode). Empty means clear only. | `b""` |
| `PRODUCTS_FILE` | Where the product list and stock counts are saved | `products.csv` |
| `SCAN_MAX_GAP_S` | Digits closer together than this many seconds belong to one fast run (a scanner) | `0.08` |
| `SCAN_FAST_GAP_S` | A run whose keys all come closer together than this is a scanner after `SCAN_TRIGGER_DIGITS` digits; if only most of its gaps are (a wireless scanner's radio stall) it takes `SCAN_MIN_DIGITS` digits. A slower run (a cashier tapping keys quickly) is typing, even if Enter follows it quickly | `0.05` |
| `SCAN_TRIGGER_DIGITS` | How many very fast digits in a row make it a scanner and not a person | `4` |
| `SCAN_MIN_DIGITS` | Shortest scan accepted as a barcode | `6` |
| `SCAN_IDLE_MS` | A scan that sends no Enter is accepted after this much quiet | `250` |
| `LOOKUP_URL`, `LOOKUP_TIMEOUT_S` | The online database searched for unknown barcodes, and how long to wait for it | Open Food Facts, 6 seconds |

## Building the .exe

`build.bat` turns `FDisplay 8-27-26.py` into **one single file**, `Example POS.exe`, that runs on a Windows computer without Python installed. You normally do not need to run it yourself: GitHub runs this same file for every build (see [Download](#download-the-ready-to-run-windows-package)). Run it by hand only to build on your own Windows computer.

1. On a Windows computer, install **64-bit Python** from python.org with the `py` launcher option ticked.
2. Double-click `build.bat` (or run it in a terminal). It installs the packages from `requirements.txt` plus PyInstaller, then builds.
3. The result is `dist\Example POS.exe`. Copy it to the register and run it from a folder the program can write to (not `C:\Program Files`), because it saves its files next to where it is started.

**Rebuild after every change to the `.py` file.** The exe is a copy and does not update by itself. PyInstaller builds for the system it runs on, so the exe must be built on Windows.

What the build command does:

| Option | Why |
|---|---|
| `--onefile` | Everything in a single `.exe`. The first start is a little slower because the file unpacks itself first. |
| `--noconsole` | No black console window behind the app. Side effect: messages the app prints (for example "Could not open display") are not visible. To see them, run the `.py` file from a terminal instead. |
| `--name "Example POS"` | Names the output `Example POS.exe`. |
| `--collect-data escpos` | **Required.** python-escpos reads a data file, `capabilities.json`, when it is imported. Without this option the file is left out and the app crashes at start-up, before any window appears. |
| `--hidden-import=win32print`, `win32ui`, `serial`, `serial.tools.list_ports`, `reportlab` | Tell PyInstaller to include these packages even if it misses them. `win32print` is needed for the receipt printer. The app does not use `win32ui` or `serial.tools.list_ports` today, so those two are only a safety net. |
| `--clean --noconfirm` | Start from a fresh build every time and overwrite the old output without asking. |

The build creates the folders `build` and `dist` and a `.spec` file. They are not part of the repo and Git ignores them.

## Error log

The app writes what goes wrong, and when, to `pos_errors.log` in the folder it runs from (next to `Ftransactions.json`). The `.exe` has no console window, so without this file such errors would leave no trace. Open it with **Hardware Setup > Error log > Open**, or send it to whoever helps you with the register. It holds:

- **Every error and warning message** the app shows, with its title and text (`ERROR Message "Printer Error": ...`). Plain information messages are not written.
- **Device problems the register shows without a message**: the customer display or a COM-port scanner stopping, and the receipt printer or cash drawer in the red header line. Each is written **once per outage**, not at every check, with a line when it works again (`INFO Customer display: connected on COM3`). Failures while Hardware Setup is trying settings are expected and not written.
- **A receipt the cashier went on without** (it did not print, or the drawer did not open) and **a monthly save that failed**.
- **Anything that goes wrong unexpectedly**: a button or key that did not finish, background work that failed, or an error that stopped the register, each with the technical details (the traceback) that show where in the code it happened.
- `Register started` and `Register closed` lines. A `Register started` with no `Register closed` before it means the register was not closed normally (a crash, a power cut, or Windows shutting down with it open).

Each line starts with the date and time and a level: `INFO` (news, not a problem), `WARNING`, `ERROR`, `CRITICAL` (the register stopped). No sale, price or customer details are written. If the log cannot be written (disk full), the register carries on without it.

## Tests

The `tests` folder checks the app without any hardware and without touching real data: every test works in its own temporary folder, with simulated customer displays, printers, cash drawers and scanners of many brands (`tests/sim_displays.py`, `sim_printers.py`, `sim_drawers.py`, `sim_scanners.py`: each model is set up through the real Auto-detect & Test and then used for real sales), and a simulated clock where time matters (monthly save, the 12 am to 4 am display window). Together they cover ringing up sales, scanning, the product list and stock (cases, Remove Stock), reports and the PDF, the receipt, the customer display, the monthly save and the single-copy lock.

The background workers are tested with devices that answer slowly: `test_device_lane.py` (the worker itself), `test_printer_lane.py` (receipts, the drawer, Total waiting), `test_display_lane.py` (the display), `test_setup_lanes.py` (every setup window and wizard step), `test_print_queue.py` (the print queue watch and Printer status, against a simulated Windows print queue), `test_error_log.py` (the error log) and `test_acceptance_slow.py` (a whole session in which every device takes 3 seconds to answer: the register must never stop answering for more than 150 ms). Tests about *what* a device shows run the workers at once instead (`tests/sync_lanes.py`).

```bash
pip install -r requirements.txt
python tests/run_all.py
```

`python tests/run_all.py path/to/other_copy.py` tests another copy of the app, for example one in `backups`. On Linux without a screen, the tests are started under `xvfb-run` automatically if it is installed. The tests are not part of the `.exe`.

`backups/FDisplay_before_cleanup.py` and `backups/FDisplay_after_cleanup.py` are the app just before and just after the December 2026 cleanup (dead code removed, repeated code merged, faster reports). Both pass the same tests and give the same results; the app itself is still `FDisplay 8-27-26.py`.

## Known limitations

- The register does not record how a sale was paid (cash, card, EBT).
- Items typed by price have no name ("Item 1", ...) and no stock count, so reports cannot say what they were. Scanned items have real names.
- Products have no category: the customer display shows the product name (cut to 16 characters).
- The internet lookup only finds names, never prices, and Open Food Facts is strongest for food. It needs an internet connection; known products scan without one.
- Only numeric barcodes are read. Scanner prefixes (AIM code IDs such as `]E0`) and "ALT + keypad" keyboard mode are not handled: leave them off in the scanner's setup.
- **The hardware support was tested on simulated devices, not real ones** (14 displays, 12 printers, 16 cash drawer setups, 15 scanners; see `tests/sim_*.py`). Not confirmed against the manufacturer's reference: the Epson display commands (`US $` cursor, `ESC = 2` / `ESC = 1` for a display behind the printer). Run Auto-detect & Test on the register and keep what passes there.
- A display plugged into the receipt printer is updated with one small print job each time the screen changes (about every 8 seconds when idle).
- The print queue watch and Printer status were tested against a simulated Windows print queue, not a real one. What a real printer reports depends on its driver: check it with Hardware Setup > Receipt printer > Status on the register.
- The "never freezes" work was tested with simulated slow devices, not on a real Windows register with a shared printer or a Bluetooth device switched off. A call that Windows itself never ends (a hung printer driver) keeps its own device's worker busy until Windows gives up; the register and the other devices keep working, and closing the app does not wait for it.
- A second monitor used as the customer display is opened on the register's own thread (it is a window, not a device), so it is not covered by the background workers; it does not wait on Windows.
- The scanner/typing speed thresholds were tested with simulated keystrokes, not with a real scanner or the live Open Food Facts service: check both on the register, and adjust the `SCAN_*` settings if scans are missed or typing is mistaken for a scan.
- **Clear Report** deletes the sales history but does not change stock, and deleting a product does not change past sales.
- No tax is calculated or stored.
- Transaction IDs are the number of saved transactions plus one, so after **Cancel Last** the next sale reuses the deleted number.
- The window uses Windows full-screen mode (`zoomed`), so the app is meant for Windows.
