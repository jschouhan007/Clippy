# ClipCat AI — Production Web Deployment Guide

ClipCat AI runs as a self-contained 3-container Docker stack (`nginx` + `web` + `backend`) with persistent SQLite & media storage (`clipcat_data`) and built-in FFmpeg, OpenCV, and `faster-whisper`.

## 1. Prerequisites on Server (Ubuntu / Debian / Cloud VM)
- Docker Engine & Docker Compose plugin (`docker compose version`)
- Domain pointed to your server (recommended with HTTPS via Cloudflare Proxy, Caddy, or Certbot/Nginx)
- Minimum recommended VM: 4 vCPU, 8 GB RAM, 40+ GB SSD (CPU-only Whisper + FFmpeg encoding runs cleanly with zero paid GPU required)

## 2. Configure Production Environment
```bash
git clone https://github.com/jschouhan007/Clippy.git
cd Clippy
cp .env.production.example .env
```

Edit `.env` and set real production secrets:
1. `VIRALCUT_PUBLIC_APP_URL=https://your-domain.com`
2. `VIRALCUT_SESSION_SECRET=$(openssl rand -hex 32)`
3. `VIRALCUT_ADMIN_PASSWORD=<strong-password>`
4. `VIRALCUT_COOKIE_SECURE=true` (keep `false` only if testing plain HTTP `http://<server-ip>`)

## 3. Build & Launch Production Stack
```bash
docker compose up -d --build
```

Verify all services are healthy:
```bash
docker compose ps
curl -fsS http://127.0.0.1/api/v1/health
```

## 4. Putting HTTPS in Front of Nginx (Recommended)
- **Cloudflare**: Point your domain's `A` record to the server IP with Orange Cloud Proxy enabled (`SSL/TLS mode = Flexible` or `Full` with origin cert), keeping `CLIPCAT_HTTP_PORT=80`.
- **Caddy on Host**: Proxy `your-domain.com` → `reverse_proxy 127.0.0.1:8080` after setting `CLIPCAT_HTTP_PORT=8080` in `.env` for automatic Let's Encrypt TLS certificates.

## 5. Updating & Backups
- Update deployment:
  ```bash
  git pull origin main
  docker compose up -d --build
  ```
- Backup persistent DB & media volume (`clipcat_data` mounted at `/data`):
  ```bash
  docker compose exec backend cp /data/app/viralcut.db /data/app/viralcut.db.bak
  ```
