# Deploying PhotoHost on another machine

Step-by-step for running PhotoHost on a different system while your photo
library stays where it lives — example path: `/mnt/ZFS/downloads/photos`
on your main server.

## 1. Prerequisites on the target machine

- Linux with Docker Engine and the compose plugin (`docker compose version`)
- `git` (or download the repo as a zip)
- Access to the photo folder — pick one:
  - **Share it in place** (recommended, no duplication): mount the dataset
    from the main host at the same path, read-only is fine — PhotoHost never
    writes to the library.
  - **Copy it**: `rsync -a mainhost:/mnt/ZFS/downloads/photos/ ./library/`

Sharing in place, two easy options:

```bash
# NFS (main host exports /mnt/ZFS/downloads/photos)
sudo mount -t nfs -o ro mainhost:/mnt/ZFS/downloads/photos /mnt/ZFS/downloads/photos

# SSHFS (no server-side setup needed)
sudo sshfs -o ro mainhost:/mnt/ZFS/downloads/photos /mnt/ZFS/downloads/photos
```

## 2. Get the code

```bash
git clone https://github.com/Lyky35/PhotoHost.git
cd PhotoHost
```

## 3. Point PhotoHost at the photos

Create a `.env` file next to `docker-compose.yml`:

```dotenv
PH_LIBRARY=/mnt/ZFS/downloads/photos   # folder holding your photos/videos
PH_PORT=8000                           # host port to publish
# PH_THUMB_SIZE=420                    # thumbnail longest edge (px)
# PH_PER_PAGE=60                       # items per gallery page
```

## 4. Start it

```bash
docker compose up -d --build
```

First run:

1. Open `http://<target-ip>:8000`
2. Create your account on the setup page (password stored salted+hashed in SQLite)
3. Wait for the initial scan — the ⏳ badge in the corner disappears once the
   library is indexed. Big libraries take a while; every later scan is
   incremental.

Check on it with `docker compose ps` (healthcheck) or `docker compose logs -f`.

## 5. What lives where

| Path on target              | Contents                                              |
|-----------------------------|-------------------------------------------------------|
| `./data/`                   | SQLite DB, thumbnails, session secret — **back this up** |
| `PH_LIBRARY` (mounted ro)   | your photos/videos                                     |

Backup = copy (or snapshot) the `data/` directory. Restoring = put it back and
start the stack; the library index re-scans automatically.

## 6. Updating later

```bash
git pull
docker compose up -d --build
```

The SQLite schema migrates itself on startup; the thumbnail cache is keyed by
file mtime+size, so changed files get fresh thumbnails automatically.

## 7. Exposing it safely

PhotoHost speaks plain HTTP with cookie sessions. On a shared network put it
behind a TLS reverse proxy (caddy/nginx/traefik), or bind the port to
localhost and proxy to it:

```yaml
ports:
  - "127.0.0.1:8000:8000"
```

## Troubleshooting

- **Empty library** — verify the mount inside the container:
  `docker compose exec phothost ls /library | head`, then hit **⟳ Rescan**
  in the web UI after fixing the mount.
- **SELinux hosts (Fedora/RHEL)** — bind mounts need a relabel or the
  container can't read them: `sudo chcon -Rt container_file_t /mnt/ZFS/downloads/photos`
  (or add a `:z` label to the compose volume).
- **Port already in use** — change `PH_PORT` in `.env` and restart.
- **Scan seems stuck** — `docker compose logs -f`; ffprobe/ffmpeg errors for
  one broken file don't stop the scan.