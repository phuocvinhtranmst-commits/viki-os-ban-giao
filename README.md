# VIKI (by King AI)

**VIKI** is a self-hosted AI workforce and Second Brain workspace built by **King AI**, isolated by default on port **`7778`** (`http://127.0.0.1:7778`) so it never collides with Viki OS on port `7777`.

---

## ⚡ Quickstart (Windows)

1. **First-time setup** (creates `.venv`, installs dependencies, frees port `7778`, and starts the server):
   ```bat
   setup.bat
   ```
2. **Open VIKI like a desktop app** (starts server silently in the background if needed and opens the app window):
   ```bat
   Viki.bat
   ```
   Or open directly in your browser at: **http://127.0.0.1:7778**

### Launcher & Control Scripts

| Script | Purpose |
|---|---|
| `Viki.bat` | Starts VIKI in the background (if not already running) and opens the dashboard window on port `7778` |
| `open-viki.vbs` | Windowless shortcut launcher (opens dashboard or starts `start-viki.vbs /open`) |
| `start-viki.bat` | Starts VIKI silently in the background via `start-viki.vbs` |
| `start-viki.vbs` | Stops only this workspace's local server, rotates logs (`server\javis.log`), and starts `.venv\Scripts\python.exe server\main.py` on port `7778` |
| `stop-viki.bat` | Safely stops VIKI via `stop-viki.ps1` |
| `stop-viki.ps1` | Non-destructive stop script scoped strictly to this directory (`$PSScriptRoot`) and `$env:JAVIS_PORT` (default `7778`) — never touches port `7777` |

### Port Isolation

- Default port: **`7778`** (`JAVIS_PORT=7778` when unset).
- Override port by setting `JAVIS_PORT` in `.env` or your environment before launching.
- CLI local launch (`up --port`) also defaults to port `7778`.

---

## 📄 License & Attribution

VIKI is licensed under the **MIT License**:

- `Copyright (c) 2026 King AI (Viki modifications and branding)`
- `Original work Copyright (c) 2026 Nguyễn Minh Quý (blogminhquy)`

See [LICENSE](LICENSE) for the full MIT License text and [NOTICE](NOTICE) for attribution details.
