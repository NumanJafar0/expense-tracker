# Expense Tracker

**Simple, offline personal expense manager for Windows.**

Made by **Numan Jafar**.

## Screenshots

| Main window | About |
|---|---|
| ![Main window](docs/screenshots/main-window.png) | ![About dialog](docs/screenshots/about.png) |

*(Screenshots use sample data.)*

## Features

- **Quick entry**: amount (PKR), category, date, optional time and note. Press Enter to save.
- **Expense history** grouped by day (Today, Yesterday, …) with a total for each day.
- **Search and filters** by text, month and category, with a running total.
- **Summary cards** for all-time spending, this month and the number of entries.
- **Monthly breakdown** by category.
- **Custom categories**, plus edit and delete for any entry.
- **CSV import** (skips duplicates) and **CSV export** that opens correctly in Excel.
- **Saved automatically** to a local database, with a **daily backup** (the last 14 are kept).
- **Fully offline**: no account, no internet, no tracking.
- Dark theme, fast even with thousands of entries.

## Download

Get the latest **Expense-Tracker-Setup.exe** from the [**Releases page**](https://github.com/NumanJafar0/expense-tracker/releases/latest), run it and follow the wizard.

### "Windows protected your PC"

The installer is not code-signed (signing certificates are expensive for a free hobby project), so Windows SmartScreen
may warn you the first time. Click **More info → Run anyway**. You can check the source code yourself in this
repository.

## Your data

- Your expenses are stored on your own PC in **`Documents\Expense Tracker`**:
  - `expenses.db`: the database (SQLite)
  - `backups\`: one dated copy per day, the last 14 kept
- Nothing is ever uploaded anywhere.
- **Uninstalling keeps your data.** Installing a newer version upgrades in place and keeps your data too. To remove
  your data completely, delete the `Documents\Expense Tracker` folder yourself.

## Build from source

Requirements: **Windows 10/11 (64-bit)**, **Python 3.12 or newer** (tested with 3.14), and
**[Inno Setup 6](https://jrsoftware.org/isdl.php)** for the installer (`winget install JRSoftware.InnoSetup`).

```bat
git clone https://github.com/NumanJafar0/expense-tracker.git
cd expense-tracker
build.bat
```

`build.bat` creates a virtual environment, installs the dependencies, builds the app with PyInstaller
(`dist\Expense Tracker\`) and then the installer (`release\Expense-Tracker-Setup-<version>.exe`).

Run from source without building:

```bat
.venv\Scripts\python expense_tracker.py
```

Run the automated test (uses a throwaway data folder, never your real data):

```bat
.venv\Scripts\python tests\smoke_test.py
```

Try the app with realistic **sample data** (for screenshots or demos; uses a temporary folder):

```bat
.venv\Scripts\python tools\sample_data.py
```

### Releasing a new version

1. Change `VERSION` in `app_info.py` (the single source of truth for the About dialog, the .exe properties, the installer and the setup file name).
2. Add an entry to `CHANGELOG.md`.
3. Run `build.bat` and upload `release\Expense-Tracker-Setup-<version>.exe` to a new GitHub Release.

## Tech stack

- **Python 3** with **PySide6 (Qt 6)** for the user interface
- **SQLite** for storage
- **PyInstaller** to package the app
- **Inno Setup 6** for the Windows installer

## Project layout

| Path | What it is |
|------|------------|
| `expense_tracker.py` | The app |
| `app_info.py` | Name, version, author and GitHub link |
| `build.bat` | One-click build of the app and the installer |
| `installer/ExpenseTracker.iss` | Inno Setup installer script |
| `make_icon.py` | Draws the app icon |
| `tools/` | Build helper and sample-data generator |
| `tests/smoke_test.py` | End-to-end test |

## License

[MIT](LICENSE) © 2026 Numan Jafar
