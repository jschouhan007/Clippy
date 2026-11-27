# ClipForge AI Desktop App (`apps/desktop`)

Zero-cost standalone Electron wrapper around the local FastAPI engine and Next.js Creator Studio.

## Features
- Automatically spawns the local Python FastAPI engine (`127.0.0.1:8000`) and Next.js UI (`127.0.0.1:3000`) on launch and cleans up worker processes on exit.
- Native OS file picker (`window.clipforgeDesktop.openVideoDialog()`) and Reveal-in-Explorer (`revealInFolder`).
- System tray integration for long batch renders.

## Running in Desktop Mode

1. Build the Next.js frontend first:
   ```powershell
   cd "..\..\apps\web"
   pnpm run build
   ```
2. Install Electron dev dependencies and launch:
   ```powershell
   cd "..\desktop"
   pnpm install
   pnpm start
   ```
3. Or attach to already running dev servers:
   ```powershell
   $env:CLIPFORGE_EXTERNAL_SERVERS = "1"
   pnpm start
   ```
