"""Expense Tracker: a small offline personal expense tracker for Windows.

Every add, edit and delete is written to a SQLite database straight away
(Documents\\Expense Tracker\\expenses.db), and a dated copy of the database is
kept in the "backups" folder once per day (the last 14 are kept).
"""
from __future__ import annotations

import csv
import ctypes
import datetime as dt
import hashlib
import io
import itertools
import os
import re
import sqlite3
import sys
import tempfile
import traceback
import uuid
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import NamedTuple

from PySide6.QtCore import (QAbstractListModel, QDate, QEvent, QLocale, QLockFile, QModelIndex, QObject, QPointF,
                            QRect, QRectF, QRegularExpression, QSettings, QSize, Qt, QTime, QTimer, Signal)
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPainterPath,
                           QPalette, QPen, QPixmap, QRegularExpressionValidator, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QCalendarWidget, QComboBox,
                               QDateEdit, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListView, QMainWindow, QMessageBox, QPushButton, QScrollArea, QStackedWidget,
                               QStyle, QStyledItemDelegate, QTimeEdit, QToolTip, QVBoxLayout, QWidget)

import app_info

APP_NAME = app_info.APP_NAME
APP_MUTEX = "ExpenseTrackerAppMutex"  # the installer looks for this to see whether the app is running
DB_NAME = "expenses.db"
BACKUP_KEEP = 14
DEFAULT_CATEGORIES = ["Food & Dining", "Bills & Utilities", "University", "Transport", "Shopping", "Health",
                      "Entertainment", "Hostel", "Personal", "Other"]
CUSTOM_ITEM = "+ Custom category…"
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]

# Theme colours (same palette as the old HTML tracker)
BG, CARD, INK, MUTED, BLUE, LINE, GREEN = "#101114", "#1b1c20", "#f0f1f4", "#a0a4ad", "#4778ff", "#303238", "#4bd18b"
FIELD, FIELD_LINE, BTN, BTN_INK, DANGER, DANGER_INK = "#24252a", "#383a42", "#2a2c32", "#e0e3ea", "#3a2427", "#ff8e95"
# Expense history ("bank statement") colours
DAY_BG, ROW_BG, ROW_HOVER, ROW_LINE, SUBTLE = "#131418", "#18191d", "#1f2027", "#23242a", "#8b8f99"

# Category colour and line icon. Anything not listed (custom categories) uses OTHER_STYLE.
CATEGORY_STYLE = {
    "Food & Dining": ("#f5a524", "cup"),
    "Bills & Utilities": ("#3ecfcf", "bolt"),
    "University": ("#8b7bff", "cap"),
    "Transport": ("#4f7cff", "bus"),
    "Shopping": ("#ec6fb0", "bag"),
    "Health": ("#3ecf8e", "heart"),
    "Entertainment": ("#e8c547", "film"),
    "Hostel": ("#6b74e8", "house"),
    "Personal": ("#7f93b5", "user"),
}
OTHER_STYLE = ("#9a9ba3", "tag")


def category_style(category: str) -> tuple[str, str]:
    return CATEGORY_STYLE.get(category, OTHER_STYLE)


# --------------------------------------------------------------------------------------------- helpers
class Expense(NamedTuple):
    id: int
    date: str  # YYYY-MM-DD
    category: str
    note: str
    paisa: int  # amount in paisa (1/100 rupee) so sums are exact
    time: str | None = None  # "HH:MM" (24-hour); None for entries made before times were recorded


def sort_key(e: Expense):
    """Newest day first; within a day, timed entries newest first, then entries without a time."""
    return (e.date, e.time is not None, e.time or "", e.id)


def format_time(hhmm: str | None) -> str:
    if not hhmm:
        return ""
    h, m = (int(x) for x in hhmm.split(":"))
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


_TIME_RE = re.compile(r"(\d{1,2})[:.](\d{2})(?:[:.]\d{2}(?:\.\d+)?)?\s*(?:([AaPp])\.?\s*[Mm]\.?)?")


def parse_time(text) -> str | None:
    """'6:10 PM', '18:10', '18:10:00', '6:10pm' -> '18:10'. Empty or unreadable -> None."""
    m = _TIME_RE.fullmatch(str(text or "").strip())
    if not m:
        return None
    h, mi, ap = int(m[1]), int(m[2]), (m[3] or "").lower()
    if ap:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ap == "p" else 0)
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


WEEKDAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]


def day_label(iso: str, today: dt.date | None = None) -> str:
    """'TODAY', 'YESTERDAY', 'WEDNESDAY, 9 DEC', or 'MONDAY, 29 DEC 2025' for other years."""
    today = today or dt.date.today()
    try:
        d = dt.date.fromisoformat(iso)
    except ValueError:
        return iso
    if d == today:
        return "TODAY"
    if d == today - dt.timedelta(days=1):
        return "YESTERDAY"
    text = f"{WEEKDAYS[d.weekday()]}, {d.day} {MONTHS[d.month - 1][:3].upper()}"
    return text if d.year == today.year else f"{text} {d.year}"


def format_money(paisa: int) -> str:
    rupees, frac = divmod(abs(int(paisa)), 100)
    text = f"{rupees:,}" if frac == 0 else f"{rupees:,}.{frac:02d}"
    return ("-" if paisa < 0 else "") + "Rs. " + text


def plain_amount(paisa: int) -> str:
    rupees, frac = divmod(int(paisa), 100)
    return str(rupees) if frac == 0 else f"{rupees}.{frac:02d}"


_AMOUNT_JUNK = re.compile(r"(?i)pkr|rupees?|rs\.?|₨|\s|,| ")


def parse_amount(text) -> int | None:
    """'Rs. 5,550' -> 555000 paisa. Returns None unless the amount is a positive number."""
    s = _AMOUNT_JUNK.sub("", str(text or "")).strip()
    if not re.fullmatch(r"\d+(?:\.\d*)?|\.\d+", s):
        return None
    try:
        value = (Decimal(s) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None
    return int(value) if value > 0 else None


def display_date(iso: str) -> str:
    try:
        y, m, d = (int(x) for x in iso.split("-"))
        return f"{d:02d} {MONTHS[m - 1][:3]} {y}"
    except (ValueError, IndexError):
        return iso


def month_label(key: str) -> str:
    y, m = key.split("-")
    return f"{MONTHS[int(m) - 1]} {y}"


def month_key(d: dt.date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def previous_month_key(d: dt.date) -> str:
    return month_key(d.replace(day=1) - dt.timedelta(days=1))


_YMD = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_XYZ = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})")
_TEXT_DATE_FORMATS = ["%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %y",
                      "%a %d %b %Y", "%a %b %d %Y"]


def _split_datetime(s) -> tuple[str, str]:
    parts = re.split(r"[ T](?=\d{1,2}:\d{2})", str(s or "").strip(), maxsplit=1)
    return parts[0].strip(), (parts[1].strip() if len(parts) > 1 else "")


def _strip_time(s: str) -> str:
    return _split_datetime(s)[0]


def _iso(y: int, m: int, d: int) -> str | None:
    try:
        return dt.date(y, m, d).isoformat()
    except ValueError:
        return None


def parse_date(text, order: str = "DMY") -> str | None:
    s = _strip_time(text)
    if m := _YMD.fullmatch(s):
        return _iso(int(m[1]), int(m[2]), int(m[3]))
    if m := _XYZ.fullmatch(s):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y += 2000 if y < 100 else 0
        day, mon = (a, b) if order == "DMY" else (b, a)
        return _iso(y, mon, day)
    t = " ".join(re.sub(r"[,.]", " ", s).split())
    for fmt in _TEXT_DATE_FORMATS:
        try:
            return dt.datetime.strptime(t, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def system_day_order() -> str:
    """'DMY' or 'MDY', from the Windows short-date format (used only when a file's dates are ambiguous)."""
    try:
        buf = ctypes.create_unicode_buffer(100)
        if ctypes.windll.kernel32.GetLocaleInfoEx(None, 0x1F, buf, 100):  # LOCALE_SSHORTDATE
            for ch in buf.value:
                if ch in "dD":
                    return "DMY"
                if ch == "M":
                    return "MDY"
    except Exception:
        pass
    return "DMY"


def detect_day_order(values) -> str:
    firsts, seconds = [], []
    for v in values:
        if m := _XYZ.fullmatch(_strip_time(v)):
            firsts.append(int(m[1]))
            seconds.append(int(m[2]))
    if any(a > 12 for a in firsts):
        return "DMY"
    if any(b > 12 for b in seconds):
        return "MDY"
    return system_day_order() if firsts else "DMY"


# --------------------------------------------------------------------------------------------- CSV
_HEADER_KEYS = {
    "date": ("date", "day", "when"),
    "time": ("time", "hour"),
    "amount": ("amount", "price", "cost", "total", "value", "spent", "pkr", "rs", "sum", "expense"),
    "category": ("category", "categ", "type", "group", "tag"),
    "note": ("note", "description", "desc", "memo", "detail", "remark", "comment", "item", "title", "name",
             "narration", "details"),
}


def _map_header(cells: list[str]) -> dict[str, int]:
    norm = [c.strip().lower() for c in cells]
    found: dict[str, int] = {}
    for field, keys in _HEADER_KEYS.items():
        for i, cell in enumerate(norm):
            if i in found.values():
                continue
            if any((cell == k) if len(k) <= 3 else (k in cell) for k in keys):
                found[field] = i
                break
    return found


class CsvResult(NamedTuple):
    records: list[tuple[str, str, str, int, str | None]]  # (date, category, note, paisa, time)
    errors: list[str]


def parse_expense_csv(path, known_categories=DEFAULT_CATEGORIES) -> CsvResult:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    first_line = text.lstrip().split("\n", 1)[0] if text.strip() else ""
    delimiter = max([",", ";", "\t"], key=first_line.count) if first_line else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in r)]
    if not rows:
        return CsvResult([], ["The file is empty."])

    cols = _map_header(rows[0])
    if "date" in cols and "amount" in cols:
        body, first_row_no = rows[1:], 2
    else:  # no header: assume the HTML tracker's order Date, Category, Amount, Note
        cols, body, first_row_no = {"date": 0, "category": 1, "amount": 2, "note": 3}, rows, 1

    def cell(row, field):
        i = cols.get(field)
        return row[i].strip() if i is not None and i < len(row) else ""

    order = detect_day_order(cell(r, "date") for r in body)
    canon = {c.lower(): c for c in known_categories}
    records, errors = [], []
    for n, row in enumerate(body, start=first_row_no):
        date = parse_date(cell(row, "date"), order)
        paisa = parse_amount(cell(row, "amount"))
        if not date:
            errors.append(f"Row {n}: unreadable date “{cell(row, 'date')}”")
            continue
        if not paisa:
            errors.append(f"Row {n}: unreadable amount “{cell(row, 'amount')}”")
            continue
        category = " ".join(cell(row, "category").split()) or "Other"
        category = canon.get(category.lower(), category)
        # Time comes from a Time column, or from the date cell itself ("2026-12-04 18:10"); it is optional.
        time = parse_time(cell(row, "time")) or parse_time(_split_datetime(cell(row, "date"))[1])
        records.append((date, category, " ".join(cell(row, "note").split()), paisa, time))
    return CsvResult(records, errors)


def write_expense_csv(path, expenses: list[Expense]) -> None:
    """Old tracker's columns plus Time; UTF-8 with BOM so Excel shows it correctly."""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
        w.writerow(["Date", "Time", "Category", "Amount (PKR)", "Note"])
        for e in sorted(expenses, key=sort_key):
            w.writerow([e.date, format_time(e.time), e.category, plain_amount(e.paisa), e.note])


# --------------------------------------------------------------------------------------------- storage
def documents_dir() -> Path:
    """The real Documents folder, also when OneDrive or Group Policy has moved it."""
    if sys.platform == "win32":
        try:
            class GUID(ctypes.Structure):
                _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                            ("Data4", ctypes.c_ubyte * 8)]

            u = uuid.UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7")  # FOLDERID_Documents
            guid = GUID(u.fields[0], u.fields[1], u.fields[2])
            for i, b in enumerate(u.bytes[8:]):
                guid.Data4[i] = b
            shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
            shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), ctypes.c_uint32, ctypes.c_void_p,
                                                     ctypes.POINTER(ctypes.c_wchar_p)]
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            out = ctypes.c_wchar_p()
            if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
                path = Path(out.value)
                ole32.CoTaskMemFree(ctypes.cast(out, ctypes.c_void_p))
                return path
        except Exception:
            pass
    return Path.home() / "Documents"


def app_data_dir() -> Path:
    override = os.environ.get("EXPENSE_TRACKER_DATA_DIR")  # used by the automated tests
    return Path(override) if override else documents_dir() / "Expense Tracker"


SCHEMA_VERSION = 2  # 1: first release; 2: added the optional "time" column
CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    date         TEXT    NOT NULL,
    category     TEXT    NOT NULL,
    note         TEXT    NOT NULL DEFAULT '',
    amount_paisa INTEGER NOT NULL CHECK (amount_paisa > 0),
    created_at   TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at   TEXT,
    time         TEXT
);
"""
_FINGERPRINT_SQL = ("SELECT id, date, category, note, amount_paisa, created_at, updated_at "
                    "FROM expenses ORDER BY id")


def _fingerprint(conn: sqlite3.Connection) -> tuple[int, str]:
    """Row count plus a hash of every original column, to prove a migration changed no data."""
    h = hashlib.sha256()
    n = 0
    for row in conn.execute(_FINGERPRINT_SQL):
        h.update(repr(row).encode("utf-8"))
        n += 1
    return n, h.hexdigest()


class MigrationError(RuntimeError):
    pass


class Store:
    """SQLite storage. Every write is committed (and synced to disk) before the call returns."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migration_backup: Path | None = None
        self.conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=10)
        self.conn.execute("PRAGMA journal_mode = DELETE")
        self.conn.execute("PRAGMA synchronous = FULL")
        self._migrate()

    def _columns(self) -> list[str]:
        return [r[1] for r in self.conn.execute("PRAGMA table_info(expenses)")]

    def _migrate(self) -> None:
        exists = self.conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'expenses'").fetchone()
        if not exists:
            self.conn.executescript(CREATE_TABLE)
        elif "time" not in self._columns():
            self._add_time_column()
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(date)")
        self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _add_time_column(self) -> None:
        """Version 1 -> 2. Backs the database up first (and checks the backup), then adds a column.
        Existing rows keep every value; their new time is empty (NULL)."""
        before = _fingerprint(self.conn)
        if before[0] > 0:
            stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
            target = self.path.parent / "backups" / f"expenses-before-time-update-{stamp}.db"
            self._copy_to(target)
            check = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True)
            try:
                ok = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and _fingerprint(check) == before
            finally:
                check.close()
            if not ok:
                raise MigrationError(f"The safety backup {target} did not match the database; nothing was changed.")
            self.migration_backup = target
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute("ALTER TABLE expenses ADD COLUMN time TEXT")
            if _fingerprint(self.conn) != before:
                raise MigrationError("Data check failed during the update; nothing was changed.")
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def _copy_to(self, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        dst = sqlite3.connect(str(tmp))
        try:
            self.conn.backup(dst)
        finally:
            dst.close()
        os.replace(tmp, target)

    def all(self) -> list[Expense]:
        cur = self.conn.execute("SELECT id, date, category, note, amount_paisa, time FROM expenses "
                                "ORDER BY date DESC, (time IS NOT NULL) DESC, time DESC, id DESC")
        return [Expense(*row) for row in cur]

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0]

    def add(self, date: str, category: str, note: str, paisa: int, time: str | None = None) -> int:
        cur = self.conn.execute("INSERT INTO expenses (date, category, note, amount_paisa, time) "
                                "VALUES (?, ?, ?, ?, ?)", (date, category, note, paisa, time))
        return cur.lastrowid

    def update(self, expense_id: int, date: str, category: str, note: str, paisa: int,
               time: str | None = None) -> None:
        self.conn.execute("UPDATE expenses SET date = ?, category = ?, note = ?, amount_paisa = ?, time = ?, "
                          "updated_at = datetime('now', 'localtime') WHERE id = ?",
                          (date, category, note, paisa, time, expense_id))

    def delete(self, expense_id: int) -> None:
        self.conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))

    def plan_import(self, records):
        """Split (date, category, note, paisa, time) records into (new, number_of_duplicates).
        A row is a duplicate when an identical expense is already stored. A row without a time
        matches a stored one with any time. Repeats inside the file are only skipped as often as
        they already exist, so two equal bus fares on one day both count."""
        stored = self.all()
        exact = Counter((e.date, e.category, e.note, e.paisa, e.time) for e in stored)
        loose = Counter((e.date, e.category, e.note, e.paisa) for e in stored)
        new, dups = [], 0
        for rec in records:
            rec = tuple(rec) if len(rec) == 5 else (*rec, None)
            base = rec[:4]
            if rec[4] is not None and exact[rec] > 0:
                exact[rec] -= 1
                loose[base] -= 1
                dups += 1
            elif rec[4] is None and loose[base] > 0:
                loose[base] -= 1
                dups += 1
            else:
                new.append(rec)
        return new, dups

    def add_many(self, records) -> None:
        rows = [tuple(r) if len(r) == 5 else (*r, None) for r in records]
        self.conn.execute("BEGIN")
        try:
            self.conn.executemany("INSERT INTO expenses (date, category, note, amount_paisa, time) "
                                  "VALUES (?, ?, ?, ?, ?)", rows)
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def daily_backup(self, backup_dir: Path, keep: int = BACKUP_KEEP, today: dt.date | None = None):
        """Copy the database to backups/expenses-YYYY-MM-DD.db once per day; keep the newest `keep`."""
        today = today or dt.date.today()
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        target = backup_dir / f"expenses-{today.isoformat()}.db"
        made = None
        if not target.exists() and self.count() > 0:
            self._copy_to(target)
            made = target
        for old in sorted(backup_dir.glob("expenses-????-??-??.db"))[:-keep]:
            old.unlink(missing_ok=True)
        return made

    def close(self) -> None:
        self.conn.close()


# --------------------------------------------------------------------------------------------- theme
def resource_path(*parts) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base.joinpath(*parts)


def make_arrow_images() -> Path:
    """Small chevrons used by the stylesheet (drawn at 4x so they stay sharp on high-DPI screens)."""
    folder = Path(tempfile.gettempdir()) / "ExpenseTrackerUI"
    folder.mkdir(parents=True, exist_ok=True)
    for name, angle, color in [("down", 0, MUTED), ("up", 180, MUTED), ("left", 90, INK), ("right", -90, INK)]:
        px = QPixmap(48, 48)
        px.fill(Qt.transparent)
        p = QPainter(px)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(color), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.translate(24, 24)
        p.rotate(angle)
        path = QPainterPath()
        path.moveTo(-11, -5)
        path.lineTo(0, 6)
        path.lineTo(11, -5)
        p.drawPath(path)
        p.end()
        px.save(str(folder / f"{name}.png"))
    return folder


def stylesheet(img: Path) -> str:
    u = lambda name: '"' + (img / f"{name}.png").as_posix() + '"'
    return f"""
    QWidget {{ font-family: "Segoe UI"; font-size: 14px; color: {INK}; }}
    QMainWindow, QDialog, QMessageBox, QInputDialog {{ background: {BG}; }}
    QLabel {{ background: transparent; }}
    QLabel#h1 {{ font-size: 26px; font-weight: 700; }}
    QLabel#subtitle, QLabel#muted {{ color: {MUTED}; }}
    QLabel#foot {{ color: {MUTED}; font-size: 12px; }}
    QLabel#credit {{ color: #6f737c; font-size: 12px; }}
    QLabel#aboutTitle {{ font-size: 22px; font-weight: 700; }}
    QLabel#aboutAuthor {{ font-size: 15px; font-weight: 600; }}
    QLabel#saved {{ color: {GREEN}; font-size: 12px; }}
    QLabel#error {{ color: #ff8e95; font-size: 12px; }}
    QFrame#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 15px; }}
    QLabel#statLabel {{ color: {MUTED}; font-size: 13px; }}
    QLabel#statValue {{ font-size: 26px; font-weight: 700; }}
    QLabel#statBlue {{ font-size: 26px; font-weight: 700; color: {BLUE}; }}
    QLabel#statGreen {{ font-size: 26px; font-weight: 700; color: {GREEN}; }}
    QLabel#panelTitle {{ font-size: 18px; font-weight: 700; }}
    QLabel#fieldLabel {{ color: #8f97a8; font-size: 13px; font-weight: 600; }}
    QLabel#totalLabel {{ font-size: 14px; font-weight: 700; }}

    QLineEdit, QComboBox, QDateEdit, QTimeEdit {{
        background: {FIELD}; border: 1px solid {FIELD_LINE}; border-radius: 9px;
        padding: 8px 12px; min-height: 22px; selection-background-color: {BLUE}; selection-color: white;
    }}
    QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QTimeEdit:focus, QComboBox:on {{ border-color: {BLUE}; }}
    QLineEdit[error="true"] {{ border-color: #ff6b74; }}
    QComboBox::drop-down, QDateEdit::drop-down {{
        subcontrol-origin: padding; subcontrol-position: center right; border: none; width: 30px;
    }}
    QComboBox::down-arrow, QDateEdit::down-arrow {{ image: url({u("down")}); width: 12px; height: 12px; }}
    QComboBox QAbstractItemView {{
        background: {FIELD}; border: 1px solid {FIELD_LINE}; border-radius: 8px; padding: 4px; outline: 0;
        selection-background-color: {BLUE}; selection-color: white;
    }}
    QComboBox QAbstractItemView::item {{ min-height: 30px; padding: 0 8px; border-radius: 6px; }}
    QComboBox QAbstractItemView::item:hover {{ background: #30333b; }}
    QComboBox QAbstractItemView::item:selected {{ background: {BLUE}; color: white; }}

    QPushButton {{
        background: {BTN}; color: {BTN_INK}; border: none; border-radius: 9px;
        padding: 10px 16px; font-weight: 600; font-size: 14px;
    }}
    QPushButton:hover {{ background: #34373e; }}
    QPushButton:pressed {{ background: #24262b; }}
    QPushButton:focus {{ outline: none; }}
    QPushButton#primary {{ background: {BLUE}; color: white; }}
    QPushButton#primary:hover {{ background: #5b88ff; }}
    QPushButton#primary:pressed {{ background: #3b68e8; }}
    QMessageBox QPushButton, QInputDialog QPushButton {{ min-width: 84px; padding: 8px 14px; }}

    QListView#history {{ background: {ROW_BG}; border: 1px solid {ROW_LINE}; outline: 0; }}

    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle {{ background: #3a3d45; border-radius: 3px; }}
    QScrollBar::handle:vertical {{ min-height: 30px; }}
    QScrollBar::handle:horizontal {{ min-width: 30px; }}
    QScrollBar::handle:hover {{ background: #4a4e58; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

    QCalendarWidget QWidget#qt_calendar_navigationbar {{ background: {CARD}; }}
    QCalendarWidget QToolButton {{
        background: transparent; color: {INK}; font-weight: 600; padding: 4px 8px; border-radius: 6px;
    }}
    QCalendarWidget QToolButton:hover {{ background: {BTN}; }}
    QCalendarWidget QToolButton#qt_calendar_prevmonth {{ qproperty-icon: url({u("left")}); }}
    QCalendarWidget QToolButton#qt_calendar_nextmonth {{ qproperty-icon: url({u("right")}); }}
    QCalendarWidget QToolButton::menu-indicator {{ image: none; }}
    QCalendarWidget QSpinBox {{ background: {FIELD}; border: 1px solid {FIELD_LINE}; border-radius: 6px; padding: 2px 6px; }}
    QCalendarWidget QAbstractItemView {{
        background: {CARD}; color: {INK}; selection-background-color: {BLUE}; selection-color: white; outline: 0;
    }}
    QCalendarWidget QAbstractItemView:disabled {{ color: #555862; }}
    QMenu {{ background: {FIELD}; border: 1px solid {FIELD_LINE}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {BLUE}; color: white; }}
    QToolTip {{ background: {CARD}; color: {INK}; border: 1px solid {FIELD_LINE}; padding: 5px; }}
    """


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    for role, color in [(QPalette.Window, BG), (QPalette.WindowText, INK), (QPalette.Base, FIELD),
                        (QPalette.AlternateBase, CARD), (QPalette.Text, INK), (QPalette.Button, BTN),
                        (QPalette.ButtonText, BTN_INK), (QPalette.Highlight, BLUE),
                        (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, CARD),
                        (QPalette.ToolTipText, INK), (QPalette.PlaceholderText, "#7d818b"),
                        (QPalette.Link, BLUE), (QPalette.BrightText, "#ffffff")]:
        pal.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#5c6069"))
    app.setPalette(pal)
    font = QFont("Segoe UI", 10)
    font.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(font)
    app.setStyleSheet(stylesheet(make_arrow_images()))


def set_dark_title_bar(widget: QWidget) -> None:
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on))  # DWMWA_USE_IMMERSIVE_DARK_MODE
        caption = ctypes.c_uint(0x00141110)  # COLORREF of #101114
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))  # DWMWA_CAPTION_COLOR
    except Exception:
        pass


class DarkTitleBars(QObject):
    """Gives every normal window and dialog (message boxes too) a dark Windows 11 title bar."""

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow()
                and obj.windowType() in (Qt.Window, Qt.Dialog) and not obj.property("_darkTitle")):
            obj.setProperty("_darkTitle", True)
            set_dark_title_bar(obj)
        return False


# --------------------------------------------------------------------------------------------- widgets
def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame(objectName="card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(0)
    return frame, layout


def make_combo() -> QComboBox:
    combo = QComboBox()
    combo.setItemDelegate(QStyledItemDelegate(combo))  # lets the stylesheet size the popup rows
    combo.setMaxVisibleItems(14)
    return combo


# --------------------------------------------------------------------------------------------- line icons
def _icon_path(name: str) -> QPainterPath:
    """Line icons on a 24x24 grid (stroked, never filled)."""
    p = QPainterPath()

    def poly(*pts, close=False):
        p.moveTo(*pts[0])
        for pt in pts[1:]:
            p.lineTo(*pt)
        if close:
            p.closeSubpath()

    if name == "cup":
        p.moveTo(5, 8); p.lineTo(16, 8); p.lineTo(16, 13); p.cubicTo(16, 16.3, 13.8, 18.5, 11, 18.5)
        p.lineTo(10, 18.5); p.cubicTo(7.2, 18.5, 5, 16.3, 5, 13); p.closeSubpath()
        p.moveTo(16, 9.5); p.cubicTo(20.5, 9.5, 20.5, 15, 16, 15)
        for x in (8, 11, 14):
            poly((x, 2.5), (x, 4.5))
        poly((4.5, 21.5), (16.5, 21.5))
    elif name == "bolt":
        poly((13, 2), (4, 14), (11, 14), (10, 22), (20, 10), (13, 10), close=True)
    elif name == "cap":
        poly((2, 9.5), (12, 4.5), (22, 9.5), (12, 14.5), close=True)
        p.moveTo(6, 11.5); p.lineTo(6, 16); p.cubicTo(6, 17.8, 9, 19.5, 12, 19.5)
        p.cubicTo(15, 19.5, 18, 17.8, 18, 16); p.lineTo(18, 11.5)
        poly((22, 9.5), (22, 15))
    elif name == "bus":
        p.addRoundedRect(QRectF(5, 3, 14, 16), 3, 3)
        poly((5, 11), (19, 11))
        poly((9, 6.5), (15, 6.5))
        poly((7.5, 19), (7.5, 21.5))
        poly((16.5, 19), (16.5, 21.5))
        poly((8.5, 15), (8.6, 15))
        poly((15.4, 15), (15.5, 15))
    elif name == "bag":
        poly((5.5, 8), (18.5, 8), (19.5, 21), (4.5, 21), close=True)
        p.moveTo(9, 11); p.lineTo(9, 6.5); p.cubicTo(9, 3, 15, 3, 15, 6.5); p.lineTo(15, 11)
    elif name == "heart":
        p.moveTo(12, 20.5); p.cubicTo(6, 16.5, 2.5, 13, 2.8, 8.8); p.cubicTo(3.1, 5, 8.5, 3, 12, 7.2)
        p.cubicTo(15.5, 3, 20.9, 5, 21.2, 8.8); p.cubicTo(21.5, 13, 18, 16.5, 12, 20.5); p.closeSubpath()
    elif name == "film":
        p.addRoundedRect(QRectF(3, 4, 18, 16), 2.5, 2.5)
        poly((7.5, 4), (7.5, 20))
        poly((16.5, 4), (16.5, 20))
        poly((3, 12), (21, 12))
        for y in (8, 16):
            poly((3, y), (7.5, y))
            poly((16.5, y), (21, y))
    elif name == "house":
        poly((3, 11), (12, 3.5), (21, 11))
        poly((5.5, 9.5), (5.5, 20.5), (18.5, 20.5), (18.5, 9.5))
        poly((10, 20.5), (10, 14.5), (14, 14.5), (14, 20.5))
    elif name == "user":
        p.addEllipse(QPointF(12, 8), 4, 4)
        p.moveTo(4.5, 21); p.cubicTo(4.5, 16.5, 8, 14.5, 12, 14.5); p.cubicTo(16, 14.5, 19.5, 16.5, 19.5, 21)
    elif name == "pencil":
        poly((16, 4), (20, 8), (8.5, 19.5), (3.5, 20.5), (4.5, 15.5), close=True)
        poly((13.5, 6.5), (17.5, 10.5))
    elif name == "trash":
        poly((3.5, 6.5), (20.5, 6.5))
        poly((9, 6.5), (9, 3.5), (15, 3.5), (15, 6.5))
        poly((5.5, 6.5), (6.5, 20.5), (17.5, 20.5), (18.5, 6.5))
        poly((10, 10.5), (10, 16.5))
        poly((14, 10.5), (14, 16.5))
    else:  # tag
        poly((3, 3), (11.5, 3), (21, 12.5), (12.5, 21), (3, 11.5), close=True)
        p.addEllipse(QPointF(7.8, 7.8), 1.4, 1.4)
    return p


_ICON_CACHE: dict[tuple, QPixmap] = {}


def line_icon(name: str, color: str, size: int, dpr: float) -> QPixmap:
    """A crisp line icon, rendered once per name/colour/size/screen scale and then reused."""
    key = (name, color, size, round(dpr, 2))
    pm = _ICON_CACHE.get(key)
    if pm is None:
        px = max(1, round(size * dpr))
        pm = QPixmap(px, px)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(px / 24, px / 24)
        p.setPen(QPen(QColor(color), 1.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(_icon_path(name))
        p.end()
        pm.setDevicePixelRatio(dpr)
        _ICON_CACHE[key] = pm
    return pm


# --------------------------------------------------------------------------------------------- history list
class DayItem(NamedTuple):
    date: str
    label: str
    count: int
    total: int


class HistoryModel(QAbstractListModel):
    """A flat list of day headers and expense rows (only visible rows are ever painted, so it stays
    fast with thousands of entries)."""

    def __init__(self):
        super().__init__()
        self.items: list[DayItem | Expense] = []

    def set_expenses(self, expenses, today: dt.date | None = None) -> None:
        today = today or dt.date.today()
        items: list[DayItem | Expense] = []
        for date, group in itertools.groupby(sorted(expenses, key=sort_key, reverse=True), key=lambda e: e.date):
            rows = list(group)
            items.append(DayItem(date, day_label(date, today), len(rows), sum(e.paisa for e in rows)))
            items.extend(rows)
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def expense_rows(self) -> list[Expense]:
        return [it for it in self.items if isinstance(it, Expense)]

    def row_of(self, expense_id: int) -> int:
        return next((i for i, it in enumerate(self.items) if isinstance(it, Expense) and it.id == expense_id), -1)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def flags(self, index):
        if index.isValid() and isinstance(self.items[index.row()], Expense):
            return Qt.ItemIsEnabled | Qt.ItemIsSelectable
        return Qt.NoItemFlags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        it = self.items[index.row()]
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            if isinstance(it, DayItem):
                return f"{it.label}, {day_total_text(it)}"
            return f"{it.note or it.category}, {it.category} {format_time(it.time)}, {format_money(it.paisa)}"
        if role == Qt.UserRole and isinstance(it, Expense):
            return it.id
        return None


def day_total_text(day: DayItem) -> str:
    total = format_money(day.total).upper()
    return total if day.count == 1 else f"{day.count} EXPENSES · {total}"


def _font(px: int, weight=QFont.Normal, spacing: float = 0.0) -> QFont:
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


class HistoryDelegate(QStyledItemDelegate):
    """Paints day headers and expense rows, bank-statement style."""
    DAY_H, ROW_H, PAD, ICON, BTN = 34, 64, 16, 40, 30

    def __init__(self, view: "HistoryList"):
        super().__init__(view)
        self.view = view
        self.f_day = _font(11, QFont.DemiBold, 0.7)
        self.f_title = _font(15, QFont.DemiBold)
        self.f_sub = _font(13)
        self.f_amount = _font(15, QFont.Bold)
        self.fm_amount = QFontMetrics(self.f_amount)

    def sizeHint(self, option, index):
        it = index.model().items[index.row()]
        return QSize(option.rect.width(), self.DAY_H if isinstance(it, DayItem) else self.ROW_H)

    def layout(self, rect: QRect, e: Expense) -> dict[str, QRect]:
        """Where everything in an expense row goes (shared by painting and mouse hit-testing)."""
        amount_w = self.fm_amount.horizontalAdvance(format_money(e.paisa)) + 2
        cy = rect.center().y()
        amount = QRect(rect.right() - self.PAD - amount_w, rect.top(), amount_w, rect.height())
        delete = QRect(amount.left() - 14 - self.BTN, cy - self.BTN // 2, self.BTN, self.BTN)
        edit = QRect(delete.left() - 6 - self.BTN, delete.top(), self.BTN, self.BTN)
        icon = QRect(rect.left() + self.PAD, cy - self.ICON // 2, self.ICON, self.ICON)
        return {"amount": amount, "edit": edit, "delete": delete, "icon": icon}

    def paint(self, p: QPainter, option, index):
        items = index.model().items
        row = index.row()
        it = items[row]
        rect = option.rect
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if isinstance(it, DayItem):
            self._paint_day(p, rect, it, row)
        else:
            next_is_row = row + 1 < len(items) and isinstance(items[row + 1], Expense)
            self._paint_row(p, option, it, row, next_is_row)
        p.restore()

    def _paint_day(self, p: QPainter, rect: QRect, day: DayItem, row: int):
        p.fillRect(rect, QColor(DAY_BG))
        if row > 0:
            p.fillRect(QRect(rect.left(), rect.top(), rect.width(), 1), QColor(ROW_LINE))
        p.fillRect(QRect(rect.left(), rect.bottom(), rect.width(), 1), QColor(ROW_LINE))
        p.setFont(self.f_day)
        p.setPen(QColor(SUBTLE))
        inner = rect.adjusted(self.PAD, 0, -self.PAD, 0)
        right = day_total_text(day)
        p.drawText(inner, Qt.AlignRight | Qt.AlignVCenter, right)
        right_w = p.fontMetrics().horizontalAdvance(right) + 16
        p.drawText(inner.adjusted(0, 0, -right_w, 0), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(day.label, Qt.ElideRight, max(10, inner.width() - right_w)))

    def _paint_row(self, p: QPainter, option, e: Expense, row: int, next_is_row: bool):
        rect = option.rect
        hovered = self.view.hover_row == row
        selected = bool(option.state & QStyle.State_Selected)
        p.fillRect(rect, QColor(ROW_HOVER if (hovered or selected) else ROW_BG))
        if selected:
            p.fillRect(QRect(rect.left(), rect.top(), 3, rect.height()), QColor(BLUE))
        g = self.layout(rect, e)
        dpr = self.view.devicePixelRatioF()

        color, icon_name = category_style(e.category)
        tint = QColor(color)
        tint.setAlphaF(0.15)
        p.setPen(Qt.NoPen)
        p.setBrush(tint)
        p.drawRoundedRect(QRectF(g["icon"]), 12, 12)
        ic = g["icon"]
        p.drawPixmap(ic.left() + 9, ic.top() + 9, line_icon(icon_name, color, 22, dpr))

        p.setFont(self.f_amount)
        p.setPen(QColor(INK))
        p.drawText(g["amount"], Qt.AlignRight | Qt.AlignVCenter, format_money(e.paisa))

        text_left = ic.right() + 15
        text_right = (g["edit"].left() - 12) if hovered else (g["amount"].left() - 16)
        text_w = max(20, text_right - text_left)
        cy = rect.center().y()
        p.setFont(self.f_title)
        p.setPen(QColor(INK))
        title = p.fontMetrics().elidedText(e.note or e.category, Qt.ElideRight, text_w)
        p.drawText(QRect(text_left, cy - 21, text_w, 22), Qt.AlignLeft | Qt.AlignVCenter, title)
        p.setFont(self.f_sub)
        p.setPen(QColor(SUBTLE))
        sub = e.category + (f" · {format_time(e.time)}" if e.time else "")
        p.drawText(QRect(text_left, cy + 1, text_w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(sub, Qt.ElideRight, text_w))

        if hovered:
            part = self.view.hover_part
            for name, icon, fg, bg, bg_hover in [("edit", "pencil", MUTED, "#272930", "#33363e"),
                                                 ("delete", "trash", DANGER_INK, "#2f2226", "#45272d")]:
                r = g[name]
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(bg_hover if part == name else bg))
                p.drawRoundedRect(QRectF(r), 8, 8)
                p.drawPixmap(r.left() + 7, r.top() + 7, line_icon(icon, fg, 16, dpr))

        if next_is_row:
            p.fillRect(QRect(text_left, rect.bottom(), rect.right() - text_left + 1, 1), QColor(ROW_LINE))


class HistoryList(QListView):
    """The expense history list: hover shows Edit/Delete buttons, double-click or Enter edits,
    Delete key deletes. Day headers are skipped by the keyboard."""
    editRequested = Signal(int)
    deleteRequested = Signal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName("history")
        self.hover_row, self.hover_part = -1, None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLayoutMode(QListView.Batched)  # lays out big lists in chunks, keeps the window responsive
        self.setBatchSize(300)
        self.setUniformItemSizes(False)
        self.verticalScrollBar().valueChanged.connect(lambda _: self._refresh_hover())

    def model(self) -> HistoryModel:
        return super().model()

    def delegate(self) -> HistoryDelegate:
        return self.itemDelegate()

    def hit(self, pos) -> tuple[int, str | None]:
        """(row, part) under a viewport position; part is 'edit', 'delete', 'row' or None."""
        index = self.indexAt(pos)
        if not index.isValid():
            return -1, None
        it = self.model().items[index.row()]
        if not isinstance(it, Expense):
            return -1, None
        g = self.delegate().layout(self.visualRect(index), it)
        for part in ("edit", "delete"):
            if g[part].contains(pos):
                return index.row(), part
        return index.row(), "row"

    def _set_hover(self, row: int, part: str | None):
        if (row, part) != (self.hover_row, self.hover_part):
            self.hover_row, self.hover_part = row, part
            self.viewport().setCursor(Qt.PointingHandCursor if part in ("edit", "delete") else Qt.ArrowCursor)
            self.viewport().update()

    def _refresh_hover(self):
        pos = self.viewport().mapFromGlobal(QCursor.pos())
        if self.viewport().rect().contains(pos) and self.viewport().underMouse():
            self._set_hover(*self.hit(pos))
        else:
            self._set_hover(-1, None)

    def reset_hover(self):
        self.hover_row, self.hover_part = -1, None

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._set_hover(*self.hit(event.position().toPoint()))

    def leaveEvent(self, event):
        self._set_hover(-1, None)
        super().leaveEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Leave:
            self._set_hover(-1, None)
        elif event.type() == QEvent.ToolTip:
            row, part = self.hit(event.pos())
            if part in ("edit", "delete"):
                QToolTip.showText(event.globalPos(), "Edit" if part == "edit" else "Delete", self.viewport())
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def _expense_at(self, row: int) -> Expense | None:
        items = self.model().items
        return items[row] if 0 <= row < len(items) and isinstance(items[row], Expense) else None

    def mousePressEvent(self, event):
        row, part = self.hit(event.position().toPoint())
        if part in ("edit", "delete") and event.button() == Qt.LeftButton:
            event.accept()  # the buttons act on release; don't start a selection drag
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        row, part = self.hit(event.position().toPoint())
        if part in ("edit", "delete") and event.button() == Qt.LeftButton:
            e = self._expense_at(row)
            if e is not None:
                self.setCurrentIndex(self.model().index(row))
                signal = self.editRequested if part == "edit" else self.deleteRequested
                QTimer.singleShot(0, lambda: signal.emit(e.id))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        row, part = self.hit(event.position().toPoint())
        if part == "row":
            e = self._expense_at(row)
            if e is not None:
                self.editRequested.emit(e.id)
                return
        if part in ("edit", "delete"):
            return
        super().mouseDoubleClickEvent(event)

    def _step(self, start: int, direction: int) -> int:
        items, row = self.model().items, start + direction
        while 0 <= row < len(items):
            if isinstance(items[row], Expense):
                return row
            row += direction
        return -1

    def keyPressEvent(self, event):
        current = self._expense_at(self.currentIndex().row()) if self.currentIndex().isValid() else None
        key = event.key()
        if current is not None and key == Qt.Key_Delete:
            self.deleteRequested.emit(current.id)
            return
        if current is not None and key in (Qt.Key_Return, Qt.Key_Enter):
            self.editRequested.emit(current.id)
            return
        if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            n = len(self.model().items)
            start = self.currentIndex().row() if self.currentIndex().isValid() else -1
            if key == Qt.Key_Home:
                target = self._step(-1, 1)
            elif key == Qt.Key_End:
                target = self._step(n, -1)
            elif key == Qt.Key_Down:
                target = self._step(start, 1)
            else:
                target = self._step(start if start >= 0 else n, -1)
            if target >= 0:
                index = self.model().index(target)
                self.setCurrentIndex(index)
                self.scrollTo(index)
            return
        super().keyPressEvent(event)


class BreakdownBars(QWidget):
    ROW = 46

    def __init__(self):
        super().__init__()
        self.items: list[tuple[str, int]] = []
        self.total = 0
        self.set_data([])

    def set_data(self, items) -> None:
        self.items = list(items)
        self.total = sum(v for _, v in self.items)
        self.setFixedHeight(max(1, len(self.items)) * self.ROW)
        self.update()

    def sizeHint(self):
        return QSize(280, self.height())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        width = self.width()
        f = QFont("Segoe UI")
        f.setPixelSize(13)
        if not self.items:
            p.setFont(f)
            p.setPen(QColor(MUTED))
            p.drawText(self.rect(), Qt.AlignCenter, "No expenses in this month yet.")
            return
        biggest = max(v for _, v in self.items)
        bold = QFont(f)
        bold.setWeight(QFont.DemiBold)
        for i, (category, value) in enumerate(self.items):
            y = i * self.ROW + 2
            pct = round(value * 100 / self.total) if self.total else 0
            right = f"{format_money(value)}  ·  {pct}%"
            p.setFont(bold)
            right_w = p.fontMetrics().horizontalAdvance(right) + 4
            p.setPen(QColor(INK))
            p.drawText(QRect(width - right_w, y, right_w, 20), Qt.AlignRight | Qt.AlignVCenter, right)
            p.setFont(f)
            p.setPen(QColor("#d4d7de"))
            name = p.fontMetrics().elidedText(category, Qt.ElideRight, max(20, width - right_w - 10))
            p.drawText(QRect(0, y, width - right_w - 8, 20), Qt.AlignLeft | Qt.AlignVCenter, name)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(FIELD))
            p.drawRoundedRect(QRectF(0, y + 25, width, 8), 4, 4)
            p.setBrush(QColor(BLUE))
            p.drawRoundedRect(QRectF(0, y + 25, max(8.0, width * value / biggest), 8), 4, 4)


# --------------------------------------------------------------------------------------------- about
class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(36, 28, 36, 24)
        lay.setSpacing(0)

        icon = QLabel()
        icon_file = resource_path("assets", "icon.png")
        if icon_file.exists():
            dpr = self.devicePixelRatioF()
            px = QPixmap(str(icon_file)).scaled(round(72 * dpr), round(72 * dpr), Qt.KeepAspectRatio,
                                                Qt.SmoothTransformation)
            px.setDevicePixelRatio(dpr)
            icon.setPixmap(px)
        icon.setAlignment(Qt.AlignCenter)
        lay.addWidget(icon)
        lay.addSpacing(12)

        def add(text, name="", gap=0, rich=False):
            label = QLabel(text, objectName=name)
            label.setAlignment(Qt.AlignCenter)
            if rich:
                label.setTextFormat(Qt.RichText)
                label.setOpenExternalLinks(True)
                label.setTextInteractionFlags(Qt.TextBrowserInteraction)
            lay.addSpacing(gap)
            lay.addWidget(label)
            return label

        add(APP_NAME, "aboutTitle")
        self.version_label = add(f"Version {app_info.VERSION}", "muted", 2)
        add(f"Made by {app_info.AUTHOR}", "aboutAuthor", 14)
        add(app_info.DESCRIPTION, "muted", 4)
        url = app_info.GITHUB_URL
        add(f'<a href="{url}" style="color:{BLUE}; text-decoration:none;">{url.removeprefix("https://")}</a>',
            gap=14, rich=True)
        add(app_info.COPYRIGHT, "foot", 14)

        ok = QPushButton("Close", objectName="primary")
        ok.setCursor(Qt.PointingHandCursor)
        ok.clicked.connect(self.accept)
        ok.setDefault(True)
        lay.addSpacing(20)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(ok)
        row.addStretch(1)
        lay.addLayout(row)
        self.setMinimumWidth(380)


# --------------------------------------------------------------------------------------------- main window
class MainWindow(QMainWindow):
    def __init__(self, store: Store, data_dir: Path, settings: QSettings):
        super().__init__()
        self.store, self.data_dir, self.settings = store, Path(data_dir), settings
        self.expenses: list[Expense] = []
        self.editing_id: int | None = None
        self.extra_categories: list[str] = []
        self._last_category_index = 0
        self._edit_without_time = False
        self._time_follows_clock = True
        self._today = dt.date.today()
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(960, 640)
        self._build_ui()
        self._restore_geometry()
        self.reload()
        self.clock = QTimer(self)
        self.clock.setInterval(5000)
        self.clock.timeout.connect(self._tick)
        self.clock.start()
        self.backup_timer = QTimer(self)
        self.backup_timer.setInterval(30 * 60 * 1000)  # picks up a new day if the app stays open overnight
        self.backup_timer.timeout.connect(self.run_backup)
        self.backup_timer.start()

    # ------------------------------------------------------------------ layout
    def _build_ui(self):
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(26, 20, 26, 10)
        outer.setSpacing(16)

        # Header
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(QLabel(APP_NAME, objectName="h1"))
        titles.addWidget(QLabel("Simple, offline personal expense manager · everything is saved automatically",
                                objectName="subtitle"))
        head.addLayout(titles)
        head.addStretch(1)
        self.open_folder_btn = QPushButton("Open data folder")
        self.import_btn = QPushButton("Import CSV")
        self.export_btn = QPushButton("Export CSV for Excel")
        self.about_btn = QPushButton("ⓘ  About")
        self.about_btn.setToolTip(f"About {APP_NAME}")
        for btn, slot in [(self.open_folder_btn, self.open_data_folder), (self.import_btn, self.import_csv),
                          (self.export_btn, self.export_csv), (self.about_btn, self.show_about)]:
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(slot)
            head.addWidget(btn)
        outer.addLayout(head)

        # Summary cards
        stats = QHBoxLayout()
        stats.setSpacing(14)
        self.all_total = self._stat(stats, "All-time expenses", "statValue")
        self.month_total = self._stat(stats, "This month", "statBlue")
        self.count_total = self._stat(stats, "Entries", "statGreen")
        outer.addLayout(stats)

        main = QHBoxLayout()
        main.setSpacing(16)
        left = QWidget()
        left_col = QVBoxLayout(left)
        left_col.setContentsMargins(0, 0, 4, 0)
        left_col.setSpacing(16)
        left_col.addWidget(self._build_form())
        left_col.addWidget(self._build_breakdown())
        left_col.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(left)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(364)
        main.addWidget(scroll)
        main.addWidget(self._build_history(), 1)
        body = QVBoxLayout()
        body.setSpacing(8)
        body.addLayout(main, 1)
        credit = QLabel(f"Made by {app_info.AUTHOR}", objectName="credit")
        credit.setAlignment(Qt.AlignCenter)
        body.addWidget(credit)
        outer.addLayout(body, 1)
        self.setCentralWidget(root)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=lambda: (self.search.setFocus(), self.search.selectAll()))
        QShortcut(QKeySequence("Ctrl+N"), self, activated=self.amount.setFocus)

    def _stat(self, row: QHBoxLayout, label: str, value_style: str) -> QLabel:
        frame, lay = card()
        lay.addWidget(QLabel(label, objectName="statLabel"))
        lay.addSpacing(4)
        value = QLabel("0", objectName=value_style)
        value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(value)
        row.addWidget(frame, 1)
        return value

    def _build_form(self) -> QFrame:
        frame, lay = card()
        self.form_title = QLabel("Add expense", objectName="panelTitle")
        lay.addWidget(self.form_title)
        lay.addSpacing(4)

        def field(text, widget):
            lay.addSpacing(12)
            lay.addWidget(QLabel(text, objectName="fieldLabel"))
            lay.addSpacing(6)
            lay.addWidget(widget)

        self.amount = QLineEdit(placeholderText="e.g. 500")
        self.amount.setValidator(QRegularExpressionValidator(QRegularExpression(r"^[0-9,]{0,15}(\.[0-9]{0,2})?$")))
        self.amount.textChanged.connect(lambda: self._show_error(""))
        field("Amount (PKR)", self.amount)

        self.category = make_combo()
        self.category.activated.connect(self._category_activated)
        field("Category", self.category)

        self.date = QDateEdit(calendarPopup=True)
        self.date.setDisplayFormat("ddd, d MMM yyyy")
        self.date.setDate(QDate.currentDate())
        cal = self.date.calendarWidget()
        cal.setGridVisible(False)
        cal.setFirstDayOfWeek(Qt.Monday)
        cal.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        cal.setMinimumSize(300, 240)

        self.time = QTimeEdit()
        self.time.setDisplayFormat("h:mm AP")
        self.time.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.time.setToolTip("Click the hour or minutes and type, or use the ↑ ↓ keys")
        self.time.setMinimumWidth(104)
        self.time.timeChanged.connect(self._time_edited)
        self._set_time(QTime.currentTime())

        pair = QHBoxLayout()
        pair.setSpacing(8)
        for text, widget, stretch in [("Date", self.date, 3), ("Time", self.time, 2)]:
            col = QVBoxLayout()
            col.setSpacing(6)
            col.addWidget(QLabel(text, objectName="fieldLabel"))
            col.addWidget(widget)
            pair.addLayout(col, stretch)
        lay.addSpacing(12)
        lay.addLayout(pair)

        self.note = QLineEdit(placeholderText="e.g. Dinner, bus fare", maxLength=120)
        field("Note (optional)", self.note)

        self.error_label = QLabel(objectName="error")
        self.error_label.hide()
        lay.addSpacing(8)
        lay.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.save_btn = QPushButton("+ Add expense", objectName="primary")
        self.cancel_btn = QPushButton("Cancel")
        for b in (self.save_btn, self.cancel_btn):
            b.setCursor(Qt.PointingHandCursor)
            buttons.addWidget(b, 1)
        self.cancel_btn.hide()
        self.save_btn.clicked.connect(self.submit)
        self.cancel_btn.clicked.connect(self.reset_form)
        lay.addSpacing(10)
        lay.addLayout(buttons)

        self.saved_label = QLabel("", objectName="saved")
        lay.addSpacing(10)
        lay.addWidget(self.saved_label)
        hint = QLabel("Saved automatically to Documents\\Expense Tracker", objectName="foot")
        hint.setToolTip(str(self.data_dir))
        hint.setWordWrap(True)
        lay.addWidget(hint)

        for w, name in [(self.amount, "Amount"), (self.category, "Category"), (self.date, "Date"),
                        (self.time, "Time"), (self.note, "Note")]:
            w.setAccessibleName(name)
        # Enter submits from any field, Esc cancels editing.
        self._form_fields = [self.amount, self.category, self.date, self.time, self.note,
                             self.date.findChild(QLineEdit), self.time.findChild(QLineEdit)]
        for w in self._form_fields:
            w.installEventFilter(self)
        return frame

    def _build_breakdown(self) -> QFrame:
        frame, lay = card()
        top = QHBoxLayout()
        top.addWidget(QLabel("Monthly breakdown", objectName="panelTitle"))
        lay.addLayout(top)
        lay.addSpacing(12)
        self.breakdown_month = make_combo()
        self.breakdown_month.currentIndexChanged.connect(self.refresh_breakdown)
        lay.addWidget(self.breakdown_month)
        lay.addSpacing(10)
        self.breakdown_total = QLabel("", objectName="muted")
        lay.addWidget(self.breakdown_total)
        lay.addSpacing(12)
        self.breakdown = BreakdownBars()
        lay.addWidget(self.breakdown)
        return frame

    def _build_history(self) -> QFrame:
        frame, lay = card()
        lay.addWidget(QLabel("Expense history", objectName="panelTitle"))
        lay.addSpacing(14)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = QLineEdit(placeholderText="Search notes or category")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filters)
        self.month_filter = make_combo()
        self.month_filter.setMinimumWidth(160)
        self.month_filter.currentIndexChanged.connect(self.apply_filters)
        self.category_filter = make_combo()
        self.category_filter.setMinimumWidth(170)
        self.category_filter.currentIndexChanged.connect(self.apply_filters)
        tools.addWidget(self.search, 1)
        tools.addWidget(self.month_filter)
        tools.addWidget(self.category_filter)
        lay.addLayout(tools)
        lay.addSpacing(12)

        self.history_model = HistoryModel()
        self.history = HistoryList()
        self.history.setModel(self.history_model)
        self.history.setItemDelegate(HistoryDelegate(self.history))
        self.history.editRequested.connect(self.start_edit)
        self.history.deleteRequested.connect(self.confirm_delete)

        self.empty_label = QLabel("No expenses added yet.", objectName="muted")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.table_stack = QStackedWidget()
        self.table_stack.addWidget(self.history)
        self.table_stack.addWidget(self.empty_label)
        lay.addWidget(self.table_stack, 1)

        foot = QHBoxLayout()
        self.count_label = QLabel("", objectName="muted")
        self.filter_total = QLabel("", objectName="totalLabel")
        foot.addWidget(self.count_label)
        foot.addStretch(1)
        foot.addWidget(self.filter_total)
        lay.addSpacing(10)
        lay.addLayout(foot)
        return frame

    # ------------------------------------------------------------------ data → screen
    def reload(self):
        """Re-read everything from the database so the screen always shows what is on disk."""
        self.expenses = self.store.all()
        today = dt.date.today()
        this_month = month_key(today)
        self.all_total.setText(format_money(sum(e.paisa for e in self.expenses)))
        self.month_total.setText(format_money(sum(e.paisa for e in self.expenses if e.date.startswith(this_month))))
        self.count_total.setText(f"{len(self.expenses):,}")
        self._refresh_category_choices()

        months = sorted({e.date[:7] for e in self.expenses}, reverse=True)
        self._fill_combo(self.month_filter, [("All dates", ""), ("This month", "this"), ("Last month", "last")]
                         + [(month_label(m), m) for m in months])
        cats = sorted({e.category for e in self.expenses}, key=str.lower)
        self._fill_combo(self.category_filter, [("All categories", "")] + [(c, c) for c in cats])
        bmonths = sorted(set(months) | {this_month}, reverse=True)
        self._fill_combo(self.breakdown_month, [(month_label(m), m) for m in bmonths], default=this_month)
        self.apply_filters()
        self.refresh_breakdown()
        if self.editing_id is not None and not any(e.id == self.editing_id for e in self.expenses):
            self.reset_form()

    @staticmethod
    def _fill_combo(combo: QComboBox, items, default=None):
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for text, value in items:
            combo.addItem(text, value)
        idx = combo.findData(current) if current is not None else -1
        if idx < 0 and default is not None:
            idx = combo.findData(default)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)

    def _refresh_category_choices(self, select: str | None = None):
        current = select or self.category.currentText()
        used = {e.category for e in self.expenses}
        names = list(DEFAULT_CATEGORIES)
        for c in sorted(used | set(self.extra_categories), key=str.lower):
            if c and c not in names:
                names.append(c)
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItems(names)
        self.category.addItem(CUSTOM_ITEM)
        idx = self.category.findText(current) if current and current != CUSTOM_ITEM else -1
        self.category.setCurrentIndex(max(0, idx))
        self.category.blockSignals(False)
        self._last_category_index = self.category.currentIndex()

    def filtered(self) -> list[Expense]:
        q = self.search.text().strip().lower()
        month = self.month_filter.currentData() or ""
        today = dt.date.today()
        if month == "this":
            month = month_key(today)
        elif month == "last":
            month = previous_month_key(today)
        cat = self.category_filter.currentData() or ""
        return [e for e in self.expenses
                if (not q or q in f"{e.category} {e.note}".lower())
                and (not month or e.date.startswith(month))
                and (not cat or e.category == cat)]

    def apply_filters(self):
        rows = self.filtered()
        self.history.reset_hover()
        self.history_model.set_expenses(rows)
        if not self.expenses:
            self.empty_label.setText("No expenses added yet.\nAdd one on the left, or import your old CSV.")
        else:
            self.empty_label.setText("No expenses match your filters.")
        self.table_stack.setCurrentIndex(0 if rows else 1)
        self.count_label.setText(f"{len(rows):,} {'entry' if len(rows) == 1 else 'entries'}")
        self.filter_total.setText(f"Total: {format_money(sum(e.paisa for e in rows))}")

    def refresh_breakdown(self):
        key = self.breakdown_month.currentData() or month_key(dt.date.today())
        totals = Counter()
        for e in self.expenses:
            if e.date.startswith(key):
                totals[e.category] += e.paisa
        items = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0].lower()))
        self.breakdown.set_data(items)
        total = sum(totals.values())
        self.breakdown_total.setText(f"{format_money(total)} spent in {month_label(key)}" if total else "")
        self.breakdown_total.setVisible(bool(total))

    # ------------------------------------------------------------------ form
    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and obj in getattr(self, "_form_fields", ()):
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.submit()
                return True
            if event.key() == Qt.Key_Escape and self.editing_id is not None:
                self.reset_form()
                return True
        return super().eventFilter(obj, event)

    def _category_activated(self, index: int):
        if self.category.itemText(index) == CUSTOM_ITEM:
            QTimer.singleShot(0, self._ask_custom_category)
        else:
            self._last_category_index = index

    def _ask_custom_category(self):
        name, ok = QInputDialog.getText(self, "Custom category", "Name of the new category:")
        name = " ".join((name or "").split())[:40]
        if ok and name:
            existing = next((self.category.itemText(i) for i in range(self.category.count())
                             if self.category.itemText(i).lower() == name.lower()
                             and self.category.itemText(i) != CUSTOM_ITEM), None)
            if existing is None:
                self.extra_categories.append(name)
                existing = name
            self._refresh_category_choices(select=existing)
        else:
            self.category.setCurrentIndex(self._last_category_index)
        self.amount.setFocus()

    def _show_error(self, message: str):
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))
        self.amount.setProperty("error", bool(message))
        self.amount.style().unpolish(self.amount)
        self.amount.style().polish(self.amount)

    def submit(self):
        paisa = parse_amount(self.amount.text())
        if not paisa:
            self._show_error("Enter an amount greater than 0.")
            self.amount.setFocus()
            return
        category = self.category.currentText()
        if not category or category == CUSTOM_ITEM:
            self._show_error("Choose a category.")
            return
        date = self.date.date().toString("yyyy-MM-dd")
        time = self.form_time()
        note = " ".join(self.note.text().split())
        try:
            if self.editing_id is not None:
                self.store.update(self.editing_id, date, category, note, paisa, time)
                message = "✓ Changes saved"
            else:
                self.store.add(date, category, note, paisa, time)
                message = "✓ Expense saved"
        except sqlite3.Error as exc:
            QMessageBox.critical(self, APP_NAME, f"Could not save the expense:\n\n{exc}")
            return
        self.reset_form(keep_category=True)
        self.reload()
        self.flash_saved(message)

    def flash_saved(self, message: str):
        self.saved_label.setText(f"{message} · {dt.datetime.now():%H:%M}")

    # Time field. While adding, it follows the clock until you change it yourself. When editing an
    # old entry that has no time it shows "No time", and stays empty unless you set one.
    def _set_time(self, value: QTime):
        self._setting_time = True
        self.time.setTime(value)
        self._setting_time = False

    def _time_edited(self, _value):
        if not getattr(self, "_setting_time", False):
            self._time_follows_clock = False
            if self._edit_without_time:
                self._edit_without_time = False
                self.time.setSpecialValueText("")

    def form_time(self) -> str | None:
        if self._edit_without_time:
            return None
        return self.time.time().toString("HH:mm")

    def _tick(self):
        """Every few seconds: keep the default time current, and refresh the labels after midnight."""
        if self.editing_id is None and self._time_follows_clock and not self.time.hasFocus():
            now = QTime.currentTime()
            if now.hour() != self.time.time().hour() or now.minute() != self.time.time().minute():
                self._set_time(now)
        if dt.date.today() != self._today:
            old, self._today = self._today, dt.date.today()
            if self.editing_id is None and self.date.date().toString("yyyy-MM-dd") == old.isoformat():
                self.date.setDate(QDate.currentDate())
            self.reload()

    def reset_form(self, keep_category: bool = False):
        self.editing_id = None
        self.amount.clear()
        self.note.clear()
        self.date.setDate(QDate.currentDate())
        self._edit_without_time = False
        self.time.setSpecialValueText("")
        self._set_time(QTime.currentTime())
        self._time_follows_clock = True
        if not keep_category:
            self.category.setCurrentIndex(0)
            self._last_category_index = 0
        self.form_title.setText("Add expense")
        self.save_btn.setText("+ Add expense")
        self.cancel_btn.hide()
        self._show_error("")
        self.amount.setFocus()

    def find(self, expense_id: int) -> Expense | None:
        return next((e for e in self.expenses if e.id == expense_id), None)

    def start_edit(self, expense_id: int):
        e = self.find(expense_id)
        if e is None:
            return
        self.editing_id = e.id
        self.amount.setText(plain_amount(e.paisa))
        if self.category.findText(e.category) < 0:
            self.extra_categories.append(e.category)
        self._refresh_category_choices(select=e.category)
        self.date.setDate(QDate.fromString(e.date, "yyyy-MM-dd"))
        self._time_follows_clock = False
        if e.time:
            self._edit_without_time = False
            self.time.setSpecialValueText("")
            self._set_time(QTime.fromString(e.time, "HH:mm"))
        else:
            self.time.setSpecialValueText("No time")
            self._set_time(self.time.minimumTime())
            self._edit_without_time = True
        self.note.setText(e.note)
        self.form_title.setText("Edit expense")
        self.save_btn.setText("Save changes")
        self.cancel_btn.show()
        self._show_error("")
        self.amount.setFocus()
        self.amount.selectAll()

    def confirm_delete(self, expense_id: int):
        e = self.find(expense_id)
        if e is None:
            return
        when = display_date(e.date) + (f", {format_time(e.time)}" if e.time else "")
        details = f"{when}  ·  {e.category}  ·  {format_money(e.paisa)}"
        if e.note:
            details += f"\n{e.note}"
        answer = QMessageBox.question(self, "Delete expense", f"Delete this expense?\n\n{details}",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            self.store.delete(e.id)
        except sqlite3.Error as exc:
            QMessageBox.critical(self, APP_NAME, f"Could not delete the expense:\n\n{exc}")
            return
        if self.editing_id == e.id:
            self.reset_form()
        self.reload()
        self.flash_saved("✓ Expense deleted")

    # ------------------------------------------------------------------ files
    def open_data_folder(self):
        os.startfile(str(self.data_dir))

    def import_csv(self):
        start = Path.home() / "Desktop"
        path, _ = QFileDialog.getOpenFileName(self, "Import CSV", str(start if start.exists() else Path.home()),
                                              "CSV files (*.csv *.txt);;All files (*)")
        if path:
            self.import_csv_file(path)

    def import_csv_file(self, path) -> tuple[int, int, int] | None:
        name = Path(path).name
        try:
            result = parse_expense_csv(path, [self.category.itemText(i) for i in range(self.category.count())])
        except Exception as exc:
            QMessageBox.warning(self, "Import CSV", f"Could not read “{name}”:\n\n{exc}")
            return None
        problems = ""
        if result.errors:
            problems = "\n\nRows that could not be read:\n" + "\n".join(result.errors[:6])
            if len(result.errors) > 6:
                problems += f"\n…and {len(result.errors) - 6} more"
        if not result.records:
            QMessageBox.warning(self, "Import CSV", f"No expenses found in “{name}”.\n\nThe file needs Date and "
                                                    f"Amount columns (Category and Note are optional).{problems}")
            return None
        new, dups = self.store.plan_import(result.records)
        if not new:
            QMessageBox.information(self, "Import CSV", f"Nothing to import: all {dups} expenses in “{name}” are "
                                                        f"already in your tracker.{problems}")
            return 0, dups, len(result.errors)
        summary = f"Found {len(result.records)} expenses in “{name}”.\n\n• {len(new)} new"
        if dups:
            summary += f"\n• {dups} already in your tracker (will be skipped)"
        if result.errors:
            summary += f"\n• {len(result.errors)} unreadable rows (will be skipped)"
        if QMessageBox.question(self, "Import CSV", summary + f"\n\nAdd the {len(new)} new expenses?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
            return None
        try:
            self.store.add_many(new)
        except sqlite3.Error as exc:
            QMessageBox.critical(self, "Import CSV", f"Import failed, nothing was added:\n\n{exc}")
            return None
        self.reload()
        self.flash_saved(f"✓ Imported {len(new)} expenses")
        QMessageBox.information(self, "Import CSV",
                                f"Import finished.\n\nAdded: {len(new)}\nSkipped (duplicates): {dups}\n"
                                f"Skipped (unreadable rows): {len(result.errors)}{problems}")
        return len(new), dups, len(result.errors)

    def export_csv(self):
        default = documents_dir() / f"expenses-{dt.date.today().isoformat()}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV for Excel", str(default), "CSV files (*.csv)")
        if not path:
            return
        try:
            write_expense_csv(path, self.store.all())
        except OSError as exc:
            QMessageBox.warning(self, "Export CSV", f"Could not write the file:\n\n{exc}")
            return
        QMessageBox.information(self, "Export CSV", f"Exported {len(self.expenses)} expenses to:\n{path}")

    def show_about(self):
        AboutDialog(self).exec()

    def run_backup(self):
        try:
            self.store.daily_backup(self.data_dir / "backups")
        except Exception:
            log_error("backup failed")

    # ------------------------------------------------------------------ window state
    def _restore_geometry(self):
        geometry = self.settings.value("window/geometry")
        if geometry is None or not self.restoreGeometry(geometry):
            screen = QApplication.primaryScreen().availableGeometry()
            self.resize(min(1240, screen.width() - 40), min(820, screen.height() - 40))

    def save_window_state(self):
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.sync()

    def closeEvent(self, event):
        self.save_window_state()
        self.run_backup()
        super().closeEvent(event)


# --------------------------------------------------------------------------------------------- startup
def log_error(context: str) -> None:
    try:
        folder = app_data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "error.log", "a", encoding="utf-8") as f:
            f.write(f"\n[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {context}\n{traceback.format_exc()}")
    except Exception:
        pass


def _excepthook(exc_type, exc, tb):
    try:
        folder = app_data_dir()
        with open(folder / "error.log", "a", encoding="utf-8") as f:
            f.write(f"\n[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] unexpected error\n")
            f.write("".join(traceback.format_exception(exc_type, exc, tb)))
    except Exception:
        pass
    if QApplication.instance():
        QMessageBox.critical(None, APP_NAME, f"Something went wrong:\n\n{exc}\n\nYour saved data is safe. "
                                             f"Details were written to error.log in the data folder.")


def create_app(argv=None) -> QApplication:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ExpenseTracker.Desktop")
        except Exception:
            pass
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    QLocale.setDefault(QLocale(QLocale.English, QLocale.Pakistan))
    apply_theme(app)
    icon = resource_path("assets", "icon.png")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    app._dark_titles = DarkTitleBars(app)
    app.installEventFilter(app._dark_titles)
    return app


def open_main_window(data_dir: Path) -> MainWindow:
    data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / DB_NAME)
    try:
        store.daily_backup(data_dir / "backups")
    except Exception:
        log_error("startup backup failed")
    settings = QSettings(str(data_dir / "settings.ini"), QSettings.IniFormat)
    return MainWindow(store, data_dir, settings)


def hold_app_mutex():
    """A named mutex that lives as long as the app; the installer and uninstaller check it and ask
    the user to close the app first. Does nothing else."""
    if sys.platform != "win32":
        return None
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        return [h for h in (kernel32.CreateMutexW(None, False, name) for name in (APP_MUTEX, "Global\\" + APP_MUTEX))
                if h]
    except Exception:
        return None


def main() -> int:
    sys.excepthook = _excepthook
    _mutex = hold_app_mutex()  # noqa: F841 (kept alive until the process exits)
    app = create_app()
    data_dir = app_data_dir()
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        QMessageBox.critical(None, APP_NAME, f"Could not create the data folder:\n{data_dir}\n\n{exc}")
        return 1
    lock = QLockFile(str(data_dir / ".app.lock"))
    if not lock.tryLock(200):
        QMessageBox.information(None, APP_NAME, "Expense Tracker is already open.")
        return 0
    try:
        window = open_main_window(data_dir)
    except Exception as exc:
        log_error("could not open the database")
        QMessageBox.critical(None, APP_NAME, f"Could not open the database:\n{data_dir / DB_NAME}\n\n{exc}")
        return 1
    window.show()
    app.aboutToQuit.connect(window.save_window_state)
    code = app.exec()
    window.store.close()
    lock.unlock()
    return code


if __name__ == "__main__":
    sys.exit(main())
