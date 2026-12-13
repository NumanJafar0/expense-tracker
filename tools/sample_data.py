"""Fills a THROWAWAY database with realistic sample expenses and opens the app on it, for screenshots.

    .venv\\Scripts\\python tools\\sample_data.py                      open the app on sample data
    .venv\\Scripts\\python tools\\sample_data.py --screenshots DIR    also save window images to DIR

Your real data (Documents\\Expense Tracker) is never opened or changed: the sample database is
created in a temporary folder, and the script refuses to use the real data folder.
"""
import argparse
import datetime as dt
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SAMPLES = [  # (category, note, low, high, hour range)
    ("Food & Dining", "Chai", 50, 120, (8, 20)),
    ("Food & Dining", "Lunch at cafeteria", 350, 650, (12, 15)),
    ("Food & Dining", "Dinner with friends", 900, 2200, (19, 23)),
    ("Food & Dining", "Groceries", 1200, 4500, (10, 21)),
    ("Transport", "Rickshaw", 150, 400, (7, 22)),
    ("Transport", "Bus fare", 60, 120, (7, 19)),
    ("Transport", "Ride to campus", 300, 700, (7, 10)),
    ("University", "Printouts", 100, 600, (9, 17)),
    ("University", "Notebook and pens", 250, 800, (9, 17)),
    ("Bills & Utilities", "Mobile package", 600, 1500, (9, 22)),
    ("Bills & Utilities", "Internet bill", 2500, 3500, (9, 22)),
    ("Shopping", "T-shirt", 1200, 2800, (14, 21)),
    ("Shopping", "Phone charger", 900, 1800, (14, 21)),
    ("Health", "Pharmacy", 300, 1500, (10, 21)),
    ("Entertainment", "Cinema ticket", 800, 1500, (17, 22)),
    ("Personal", "Haircut", 400, 800, (11, 20)),
]
MONTHLY = [("Hostel", "Monthly rent", 15000), ("Bills & Utilities", "Electricity share", 2200)]


def make_records(days: int = 75, seed: int = 7):
    rng = random.Random(seed)
    today = dt.date.today()
    out = []
    for back in range(days):
        day = today - dt.timedelta(days=back)
        if day.day == 1:
            for cat, note, amount in MONTHLY:
                out.append((day.isoformat(), cat, note, amount * 100, "10:00"))
        for _ in range(rng.choice([0, 1, 1, 2, 2, 3])):
            cat, note, lo, hi, (h0, h1) = rng.choice(SAMPLES)
            amount = round(rng.randint(lo, hi), -1)
            out.append((day.isoformat(), cat, note, amount * 100, f"{rng.randint(h0, h1 - 1):02d}:{rng.choice(range(0, 60, 5)):02d}"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--folder", type=Path, default=Path(tempfile.gettempdir()) / "ExpenseTracker-sample-data",
                    help="throwaway data folder (recreated each run)")
    ap.add_argument("--screenshots", type=Path, help="save window images here and exit")
    args = ap.parse_args()

    import expense_tracker as et

    folder = args.folder.resolve()
    real = (et.documents_dir() / "Expense Tracker").resolve()
    if folder == real or real in folder.parents or folder in real.parents:
        print(f"Refusing to use {folder}: that would touch your real data.")
        return 1
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    os.environ["EXPENSE_TRACKER_DATA_DIR"] = str(folder)

    store = et.Store(folder / et.DB_NAME)
    records = make_records()
    store.add_many(records)
    store.close()
    print(f"Sample database with {len(records)} expenses: {folder / et.DB_NAME}")

    if not args.screenshots:
        return et.main()

    out = args.screenshots
    out.mkdir(parents=True, exist_ok=True)
    app = et.create_app([])
    win = et.open_main_window(folder)
    win.resize(1240, 800)
    win.show()
    app.processEvents()
    from PySide6.QtTest import QTest
    QTest.qWait(400)
    win.grab().save(str(out / "main-window.png"))
    about = et.AboutDialog(win)
    about.show()
    QTest.qWait(200)
    about.grab().save(str(out / "about.png"))
    about.close()
    win.close()
    win.store.close()
    print(f"Saved images to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
