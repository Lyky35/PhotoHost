# Deploying PhotoHost on another machine

Step-by-step for running PhotoHost on a different system. Example library
path: `/mnt/ZFS/downloads/photos` on your main server.

The fastest route: pull the prebuilt image from the GitHub Container
Registry — no clone, no build:

```bash
mkdir -p data
docker run -d \
  --name phothost \
  --restart unless-stopped \
  -p 8000:8000 \
  -v "$PWD/data:/data" \
  -v /mnt/ZFS/downloads/photos:/library:ro \
  ghcr.io/lyky35/photohost:latest
```

Everything below explains the pieces, plus how to build from source instead.

## 1. Prerequisites on the target machine

- Linux with Docker Engine (`docker version`)
- Access to the photo folder — pick one:
  - **Share it in place** (recommended, no duplication): mount the dataset
    from the main host at the same path. Read-only is fine — PhotoHost never
    writes to the library.
  - **Copy it**: `rsync -a mainhost:/mnt/ZFS/downloads/photos/ ~/photos/`

Sharing in place, two easy options:

```bash
# NFS (main host exports /mnt/ZFS/downloads/photos)
sudo mount -t nfs -o ro mainhost:/mnt/ZFS/downloads/photos /mnt/ZFS/downloads/photos

# SSHFS (no server-side setup needed)
sudo sshfs -o ro mainhost:/mnt/ZFS/downloads/photos /mnt/ZFS/downloads/photos
```

## 2. Run it

```bash
mkdir -p data
docker run -d \
  --name phothost \
  --restart unless-stopped \
  -p 8000:8000 \
  -v "$PWD/data:/data" \
  -v /mnt/ZFS/downloads/photos:/library:ro \
  ghcr.io/lyky35/photohost:latest
```

What the flags mean:

| Flag | Purpose |
|------|---------|
| `-p 8000:8000` | publish on host port 8000 (change the **left** side if taken, e.g. `-p 9000:8000`) |
| `-v "$PWD/data:/data"` | SQLite DB, thumbnails, session secret — keep this dir, it's your state |
| `-v /mnt/ZFS/...:/library:ro` | your photos/videos, mounted read-only |
| `--restart unless-stopped` | come back after reboots |

The image bakes in sensible defaults (`PH_DATADIR=/data`, `PH_LIBRARY=/library`,
`PH_PORT=8000`), so no `-e` flags are needed. Override only if you want, e.g.
`-e PH_THUMB_SIZE=640 -e PH_PER_PAGE=100`.

First run:

1. Open `http://<target-ip>:8000`
2. Create your account on the setup page (password stored salted+hashed in SQLite)
3. Wait for the initial scan — the ⏳ badge in the corner disappears once the
   library is indexed. Big libraries take a while; later scans are incremental.

## 3. Day-2 operations

```bash
docker logs -f phothost                      # watch scanning / errors
docker restart phothost                     # after config/mount changes
docker stop phothost && docker rm phothost  # remove (data/ stays on disk)
```

**Update to a new version:**

```bash
docker pull ghcr.io/lyky35/photohost:latest
docker stop phothost && docker rm phothost
docker run -d --name phothost --restart unless-stopped \
  -p 8000:8000 -v "$PWD/data:/data" \
  -v /mnt/ZFS/downloads/photos:/library:ro \
  ghcr.io/lyky35/photohost:latest
```

The SQLite schema migrates itself on startup; the thumbnail cache is keyed by
file mtime+size, so changed files get fresh thumbnails automatically.

**Backup** = copy (or snapshot) the `data/` directory. Restore = put it back
and start the container; the library index re-scans automatically.

## 4. Exposing it safely

PhotoHost speaks plain HTTP with cookie sessions. On a shared network put it
behind a TLS reverse proxy (caddy/nginx/traefik), or bind to localhost and
proxy: `-p 127.0.0.1:8000:8000`.

## Security

- **Login** — PBKDF2-SHA256 (200k iterations) with constant-time compare, and
  per-IP throttling: 8 failures in 10 minutes trigger a 10-minute lockout.
  The first `X-Forwarded-For` hop is used, so it works behind Cloudflare/nginx.
- **Session cookie** — `HttpOnly`, `SameSite=Lax` and `Secure` by default.
  For plain-HTTP LAN testing set `PH_INSECURE_COOKIES=1` to drop `Secure`.
- **Headers** — every response carries `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, a strict
  `Content-Security-Policy`, and `Strict-Transport-Security` whenever the
  request arrives over HTTPS or `X-Forwarded-Proto: https`.
- **CSRF** — state-changing POSTs (rescan) carry a per-session token.
- **`<data>/flogin.log`** — append-only plain-text log of failed/throttled
  logins (client IP, username **and the attempted password in clear text**,
  by owner request) plus 500/scan errors. Created mode `0600`; anyone who
  can read it can read every credential ever mistyped — keep the data
  directory locked down and scrub or protect backups of it.
- Terminate TLS at a reverse proxy (Cloudflare, Caddy, nginx…) and publish
  only the proxy; keep the container itself on a private network.

## Troubleshooting

- **Empty library** — verify the mount inside the container:
  `docker exec phothost ls /library | head`, then hit **⟳ Rescan** in the web
  UI after fixing the mount.
- **SELinux hosts (Fedora/RHEL)** — bind mounts need a relabel or the
  container can't read them:
  `sudo chcon -Rt container_file_t /mnt/ZFS/downloads/photos`
  (or add `:z` to the volume: `-v /mnt/ZFS/downloads/photos:/library:ro,z`).
- **Port already in use** — change the host side of `-p`.
- **Scan seems stuck** — `docker logs -f phothost`; a broken file makes
  ffprobe complain but never stops the scan.

## Build from source instead?

```bash
git clone https://github.com/Lyky35/PhotoHost.git
cd PhotoHost
docker build -t phothost .
docker run -d --name phothost --restart unless-stopped \
  -p 8000:8000 -v "$PWD/data:/data" \
  -v /mnt/ZFS/downloads/photos:/library:ro phothost
```

The repo also ships a `docker-compose.yml` that does the same thing with
`docker compose up -d --build` (library path via a `.env` with `PH_LIBRARY=`).
Every push to `main` and every `v*` tag rebuilds and republishes
`ghcr.io/lyky35/photohost` automatically via GitHub Actions.