# ClipCat AI — Web Deployment Guides

---

## Option A: 100% Free, Zero Credit Card (Vercel + Render Free)

Deploy straight from `https://github.com/jschouhan007/Clippy` without any credit card:

### 1. Deploy Backend on Render Free (`render.yaml`)
1. Sign into https://render.com with **GitHub** (no credit card).
2. Click **New → Blueprint** → select `jschouhan007/Clippy`.
3. Render reads [`render.yaml`](./render.yaml) automatically (`clipcat-api`, Docker, Free plan, `tiny` Whisper tuned for 512 MB RAM).
4. Enter:
   - `VIRALCUT_ADMIN_PASSWORD`: your chosen Admin password
   - `VIRALCUT_PUBLIC_APP_URL`: temporarily put `https://clipcat-web.vercel.app` (we'll update this with your exact Vercel URL right after step 2).
5. Click **Apply** and wait for the Docker build to go **Live** (~5–8 min), then copy your Render URL (e.g. `https://clipcat-api.onrender.com`).

### 2. Deploy Frontend on Vercel Hobby (Free)
1. Sign into https://vercel.com with **GitHub** (no credit card).
2. Click **Add New → Project** → import `jschouhan007/Clippy`.
3. Set **Root Directory** to **`apps/web`**.
4. Add Environment Variables:
   - `NEXT_PUBLIC_API_BASE_URL` = `https://<your-render-service>.onrender.com` *(direct upload/streaming avoids Vercel's 4.5 MB proxy payload cap)*
   - `VIRALCUT_LOCAL_ONLY` = `true`
5. Click **Deploy** and copy your live URL (e.g. `https://clipcat-xyz.vercel.app`).

### 3. Link CORS & Cookies on Render
In Render → **`clipcat-api` → Environment**, set `VIRALCUT_PUBLIC_APP_URL` to your exact Vercel URL (`https://clipcat-xyz.vercel.app`, no trailing slash) and save.

> **Free Tier Notes:** Render Free provides **512 MB RAM**, sleeps after **15 minutes** of inactivity (30–60s cold wake-up), and uses ephemeral container storage (projects/accounts reset on sleep unless paired with an external Postgres DB). Keep videos lightweight or import short clips on 512 MB RAM.

---

## Option B: Full-Stack Docker Compose (Any VPS / Local Server)

ClipCat AI also includes a self-contained 3-container Docker stack (`nginx` + `web` + `backend`) with persistent SQLite & media storage (`clipcat_data`) and built-in FFmpeg, OpenCV, and `faster-whisper`.

### 1. Configure Production Environment
```bash
git clone https://github.com/jschouhan007/Clippy.git
cd Clippy
cp .env.production.example .env
```

Edit `.env` and set real production secrets:
1. `VIRALCUT_PUBLIC_APP_URL=https://your-domain.com`
2. `VIRALCUT_SESSION_SECRET=$(openssl rand -hex 32)`
3. `VIRALCUT_ADMIN_PASSWORD=<strong-password>`
4. `VIRALCUT_COOKIE_SECURE=true` (keep `false` only if serving plain HTTP `http://<server-ip>`)

### 2. Build & Launch Production Stack
```bash
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1/api/v1/health
```
