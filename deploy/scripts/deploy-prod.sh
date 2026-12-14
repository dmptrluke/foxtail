#!/bin/bash
set -euo pipefail

[[ $# -eq 0 ]] || exit 2
cd /opt/foxtail/prod
exec 9>.deploy.lock
flock -n 9

image=ghcr.io/dmptrluke/foxtail
digest=sha256:$(docker buildx imagetools inspect "$image:stable" --raw | sha256sum | cut -d ' ' -f1)
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || exit 1
gh attestation verify "oci://$image@$digest" -R dmptrluke/foxtail \
    --deny-self-hosted-runners \
    --cert-identity-regex '^https://github\.com/dmptrluke/foxtail/\.github/workflows/build\.yml@refs/tags/v[^/]+$'

# All Compose commands inherit the same pin for the whole deployment.
export IMAGE_DIGEST="$digest"
docker compose pull app worker
docker compose run --rm app django-admin migrate --noinput

docker compose up -d --remove-orphans --wait --wait-timeout 180

# Persist only the last healthy deployment, separately from application secrets.
tmp=$(mktemp .release.env.XXXXXX)
trap 'rm -f "$tmp"' EXIT
printf 'IMAGE_DIGEST=%s\n' "$digest" > "$tmp"
mv -f "$tmp" .release.env
trap - EXIT

# Warm up the app so the first real visitor doesn't eat cold-start latency
# (template compilation, cotton component loading, DB connection pool)
echo "Warming up..."
for path in / /groups/ /events/; do
    docker compose exec -T app python -c \
        "import urllib.request; urllib.request.urlopen('http://localhost:8000${path}')" 2>/dev/null || true
done

docker image prune -f --filter "label=org.opencontainers.image.source=https://github.com/dmptrluke/foxtail"
