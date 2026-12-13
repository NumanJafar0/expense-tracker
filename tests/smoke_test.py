"""End-to-end test of the Expense Tracker window, using a throw-away data folder.

Run:  .venv\\Scripts\\python tests\\smoke_test.py  [output folder]

All mouse and keyboard events are delivered straight to the app's own widgets inside this
process (Qt test events). Nothing goes through Windows input, so no other window is affected.
"""
import datetime as dt
import os
import shutil
import sqlite3
import sys
import tempfile
import time as _time
from pathlib import Path

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="expense-test-"))
DATA = OUT / "data"
shutil.rmtree(DATA, ignore_errors=True)
DATA.mkdir(parents=True)
os.environ["EXPENSE_TRACKER_DATA_DIR"] = str(DATA)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QDate, QEvent, QPointF, Qt, QTime  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

import expense_tracker as et  # noqa: E402

answers = []
QMessageBox.question = staticmethod(lambda *a, **k: (answers.append(("question", a[2])), QMessageBox.Yes)[1])
QMessageBox.information = staticmethod(lambda *a, **k: (answers.append(("info", a[2])), QMessageBox.Ok)[1])
QMessageBox.warning = staticmethod(lambda *a, **k: (answers.append(("warning", a[2])), QMessageBox.Ok)[1])
QMessageBox.critical = staticmethod(lambda *a, **k: (answers.append(("critical", a[2])), QMessageBox.Ok)[1])
QInputDialog.getText = staticmethod(lambda *a, **k: ("Gym", True))

checks = 0


def check(cond, msg):
    global checks
    if not cond:
        raise AssertionError(msg)
    checks += 1
    print("  ok -", msg)


def db_rows(path=None):
    con = sqlite3.connect(path or DATA / "expenses.db")
    rows = con.execute("SELECT date, category, note, amount_paisa, time FROM expenses ORDER BY id").fetchall()
    con.close()
    return rows


def pump(ms=50):
    QTest.qWait(ms)


def move_to(view, pos):
    ev = QMouseEvent(QEvent.MouseMove, QPointF(pos), view.viewport().mapToGlobal(QPointF(pos)),
                     Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(view.viewport(), ev)


def items(win):
    return win.history_model.items


def days(win):
    return [it for it in items(win) if isinstance(it, et.DayItem)]


def row_of(win, pred):
    return next(i for i, it in enumerate(items(win)) if isinstance(it, et.Expense) and pred(it))


today = dt.date.today()
yesterday = today - dt.timedelta(days=1)
T, Y = today.isoformat(), yesterday.isoformat()

# ------------------------------------------------------------------ 1. migration of an old database
print("1. Migrating an old (version 1) database")
V1_SCHEMA = """CREATE TABLE expenses (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, category TEXT NOT NULL,
 note TEXT NOT NULL DEFAULT '', amount_paisa INTEGER NOT NULL CHECK (amount_paisa > 0),
 created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')), updated_at TEXT);
 CREATE INDEX idx_expenses_date ON expenses(date); PRAGMA user_version = 1;"""
con = sqlite3.connect(DATA / "expenses.db")
con.executescript(V1_SCHEMA)
old = [(Y, "Food & Dining", "Chai", 6000), (Y, "Food & Dining", "Biryani", 52000), (T, "Transport", "", 15000),
       ("2025-12-29", "Shopping", "Winter jacket", 555000), ("2026-11-02", "Hostel", "November rent", 1500000)]
con.executemany("INSERT INTO expenses (date, category, note, amount_paisa) VALUES (?, ?, ?, ?)", old)
con.commit()
before = et._fingerprint(con)
con.close()

app = et.create_app([])
win = et.open_main_window(DATA)
store = win.store
check("time" in store._columns(), "time column added")
check(et._fingerprint(store.conn) == before, "every original value unchanged after migration")
check(all(r[4] is None for r in db_rows()), "old entries have no time")
mb = store.migration_backup
check(mb is not None and mb.exists() and mb.name.startswith("expenses-before-time-update-"), "safety backup made")
bcon = sqlite3.connect(mb)
check(et._fingerprint(bcon) == before and "time" not in [r[1] for r in bcon.execute("PRAGMA table_info(expenses)")],
      "safety backup is the untouched old database")
bcon.close()
check(store.conn.execute("PRAGMA user_version").fetchone()[0] == 2, "schema version 2")
store2 = et.Store(DATA / "expenses.db")
check(store2.migration_backup is None, "opening again does not migrate twice")
store2.close()

win.show()
win.resize(1240, 760)
pump(300)

# ------------------------------------------------------------------ 2. add with time
print("2. Adding with a time (Enter submits)")
check(abs(win.time.time().secsTo(QTime.currentTime())) < 120, "Time field defaults to now")
QTest.keyClicks(win.amount, "250")
win.category.setCurrentIndex(win.category.findText("Food & Dining"))
win.time.setTime(QTime(18, 10))  # user picks 6:10 PM
QTest.keyClicks(win.note, "Chai and samosa")
QTest.keyClick(win.note, Qt.Key_Return)
pump()
check(db_rows()[-1] == (T, "Food & Dining", "Chai and samosa", 25000, "18:10"), "saved with time 18:10")
check(win.time.text() != "" and win._time_follows_clock, "form reset; time follows the clock again")
QTest.keyClicks(win.amount, "1200")
win.category.setCurrentIndex(win.category.findText("University"))
win.time.setTime(QTime(9, 5))
QTest.keyClicks(win.note, "Printouts")
QTest.keyClick(win.amount, Qt.Key_Enter)
pump()
QTest.keyClicks(win.amount, "90")
win.category.setCurrentIndex(win.category.findText("Food & Dining"))
win.date.setDate(QDate.fromString(Y, "yyyy-MM-dd"))
win.time.setTime(QTime(16, 45))
QTest.keyClicks(win.note, "Chai")
QTest.mouseClick(win.save_btn, Qt.LeftButton)
pump()
check(len(db_rows()) == 8, "8 expenses stored")

# ------------------------------------------------------------------ 3. grouping and labels
print("3. Day grouping, labels and order")
labels = [d.label for d in days(win)]
check(labels[0] == "TODAY" and labels[1] == "YESTERDAY", f"TODAY / YESTERDAY headers: {labels[:2]}")
check("MONDAY, 29 DEC 2025" in labels, "other-year label 'MONDAY, 29 DEC 2025'")
nov = dt.date(2026, 11, 2)
check(f"{et.WEEKDAYS[nov.weekday()]}, 2 NOV" in labels or today.year != 2026, "same-year label without year")
check([d.date for d in days(win)] == sorted([d.date for d in days(win)], reverse=True), "newest day first")
today_rows = [it for it in items(win)[1:] if isinstance(it, et.Expense) and it.date == T]
check([e.time for e in today_rows] == ["18:10", "09:05", None], f"newest time first, untimed last: {[e.time for e in today_rows]}")
yd = next(d for d in days(win) if d.date == Y)
check(yd.count == 3 and yd.total == 6000 + 52000 + 9000, "yesterday: 3 expenses, Rs. 670")
check(et.day_total_text(yd) == "3 EXPENSES · RS. 670", et.day_total_text(yd))
dec = next(d for d in days(win) if d.date == "2025-12-29")
check(et.day_total_text(dec) == "RS. 5,550", "single expense shows only the total")
for d in days(win):
    rows = [it for it in items(win) if isinstance(it, et.Expense) and it.date == d.date]
    assert d.count == len(rows) and d.total == sum(e.paisa for e in rows)
check(True, "every day header matches its rows")

print("4. Day totals follow the filters")
win.search.setText("chai")
pump()
yd = next(d for d in days(win) if d.date == Y)
td = next(d for d in days(win) if d.date == T)
check(et.day_total_text(yd) == "2 EXPENSES · RS. 150" and et.day_total_text(td) == "RS. 250",
      f"search 'chai': yesterday {et.day_total_text(yd)}, today {et.day_total_text(td)}")
check(win.count_label.text() == "3 entries" and win.filter_total.text() == "Total: Rs. 400", "footer follows search")
win.search.setText("zzz-nothing")
check(win.table_stack.currentIndex() == 1 and win.empty_label.text() == "No expenses match your filters.",
      "empty state message")
win.search.clear()
win.category_filter.setCurrentIndex(win.category_filter.findData("Food & Dining"))
check(all(isinstance(i, et.DayItem) or i.category == "Food & Dining" for i in items(win)), "category filter")
win.category_filter.setCurrentIndex(0)
win.month_filter.setCurrentIndex(win.month_filter.findData("2025-12"))
check(len(days(win)) == 1 and win.filter_total.text() == "Total: Rs. 5,550", "month filter")
win.month_filter.setCurrentIndex(0)
check(win.count_label.text() == "8 entries", "footer '8 entries' with no filters")
pump(200)
win.grab().save(str(OUT / "screenshot-main.png"))

# ------------------------------------------------------------------ 5. hover, edit and delete buttons
print("5. Hover shows Edit/Delete; buttons work")
view = win.history
r = row_of(win, lambda e: e.note == "Printouts")
rect = view.visualRect(win.history_model.index(r))
move_to(view, rect.center())
check(view.hover_row == r and view.hover_part == "row", "hovering the row is tracked")
g = view.delegate().layout(rect, items(win)[r])
move_to(view, g["delete"].center())
check(view.hover_part == "delete", "hovering the trash button")
win.grab().save(str(OUT / "screenshot-hover.png"))
view.viewport().grab().save(str(OUT / "screenshot-hover-list.png"))
QApplication.sendEvent(view.viewport(), QEvent(QEvent.Leave))
check(view.hover_row == -1, "buttons hidden after the mouse leaves")
move_to(view, g["edit"].center())
QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, g["edit"].center())
pump()
check(win.editing_id is not None and win.form_title.text() == "Edit expense" and win.amount.text() == "1200",
      "Edit button opens the expense in the form")
check(win.time.time() == QTime(9, 5), "its time 9:05 AM is shown")
win.time.setTime(QTime(10, 30))  # change the time while editing
QTest.keyClick(win.amount, Qt.Key_Return)
pump()
check((T, "University", "Printouts", 120000, "10:30") in db_rows() and len(db_rows()) == 8, "edited time saved")

r = row_of(win, lambda e: e.note == "Biryani")
rect = view.visualRect(win.history_model.index(r))
g = view.delegate().layout(rect, items(win)[r])
move_to(view, g["delete"].center())
QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, g["delete"].center())
pump()
check(answers[-1][0] == "question" and "Biryani" in answers[-1][1], "asked before deleting")
check(len(db_rows()) == 7 and all(x[2] != "Biryani" for x in db_rows()), "deleted from disk")

print("6. Double-click edits; Delete key deletes; keyboard skips day headers")
r = row_of(win, lambda e: e.note == "Winter jacket")
rect = view.visualRect(win.history_model.index(r))
QTest.mouseDClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, rect.adjusted(80, 0, -300, 0).center())
pump()
check(win.editing_id == items(win)[r].id, "double-click opens edit")
win.reset_form()
view.setFocus()
view.setCurrentIndex(win.history_model.index(row_of(win, lambda e: e.note == "Chai and samosa")))
QTest.keyClick(view, Qt.Key_Down)
QTest.keyClick(view, Qt.Key_Down)
cur = items(win)[view.currentIndex().row()]
check(isinstance(cur, et.Expense) and cur.date == T and cur.time is None, "Down arrow moves row to row")
QTest.keyClick(view, Qt.Key_Down)
cur = items(win)[view.currentIndex().row()]
check(isinstance(cur, et.Expense) and cur.date == Y, "Down arrow jumps over the day header")
QTest.keyClick(view, Qt.Key_Delete)
pump()
check(answers[-1][0] == "question" and len(db_rows()) == 6, "Delete key deletes after confirming")

# ------------------------------------------------------------------ 7. old entries without a time
print("7. Old entries without a time")
old_row = next(it for it in items(win) if isinstance(it, et.Expense) and it.note == "" and it.date == T)
check(old_row.time is None, "untimed entry listed (grey line shows just the category)")
win.start_edit(old_row.id)
pump()
check(win.time.text() == "No time", "edit form shows 'No time'")
win.grab().save(str(OUT / "screenshot-edit-no-time.png"))
win.amount.setText("160")
QTest.keyClick(win.amount, Qt.Key_Return)
pump()
check((T, "Transport", "", 16000, None) in db_rows(), "saving without touching the time keeps it empty")
win.start_edit(old_row.id)
win.time.setTime(QTime(8, 15))
QTest.keyClick(win.amount, Qt.Key_Return)
pump()
check((T, "Transport", "", 16000, "08:15") in db_rows(), "an old entry can be given a time")

# ------------------------------------------------------------------ 8. CSV import / export
print("8. CSV import without and with a Time column")
legacy = OUT / "old-html-export.csv"
legacy.write_bytes(("﻿" + "\r\n".join([
    '"Date","Category","Amount (PKR)","Note"',
    f'"{Y}","Food & Dining","60","Chai"',            # already there (untimed) -> duplicate
    '"2026-10-03","Food & Dining","450","Lunch, cafeteria"',
    '"2026-10-03","Food & Dining","450","Lunch, cafeteria"',
    '"2026-10-05","Hostel","Rs. 15,000","October rent"',
    '"not a date","Other","100","bad row"',
])).encode("utf-8"))
res = win.import_csv_file(legacy)
check(res == (3, 1, 1), f"no Time column: 3 added, 1 duplicate, 1 unreadable -> {res}")
check(("2026-10-05", "Hostel", "October rent", 1500000, None) in db_rows(), "imported without a time")

timed = OUT / "with-time.csv"
timed.write_text("\n".join([
    "Date,Time,Category,Amount,Note",
    "2026-12-01,6:10 PM,Food & Dining,350,Dinner",
    "2026-12-01,08:05,Transport,120,Rickshaw",
    "2026-12-02,,Shopping,999,No time here",
    "2026-12-03 21:45,,Health,500,Time inside the date cell",
]), encoding="utf-8")
res = win.import_csv_file(timed)
check(res == (4, 0, 0), f"with Time column: 4 added -> {res}")
rows = db_rows()
check(("2026-12-01", "Food & Dining", "Dinner", 35000, "18:10") in rows, "'6:10 PM' imported as 18:10")
check(("2026-12-01", "Transport", "Rickshaw", 12000, "08:05") in rows, "'08:05' imported")
check(("2026-12-02", "Shopping", "No time here", 99900, None) in rows, "empty time cell -> no time")
check(("2026-12-03", "Health", "Time inside the date cell", 50000, "21:45") in rows, "time taken from date cell")
check(win.import_csv_file(timed) == (0, 4, 0), "re-importing the timed file adds nothing")

exp = OUT / "export.csv"
et.write_expense_csv(exp, win.store.all())
text = exp.read_bytes()
check(text.startswith(b"\xef\xbb\xbf"), "export has UTF-8 BOM")
lines = text.decode("utf-8-sig").splitlines()
check(lines[0] == '"Date","Time","Category","Amount (PKR)","Note"', "export has a Time column")
check('"2026-12-01","6:10 PM","Food & Dining","350","Dinner"' in lines, "time exported as 6:10 PM")
n = len(db_rows())
win.import_csv_file(exp)
check(len(db_rows()) == n, "re-importing own export adds nothing")

# ------------------------------------------------------------------ 9. performance
print("9. Performance with thousands of entries")
import random  # noqa: E402
random.seed(1)
bulk = []
for i in range(4000):
    d = today - dt.timedelta(days=random.randint(0, 900))
    bulk.append((d.isoformat(), random.choice(et.DEFAULT_CATEGORIES), f"Bulk {i}", random.randint(1, 50000) * 100,
                 f"{random.randint(0, 23):02d}:{random.randint(0, 59):02d}" if i % 5 else None))
win.store.add_many(bulk)
t0 = _time.perf_counter()
win.reload()
pump(10)
t_reload = _time.perf_counter() - t0
t0 = _time.perf_counter()
win.search.setText("bulk 1")
pump(10)
t_search = _time.perf_counter() - t0
win.search.clear()
pump(50)
sb = view.verticalScrollBar()
t0 = _time.perf_counter()
for v in range(0, sb.maximum(), max(1, sb.maximum() // 40)):
    sb.setValue(v)
    view.viewport().repaint()
t_scroll = (_time.perf_counter() - t0) / 40
print(f"     reload {t_reload * 1000:.0f} ms, search {t_search * 1000:.0f} ms, one scroll repaint {t_scroll * 1000:.1f} ms")
check(t_reload < 1.5 and t_search < 1.0 and t_scroll < 0.05, "fast with 4,000+ entries")
sb.setValue(0)

# ------------------------------------------------------------------ 10. close and reopen
print("10. Close and reopen")
expected = db_rows()
win.resize(1111, 666)
pump(100)
win.close()
win.store.close()
pump(100)
win2 = et.open_main_window(DATA)
win2.show()
pump(300)
check(db_rows() == expected and len(win2.expenses) == len(expected), f"{len(expected)} expenses after reopening")
check(win2.width() == 1111 and win2.height() == 666, "window size remembered")
check(sum(d.count for d in days(win2)) == len(expected), "all entries grouped after reopening")
win2.close()
win2.store.close()

print("11. Helpers")
check(et.format_time("18:10") == "6:10 PM" and et.format_time("00:05") == "12:05 AM", "12-hour time format")
check(et.parse_time("6:10 pm") == "18:10" and et.parse_time("12:00 AM") == "00:00" and et.parse_time("25:00") is None,
      "time parsing")
check(et.day_label("2025-12-29", dt.date(2026, 12, 12)) == "MONDAY, 29 DEC 2025", "day label other year")
check(et.day_label("2026-12-09", dt.date(2026, 12, 12)) == "WEDNESDAY, 9 DEC", "day label same year")

print("12. Credits and About dialog")
import app_info  # noqa: E402
win3 = et.open_main_window(DATA)
win3.show()
pump(100)
labels = [w.text() for w in win3.findChildren(et.QLabel)]
check(f"Made by {app_info.AUTHOR}" in labels, "footer credit shown in the main window")
check(win3.about_btn.isVisible(), "About button in the header")
about = et.AboutDialog(win3)
about.show()
pump(100)
texts = [w.text() for w in about.findChildren(et.QLabel)]
check(et.APP_NAME in texts and f"Version {app_info.VERSION}" in texts, "About shows name and version")
check(f"Made by {app_info.AUTHOR}" in texts and app_info.DESCRIPTION in texts and app_info.COPYRIGHT in texts,
      "About shows author, description and copyright")
check(any(app_info.GITHUB_URL in t for t in texts), "About links to the GitHub repo")
about.grab().save(str(OUT / "screenshot-about.png"))
about.close()
win3.close()
win3.store.close()

print(f"\nALL {checks} CHECKS PASSED. Output in {OUT}")
