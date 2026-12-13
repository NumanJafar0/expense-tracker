"""Product information: the single source of truth for the version number and credits.

The About dialog, the .exe file properties, the installer and the setup file name all read
from here (build.bat runs tools/write_build_info.py, which turns this into build files).
To release a new version, change VERSION here, add a CHANGELOG.md entry, and run build.bat.
"""

APP_NAME = "Expense Tracker"
VERSION = "1.0.0"
AUTHOR = "Numan Jafar"
DESCRIPTION = "Simple, offline personal expense manager"
COPYRIGHT_YEAR = "2026"
COPYRIGHT = f"© {COPYRIGHT_YEAR} {AUTHOR}"

# >>> Fill in your GitHub repository link here (shown in the About dialog and in Settings → Apps). <<<
GITHUB_URL = "https://github.com/YOUR-GITHUB-USERNAME/expense-tracker"
