#!/usr/bin/env bash
set -euo pipefail
umask 077

cd /opt/zubchek
state=/var/lib/zubchek-deploy
repo="$state/source"
mkdir -p "$state"
exec 9>"$state/lock"
flock -n 9 || exit 0

if [[ ! -d "$repo" ]]; then
    git clone --bare --single-branch --branch main https://github.com/R1zein/zubchek.git "$repo"
fi
git -C "$repo" fetch --no-tags origin refs/heads/main
commit=$(git -C "$repo" rev-parse FETCH_HEAD)
[[ ! -f "$state/deployed" || $(cat "$state/deployed") != "$commit" ]] || exit 0

stage=$(mktemp -d "$state/release.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
git -C "$repo" archive "$commit" backend frontend | tar -xf - -C "$stage"
docker run --rm -v "$stage/frontend:/src" -w /src -e CI=true \
    -e VITE_API_BASE_URL=https://api.zubchek.com -e VITE_SITE_URL=https://zubchek.com \
    node:22-bookworm-slim sh -ec 'corepack pnpm install --frozen-lockfile && corepack pnpm run build'
dist="$stage/frontend/dist"
test -s "$dist/index.html"
test -s "$dist/sitemap.xml"
chmod -R a+rX "$dist"

container=$(docker compose ps -q backend)
test -n "$container"
image=$(docker inspect -f '{{.Config.Image}}' "$container")
previous=$(docker inspect -f '{{.Image}}' "$container")
docker image tag "$previous" zubchek-backend-rollback:latest
docker build -t "$image" "$stage/backend"

if ! docker compose up -d --no-deps --no-build backend ||
   ! docker compose exec -T backend python -c '
import time, urllib.error, urllib.request
for _ in range(30):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2) as response:
            if response.status == 200:
                break
    except OSError:
        pass
    time.sleep(2)
else:
    raise SystemExit("Backend did not become ready")
'; then
    docker image tag "$previous" "$image"
    docker compose up -d --no-deps --no-build backend
    exit 1
fi

# Preserve the Caddy bind mount and publish the entry page after its assets.
cp -a "$dist/assets/." frontend-dist/assets/
find "$dist" -maxdepth 1 -type f ! -name index.html -exec cp -a -t frontend-dist -- {} +
if [[ -d "$dist/blog" ]]; then
    mkdir -p frontend-dist/blog
    cp -a "$dist/blog/." frontend-dist/blog/
fi
for directory in "$dist"/*/; do
    case "$directory" in
        "$dist/assets/"|"$dist/blog/") continue ;;
    esac
    cp -a "$directory" frontend-dist/
done
install -m 644 "$dist/index.html" frontend-dist/.index.next
mv -f frontend-dist/.index.next frontend-dist/index.html
printf '%s\n' "$commit" > "$state/deployed.next"
mv -f "$state/deployed.next" "$state/deployed"
echo "Deployed $commit"
