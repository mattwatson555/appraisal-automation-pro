# Appraisal Automation Professional (AAP) — Build & Run Guide

## Run directly (no build needed)

```bash
cd pao_app
pip install -r requirements.txt
python -m playwright install chromium
python app.py
```

---

## Build Windows .exe

### Prerequisites

```bash
pip install pyinstaller customtkinter httpx beautifulsoup4 playwright
python -m playwright install chromium
```

### Build

```bash
cd pao_app
pyinstaller AAP.spec
```

Output: `dist/AAP.exe`

> **Note on Playwright:** Playwright manages its own browser binaries (~150 MB)
> stored in `%LOCALAPPDATA%\ms-playwright` on Windows. The first time a user
> runs the .exe, if they haven't installed browsers, run:
> ```
> python -m playwright install chromium
> ```
> Parcel# lookups (the fast path) **do not** need Playwright at all.

---

## How to use

### Tab 1 — Parcel (fastest)
Enter a Duval County RE# like `023364-0000` and press Enter or click Search.
Returns the full property record in under 2 seconds.

### Tab 2 — Address
Fill in Street Number, Street Name, Street Type, and optionally City.
A headless browser will open briefly in the background to handle the
ASP.NET form, then return all matching records.

### Tab 3 — Owner
Enter a last name (e.g., `SALAMEH`) or last + first (e.g., `SALAMEH RAMZI`).
Returns all matching properties.

---

## Export

- **Export CSV** — flat table with one row per property, all fields
- **Export JSON** — full nested record including sales history, buildings, land

---

## Adding counties

Each county is a separate adapter file. Drop a new `adapters/broward.py`,
register it in `COUNTIES` dict in `app.py`, and the dropdown auto-gains it.
