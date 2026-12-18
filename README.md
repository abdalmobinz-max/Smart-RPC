<div align="center">

# SmartRPC — Project Luna (`v2.0.0`)

**Intelligent, Privacy-First Discord Rich Presence, Browser Favicon + Video Bridge & [Habitly Pro](https://github.com/abdalmobinz-max/Habitly) Telemetry Manager for Windows 10 & 11**

[![Habitly Pro](https://img.shields.io/badge/Companion-Habitly%20Pro%20v1.2.0-173e2f?style=for-the-badge)](https://github.com/abdalmobinz-max/Habitly)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?style=for-the-badge&logo=windows)
![Version](https://img.shields.io/badge/Release-v2.0.0-5865F2?style=for-the-badge)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-PySide6%20(Qt6)-41CD52?style=for-the-badge&logo=qt&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-5865F2?style=for-the-badge)

Automatic Discord Rich Presence and whole-day [**Habitly Pro**](https://abdalmobinz-max.github.io/Habitly/) Cloud Firestore telemetry that detects your active apps, IDE files, Blender scenes, games, YouTube videos, Claude sessions, and playing media (Spotify / Mood Player) — complete with a Discord-styled desktop dashboard, System Tray controls, single-instance lock, `+1` game activity stacking, and **Sensitive Mode** protection.

</div>

---

## Key Features

- **Real-Time Browser Favicon + Video Thumbnail Bridge (`v2.0.0`)**:
  - Lightweight **Manifest V3 browser extension** (`smart_rpc_extension/`) for Brave/Chrome/Edge with `all_frames: true` + `chrome.alarms` active-tab keepalive, streaming tab titles, domains, PNG `<link>` icons, video thumbnails (`navigator.mediaSession.metadata.artwork`, `<video>.poster`, YouTube `hqdefault.jpg`, `og:image`, `twitter:image`, JSON-LD), and live `<video>` playback progress (`is_playing`, `currentTime`, `duration`) to SmartRPC's non-blocking local HTTP server (`127.0.0.1:6465`).
  - Preserves curated high-res PNG icons (`selfh.st/icons`) for known web apps, validates external thumbnail/icon URLs (`HTTP 200`, raster `image/*`, `<= 256` chars) with clean fallbacks (no `?` placeholders), recovers tab metadata across subframes via an in-memory title cache, and yields cleanly to Discord's native integrations (Spotify, Crunchyroll, Plex, Netflix, games).
- **Habitly Pro `v1.2.0` Side-by-Side Synergy**:
  - Habitly Pro `v1.2.0` automatically yields its embedded Discord IPC whenever standalone `SmartRPC v2.0.0` is active (preventing duplicate `Playing Brave` + `Watching <Site>` cards) while continuing Habitly habit tracking, cloud sync, and telemetry ingestion seamlessly.
- **Shared Ecosystem Google Sign-In (`v1.3.0+`)**:
  - Click **`Continue with Google`** directly inside **SmartRPC** (or inside **Habitly Pro**) — zero Firebase UID copy-pasting and zero `habitly-service-account.json` required.
  - Both apps share `%APPDATA%\HabitlyEcosystem\session.json`, automatically linking or signing out in sync within seconds.
- **Decoupled Dual-Toggle Architecture**:
  - **`Show Activity on Discord` (`discord_rpc_enabled`)**: Controls Discord Rich Presence (`SET_ACTIVITY` via Vesktop Vencord CDP or Named Pipe IPC). Turning it off clears Discord presence immediately while keeping the background window/process detector running.
  - **`Sync Telemetry to Habitly` (`habitly_telemetry_enabled`)**: Persists **whole-day cumulative screen time** (`gaming`, `focus`, `other`, per-app breakdowns, `appCategories`, and timestamped session `logs` in `%APPDATA%\SmartRPC\telemetry_history.json`) so totals never reset on sync flushes. Sends an immediate `"online"` startup heartbeat (`Live • Connected` within ~2s) and atomically flushes `Increment` updates every **30 seconds** and on clean exit (`atexit` / signal / tray Quit) to Firestore `users/{uid}/telemetry/{YYYY-MM-DD}`.
  - **`Two-Way Remote Toggle Sync` (`sync_remote_setting`)**: Mirrors `users/{uid}.settings.rpcSyncEnabled` between [Habitly Pro](https://github.com/abdalmobinz-max/Habitly) and SmartRPC.
- **In-Place Upgrades & Single-Instance Mutex**:
  - Uses `Global\SmartRPC_SingleInstance_Mutex` to stop older running `SmartRPC.exe` instances cleanly before claiming the Discord IPC pipe.
  - Installing `SmartRPC-v2.0.0-Setup.exe` (or running `SmartRPC-v2.0.0.exe --install`) upgrades previous installs **in-place** under `%LocalAppData%\Programs\SmartRPC\`, preserves `%APPDATA%\SmartRPC\` configuration, bundles `smart_rpc_extension\`, and updates Windows Startup shortcuts.
- **Live Discord Rich Presence Preview**: Real-time preview card in the dashboard showing exactly what Discord displays (app artwork, language sub-icons, verb, details, state, and ticking elapsed timer).
- **Dual-Bridge Transport + `+1` Activity Stacking**:
  - Connects seamlessly to **Vesktop + Vencord** via Chrome DevTools Protocol (`port 9222`) or directly to **Discord Desktop** via Win32 Named Pipes (`discord-ipc-1..9` before `0`).
  - Automatically switches activity verbs (`Watching` / `Listening` / `Competing`) when native games (Minecraft, RDR2, Valorant, CS2, etc.) are running so your workspace stacks cleanly alongside your game.
- **Sensitive Mode (ON by Default)**:
  - Filters window titles and browser URLs against an editable explicit/private keyword blacklist (`incognito`, `bank`, `password`, `nsfw`, etc.).
  - Shows a **GUI notification banner** (and System Tray toast when minimized) whenever a task is blocked, with a **one-click `Allow This Task (Un-explicit)`** button and whitelist manager.
- **Apps & Visibility Manager & Smart Parsers (40+ Apps)**:
  - **AI & Creativity**: Midjourney, Claude (Desktop/CLI/Web), ChatGPT, Microsoft Copilot, Runway, Blender, Adobe Photoshop, Adobe Premiere Pro, Adobe Lightroom, DaVinci Resolve, Adobe Acrobat, Fusion 360, Figma.
  - **Dev & Productivity**: VS Code, Antigravity IDE, JetBrains IntelliJ IDEA, Obsidian, Notion, Slack, Trello, Dropbox, Outlook, Microsoft Office, PowerToys, Habitly Pro.
  - **Media, Social & Browsers**: Spotify, Mood Player, YouTube, Netflix, Twitch, VLC, OBS Studio, Discord/Vesktop, Telegram, WhatsApp, Zoom, Reddit, Pinterest, X (Twitter), Instagram, Chrome, Edge, Firefox, Brave, Opera.

---

## Download & Setup (`release/v2.0.0/`)

### Option 1: Windows Setup Installer (`SmartRPC-v2.0.0-Setup.exe`) *(Recommended)*
1. Download and run **`SmartRPC-v2.0.0-Setup.exe`** from the [Releases page](https://github.com/abdalmobinz-max/Smart-RPC/releases).
2. Automatically closes any older running `SmartRPC` process, upgrades `%LocalAppData%\Programs\SmartRPC\` **in-place**, and bundles `smart_rpc_extension/` beside `SmartRPC.exe`.
3. Click **`Install Browser Extension`** right inside SmartRPC's Dashboard to copy the extension path and open `brave://extensions`, then toggle Developer Mode ON and click **Load unpacked** -> paste path.
4. Click **`Continue with Google`** inside SmartRPC (or sign into Habitly Pro Desktop) — both apps automatically link and start streaming live telemetry.

### Option 2: Portable Executable (`SmartRPC-v2.0.0.exe`)
1. Download **`SmartRPC-v2.0.0.exe`** from the [Releases page](https://github.com/abdalmobinz-max/Smart-RPC/releases).
2. Double-click **`SmartRPC-v2.0.0.exe`** and click **`Install Browser Extension`** / **`Continue with Google`**.

### Option 3: Build From Source (`SmartRPC-v2.0.0-source.zip`)
1. Extract **`SmartRPC-v2.0.0-source.zip`** (or clone `https://github.com/abdalmobinz-max/Smart-RPC.git`).
2. Install Python 3.10–3.12 dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Run directly from source:
   ```powershell
   python source_code.py                 # Full GUI + System Tray
   python source_code.py --minimized     # Start minimized to system tray
   python source_code.py --dry-run       # Detect activity without connecting to Discord
   python source_code.py --headless      # Console mode (d/h/r/f/s/q runtime commands)
   python source_code.py --self-test     # Run built-in engine self-tests
   ```
4. Rebuild `release/v2.0.0/SmartRPC-v2.0.0.exe`, `SmartRPC-v2.0.0-source.zip`, and `SmartRPC-v2.0.0-Setup.exe`:
   ```powershell
   powershell -ExecutionPolicy Bypass -File build.ps1
   ```

---

## Loading the Browser Extension (`smart_rpc_extension/`) in Brave / Chrome

1. Ensure SmartRPC `v2.0.0` is running (the local HTTP bridge listens on `http://127.0.0.1:6465`).
2. Click **`Install Browser Extension`** in SmartRPC's Dashboard (copies the bundled `smart_rpc_extension/` path and opens `brave://extensions` / `chrome://extensions`), or click **`Open Extension Folder`** to drag-and-drop.
3. Toggle **Developer mode** **ON** (top-right corner).
4. Click **Load unpacked** (top-left) and paste the copied path.
5. Browse or play videos (including iframe embeds) — updates stream via `background.js` -> `http://127.0.0.1:6465/browser-update` cleanly with website PNG favicons and video thumbnails.

---

## `rpc_config.json` Schema Reference

See [`rpc_config.example.json`](rpc_config.example.json) for a starter template:

```json
{
  "discord_rpc_enabled": true,
  "habitly_telemetry_enabled": true,
  "sync_remote_setting": true,
  "habitly_uid": "YOUR_HABITLY_FIREBASE_UID",
  "habitly_service_account_path": "habitly-service-account.json",
  "habitly_flush_interval": 30.0,
  "habitly_sync_poll_interval": 30.0,
  "start_with_windows": true,
  "start_minimized": true,
  "minimize_to_tray": true,
  "sensitive_mode": true,
  "show_blocked_notifications": true,
  "enable_vencord": true,
  "vencord_port": 9222,
  "poll_interval": 1.5,
  "heartbeat_interval": 30.0
}
```

---

## Habitly Pro Integration & Firestore Rules

SmartRPC writes atomic `Increment` telemetry updates (`gamingMinutes`, `focusMinutes`, `otherMinutes`, `apps`, `appCategories`, `logs`) directly to `users/{userId}/telemetry/{YYYY-MM-DD}` and reads `users/{userId}.settings.rpcSyncEnabled`.

Use the full production [`firestore.rules`](https://github.com/abdalmobinz-max/Habitly/blob/main/firestore.rules) from the **Habitly Pro** repository (`users/{userId}`, `telemetry/{date}`, and immutable `dayLocks/{date}`):

```text
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /users/{userId} {
      allow read: if request.auth != null && request.auth.uid == userId;
      allow create, update: if request.auth != null && request.auth.uid == userId;

      match /telemetry/{date} {
        allow read, create, update: if request.auth != null && request.auth.uid == userId;
      }

      match /dayLocks/{date} {
        allow read, create: if request.auth != null && request.auth.uid == userId;
        allow update, delete: if false;
      }
    }
  }
}
```

---

## Project Structure

```text
├── source_code.py                       # Entry point (single-instance mutex, GUI, CLI flags)
├── smartrpc/
│   ├── __init__.py                      # App metadata (VERSION = "2.0.0")
│   ├── browser_bridge.py                # Local HTTP server (127.0.0.1:6465) + PNG favicon/video formatter
│   ├── config.py                        # External rpc_config.json loader & toggles
│   ├── core.py                          # ActivityDetector, IPC/CDP bridges & PresenceManager
│   ├── habitly_auth.py                  # Shared Habitly Ecosystem Google OAuth + token refresh
│   ├── habitly_bridge.py                # Whole-day telemetry accumulator + Firestore REST/SDK bridge
│   ├── logging_setup.py                 # Rotating audit logger
│   ├── paths.py                         # Frozen/source asset, extension dir & AppData resolution
│   ├── startup.py                       # Windows Run registry, in-place installer & shortcuts
│   ├── assets/                          # SmartRPC blue lightning-bolt icon (.ico/.png)
│   └── ui/                              # PySide6 Dashboard, Apps, Privacy, Settings & Tray
├── smart_rpc_extension/                 # Manifest V3 browser extension (Brave/Chrome/Edge)
├── tests/                               # Unit & offscreen GUI tests (browser bridge, habitly, core)
├── installer/SmartRPC.iss               # Inno Setup 6 in-place installer script (v2.0.0)
├── SmartRPC.spec                        # PyInstaller spec -> SmartRPC-v2.0.0.exe
├── build.ps1                            # Builds release/v2.0.0/ exe, Setup exe & source zip
├── rpc_config.example.json              # Sample configuration
├── habitly-service-account.example.json # Optional headless service account template
└── release/v2.0.0/                      # SmartRPC-v2.0.0-Setup.exe, exe, source.zip & RELEASE_NOTES.md
```

## License
Released under the [MIT License](LICENSE).
