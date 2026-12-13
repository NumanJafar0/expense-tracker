# Screenshots

All screenshots use **sample data**, never real expenses.

| File | What it shows | How it is made |
|------|---------------|----------------|
| `main-window.png` | The main window with the day-by-day expense list | `tools\sample_data.py --screenshots docs\screenshots` |
| `about.png` | The About dialog | same command |

Regenerate both (uses a temporary sample database):

```bat
.venv\Scripts\python tools\sample_data.py --screenshots docs\screenshots
```

## Optional, taken by hand

These are not in the README yet. To add them, capture the window with **Win + Shift + S** → Window mode,
save it here with the name below, and add it to the README's Screenshots table.

| File | What to capture |
|------|-----------------|
| `installer.png` | Run the setup file and capture the Welcome page (shows "Made by Numan Jafar"), then click Cancel. |
| `apps-entry.png` | Settings → Apps → Installed apps, search "Expense", capture the entry showing publisher Numan Jafar. |
