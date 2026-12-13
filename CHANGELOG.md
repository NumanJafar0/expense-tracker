# Changelog

All notable changes to Expense Tracker are listed here. Versions follow [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-13

First public release.

### Added
- Add, edit and delete expenses with amount (PKR), category, date, optional time and note.
- Expense history grouped by day ("Today", "Yesterday", …) with day totals, search, and month and category filters.
- Summary cards (all-time, this month, number of entries) and a monthly breakdown by category.
- Custom categories.
- CSV import (with duplicate detection) and CSV export for Excel.
- Automatic saving to a local SQLite database in `Documents\Expense Tracker`, with a daily backup (last 14 kept).
- About dialog and "Made by Numan Jafar" credit.
- Windows installer (Inno Setup) with Start Menu and optional Desktop shortcut, a Settings → Apps entry and an uninstaller that keeps your data.
