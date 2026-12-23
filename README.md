# Automated Indian AMC Addendum Downloader (Playwright + Page Object Model)

A dependable, production-grade automation system built with **Playwright** and the **Page Object Model (POM)** to download, filter, and track daily Addendums, Notices-cum-Addenda, and Statutory Disclosures across **50 Indian Asset Management Companies (AMCs)**.

**Verified Coverage (Dec 2026 audit): `48 / 50` AMCs (96%) extracting `8,274+` authentic addendums.**

---

## 📚 Complete System Documentation

For detailed technical architectures and enterprise operational guides, please refer to:
* 🛠️ **[Developer & Technical Manual](DEVELOPER_MANUAL.md)**: Full Playwright + POM architecture, per-AMC page object classes, stopping logic engine, and setup guide.
* 🏢 **[Office & Enterprise System Documentation](OFFICE_SYSTEM_DOCUMENTATION.md)**: Business documentation, technology justifications, statutory disclosure catalog across all 50 AMCs, and SOP.

---

## 🌟 Key Features

1. **Playwright + Page Object Model (POM) Architecture (`engine/pages/`)**:
   * `BaseAMCPage`: reusable navigation, disclaimer/modal dismissal, accordion expansion, network/DOM extraction, strict noise filtering, and read-only WAF/CAPTCHA detection.
   * Specialized **API & Hybrid Page Objects** (`api_pages.py`): SBI (`MM/DD/YYYY` CMS AJAX), Sundaram, Trust, Union, Choice, PGIM India, AlphaGrep, WhiteOak, UTI, Edelweiss, and HDFC.
   * Specialized **Interactive SPA Page Objects** (`interactive_pages.py`): Wealth Company, 360 ONE, Axis, ICICI Prudential, ITI, Bandhan, and Taurus.
   * Automatic browser cookie fallback in `engine/downloader.py` (Playwright `APIRequestContext`) plus strict `%PDF-` magic-byte validation.
2. **Multi-Mode First-Run Stopping Logic (`engine/stopping_policy.py`)**:
   * Always orders documents **Latest -> Oldest** before applying any stopping rule — including automatic reversal of oldest-first sites (`ascending`) and grouped-by-year ascending sites (`ascending_groups`, e.g., Zerodha `2023-24` → `2026-27`).
   * **Default safe mode**: `--stop-mode count` (`--max-per-amc 30`) caps each AMC at the **30 newest PDFs** with no date cutoff, so websites that omit dates never skip recent addendums.
   * Optional overrides: `--stop-mode {count,last_30_days,current_fy,from_date,all}`, `--days N`, `--from-date YYYY-MM-DD`, `--max-per-amc N`, `--strict-date`, and `--stop-after-existing K`.
3. **Excel Master Tracker (`data/addendum_master_tracker.xlsx`)**:
   * Visual Microsoft Excel ledger with batch-buffered saves (fast for large runs), clickable local/remote hyperlinks, and O(1) in-memory deduplication.
4. **Preserves 100% Original Server File Names**:
   * Saves exact raw filenames into per-AMC subfolders (`downloads/<Day Folder>/<AMC Name>/<original_filename>.pdf`) to avoid collisions without renaming.
5. **Historical Archive Importer (`import_existing.py`)**:
   * One-time scan of existing downloaded PDFs into `data/addendum_master_tracker.xlsx` to skip previously archived files.
6. **Dynamic Indian Financial Year Engine**:
   * Automatically resolves `{current_fy}`, `{current_fy_long}`, and `{current_year}` across catalog URLs and API queries.

---

## 🚀 How to Run

### Setup (New Machine)
```bash
pip install -r requirements.txt
python -m playwright install chromium
```

### Option 1: Safe Default Run (Last 30 Days, Latest -> Oldest)
```bash
python main.py
```

### Option 2: Stopping Logic Examples
```bash
# Current Indian Financial Year (from April 1)
python main.py --stop-mode current_fy

# Rolling custom window (e.g., last 7 days)
python main.py --days 7

# Explicit cutoff date + strict undated skipping
python main.py --from-date 2026-12-01 --strict-date

# Cap newest downloads per AMC on the first cycle
python main.py --stop-mode current_fy --max-per-amc 10

# Full historical dump (explicit opt-in)
python main.py --stop-mode all

# Single AMC preview / visible browser debugging
python main.py --amc axis --dry-run
python main.py --amc kotak --headed
```

### Option 3: Audit All 50 AMCs
```bash
python engine/batch_auditor.py 1 50
```

### Option 4: Ingest Existing Past Downloads (One-Time Setup)
```bash
python import_existing.py --folder "C:\path\to\your\previous_downloads"
```

### Option 5: One-Click Runner / Executable
```text
run_daily_downloader.bat
dist\AMC_Addendum_Downloader\AMC_Addendum_Downloader.exe
```

### Current Known Exceptions (2 / 50)
* **Kotak Mahindra Mutual Fund (#26)**: Redirects to `validate.perfdrive.com` (Radware/Perfdrive hCaptcha). Not bypassed; run `--amc kotak --headed` for manual browser access.
* **Mahindra Manulife Mutual Fund (#28)**: `/downloads` and `/msif/downloads` currently render only the header/footer shell with encrypted API payloads.

---

## ⏰ How to Schedule Daily Execution in Windows (Task Scheduler)

You can set this to run automatically every morning at, say, 8:00 AM:

1. Press `Win + R`, type `taskschd.msc`, and press **Enter**.
2. Click **Create Basic Task...** in the right-hand panel.
3. **Name**: `Daily AMC Addendum Downloader`.
4. **Trigger**: Select **Daily** and set your desired time (e.g. `08:00 AM`).
5. **Action**: Select **Start a program**.
6. **Program/script**: Click Browse and select:
   `c:\Users\Shahin Chakraborty\Desktop\adendum_download\run_daily_downloader.bat`
7. **Start in (optional)**: Enter the folder path:
   `c:\Users\Shahin Chakraborty\Desktop\adendum_download`
8. Click **Finish**.

---

## ⚙️ Adding or Customizing AMCs

All 50 AMCs are declared in:
```text
config/amc_catalog.json
```
Each AMC configuration includes:
* `id`: Unique identifier (e.g. `zerodha`, `hdfc`, `canara_robeco`)
* `name`: Display name
* `url`: Target web page
* `enabled`: `true` / `false`
