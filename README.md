<div align="center">

# SmartRPC — Project Luna

**Intelligent, Privacy-First Discord Rich Presence Manager for Windows 10 & 11**

![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?style=for-the-badge&logo=windows)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-PySide6%20(Qt6)-41CD52?style=for-the-badge&logo=qt&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-5865F2?style=for-the-badge)

Automatic Discord Rich Presence that detects your active apps, IDE files, Blender scenes, YouTube videos, Claude sessions, and playing media — complete with a Discord-styled desktop dashboard, System Tray controls, `+1` game activity stacking, and **Sensitive Mode** protection.

</div>

---

## Key Features

- **Live Discord Rich Presence Preview**: Real-time preview card in the dashboard showing exactly what Discord displays (app artwork, language sub-icons, verb, details, state, and ticking elapsed timer).
- **Dual-Bridge Transport + `+1` Activity Stacking**:
  - Connects seamlessly to **Vesktop + Vencord** via Chrome DevTools Protocol (`port 9222`) or directly to **Discord Desktop** via Win32 Named Pipes (`discord-ipc-1..9` before `0`).
  - Automatically switches activity verbs (`Watching` / `Listening` / `Competing`) when native games (Minecraft, RDR2, Valorant, CS2, etc.) are running so your workspace stacks cleanly alongside your game.
- **Sensitive Mode (ON by Default)**:
  - Filters window titles and browser URLs against an editable explicit/private keyword blacklist (`incognito`, `bank`, `password`, `nsfw`, etc.).
  - Shows a **GUI notification banner** (and System Tray toast when minimized) whenever a task is blocked, with a **one-click `Allow This Task (Un-explicit)`** button and a whitelist manager so you can allow or re-block individual tasks anytime.
- **Apps & Visibility Manager**:
  - Automatically discovers apps as you use them and lets you toggle any app between **Showing** and **Ignored** with one click, or add custom `.exe` rules.
- **Windows Auto-Start & System Tray**:
  - Starts automatically with Windows minimized to the System Tray (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SmartRPC`), with live ON/OFF switches in the Dashboard, Settings, and Tray menu.
- **Smart Parsers & 40+ Supported Apps**:
  - **AI & Creativity**: Midjourney, Claude (Desktop/CLI/Web), ChatGPT, Microsoft Copilot, Runway, Blender, Adobe Photoshop, Adobe Premiere Pro, Adobe Lightroom, DaVinci Resolve, Adobe Acrobat, Fusion 360, Figma.
  - **Dev & Productivity**: VS Code, Antigravity IDE, JetBrains IntelliJ IDEA, Obsidian, Notion, Slack, Trello, Dropbox, Outlook, Microsoft Office (Word, Excel, PowerPoint, OneNote), PowerToys.
  - **Media, Social & Browsers**: Spotify, YouTube, Netflix, Twitch, VLC, OBS Studio, Discord/Vesktop, Telegram, WhatsApp, Zoom, Reddit, Pinterest, X (Twitter), Instagram, Chrome, Edge, Firefox, Brave, Opera.
  - Hardened with PID reuse checks (`create_time()`), dedicated STA COM thread for browser URLs, TTL-validated `versioned_icon_cache.json`, uncropped aspect-preserving icon rendering, and single-instance window activation.

---

## Download & Install (GitHub Releases)

Grab the files from the **[Releases](../../releases)** page (generated into `release/`):

### Option 1: Automatic Single-File Installer (Recommended)
1. Download **`SmartRPC (1.0.1).exe`** from Releases.
2. Run it — it installs automatically (no Next-Next-Next wizard, no admin prompt), adds Start Menu & Desktop shortcuts, enables Windows auto-start, and launches **SmartRPC**.
3. To uninstall later, open **Windows Settings → Apps → SmartRPC**.

### Option 2: Manual / Portable Setup
1. Download **`manual setup.zip`** from Releases.
2. Extract the entire `SmartRPC` folder anywhere (e.g., `C:\Apps\SmartRPC`).
3. Keep `SmartRPC.exe` and the `_internal` folder together and double-click **`SmartRPC.exe`**.
4. *(Optional)* Inside the app under **Settings**, click **Create Desktop & Start Menu Shortcuts** and toggle **Start automatically with Windows**.

---

## Manual Build From Source

If you want to inspect the code, run from Python, or compile `SmartRPC (1.0.0).exe` and `manual setup.zip` yourself:

### 1. Prerequisites
- **Windows 10 or Windows 11** (64-bit)
- **Python 3.10 – 3.12** ([python.org](https://www.python.org/downloads/)) — make sure **"Add Python to PATH"** is checked.
- **Inno Setup 6** *(only required to compile the single-file `SmartRPC (1.0.1).exe` installer)*:
  ```powershell
  winget install --id JRSoftware.InnoSetup --silent --accept-package-agreements --accept-source-agreements
  ```

### 2. Clone & Install Dependencies
```powershell
git clone <your-repo-url>
cd "Project Luna"

# Optional: create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install runtime and build dependencies
pip install -r requirements.txt
```

### 3. Run Directly From Source & Verify Tests
```powershell
# Launch the full desktop GUI + System Tray
python source_code.py

# Useful CLI flags
python source_code.py --minimized     # Start minimized to system tray
python source_code.py --dry-run       # Detect activity without connecting to Discord
python source_code.py --headless      # Run without GUI (console daemon mode)
python source_code.py --self-test     # Run built-in engine self-tests

# Run full automated unit + GUI test suite
python -m unittest discover -s tests -v
```

### 4. Build the Standalone `.exe` & Installer Manually

#### One-Command Full Release Build
Runs PyInstaller, packages `release\manual setup.zip`, and compiles `release\SmartRPC (1.0.1).exe`:
```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

#### Step-by-Step Manual Commands
1. **Build the standalone application bundle (`dist\SmartRPC\SmartRPC.exe`) with PyInstaller:**
   ```powershell
   python -m PyInstaller --noconfirm --clean SmartRPC.spec
   ```
   Test the compiled executable:
   ```powershell
   .\dist\SmartRPC\SmartRPC.exe --self-test
   ```
2. **Create `release\manual setup.zip` (optional portable archive):**
   ```powershell
   New-Item -ItemType Directory -Path release -Force | Out-Null
   Compress-Archive -Path dist\SmartRPC -DestinationPath "release\manual setup.zip" -Force
   ```
3. **Compile the single auto-installer (`release\SmartRPC (1.0.1).exe`) with Inno Setup 6:**
   ```powershell
   & "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" "installer\SmartRPC.iss"
   ```
   *(If Inno Setup was installed system-wide, use `"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"`.)*

---

## Project Structure

```text
├── source_code.py              # Main application entry point (GUI, headless, CLI flags)
├── smartrpc/
│   ├── __init__.py             # App constants & version metadata
│   ├── config.py               # Persistent JSON config, Sensitive Mode & whitelist rules
│   ├── core.py                 # Window/media detection, parsers, icon resolver, Discord bridges
│   ├── logging_setup.py        # Rotating file + live GUI callback logging
│   ├── paths.py                # Frozen/dev asset & %APPDATA%\SmartRPC path resolution
│   ├── startup.py              # Windows Run registry & .lnk shortcut management
│   ├── assets/
│   │   ├── smartrpc.ico        # Multi-resolution Windows app icon
│   │   └── smartrpc.png        # App icon PNG
│   └── ui/
│       ├── main_window.py      # PySide6 Dashboard, Apps, Privacy, Settings, Logs & Tray
│       ├── theme.py            # Discord-inspired dark stylesheet & animated ToggleSwitch
│       └── worker.py           # Asyncio engine QThread & single-instance window activation
├── tests/
│   └── test_app.py             # Automated unit & offscreen GUI tests
├── installer/
│   └── SmartRPC.iss            # Inno Setup 6 script -> release/SmartRPC (1.0.1).exe
├── SmartRPC.spec               # PyInstaller build specification
├── build.ps1                   # Automated release build script
├── requirements.txt            # Python dependencies
├── LICENSE                     # MIT License
└── release/                    # Gitignored output folder for GitHub Releases uploads
    ├── SmartRPC (1.0.1).exe    # Single-file automatic Windows installer (latest)
    ├── SmartRPC (1.0.0).exe    # Previous release installer (preserved)
    └── manual setup.zip        # Portable / manual extract-and-run archive
```

## User Data & Logs
Configuration, icon cache, and audit logs are stored outside the program folder in:
```text
%APPDATA%\SmartRPC\
├── rpc_config.json
├── versioned_icon_cache.json
└── rpc_audit.log
```
To run in portable mode (storing data beside `SmartRPC.exe`), create an empty `portable.flag` file in the same folder as `SmartRPC.exe`.

## License
Released under the [MIT License](LICENSE).
