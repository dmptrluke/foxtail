# Production Deployment

This folder contains everything needed to deploy Foxtail in production.

## Layout

```
deploy/
├── caddy/                # Shared reverse proxy (one per server)
│   ├── compose.yaml
│   └── Caddyfile         # Edit to add site blocks for each stack
├── prod/                 # Production stack
│   ├── compose.yaml
│   ├── stack.yaml
│   └── .env.example
├── staging/              # Staging stack
│   ├── compose.yaml
│   └── .env.example
├── scripts/              # Deploy scripts (called by CI)
│   ├── deploy-staging.sh
│   └── deploy-prod.sh
└── README.md
```

## Setup

1. Copy `deploy/` to `/opt/foxtail/` on your server. All paths below assume this location.

2. Set up the Caddy proxy:

```bash
cd /opt/foxtail/caddy
# Edit Caddyfile to add your domain(s)
docker compose up -d
```

For each stack (`prod/` and `staging/`), run steps 3-6:

3. Configure the environment:

```bash
cd /opt/foxtail/prod  # or /opt/foxtail/staging
cp .env.example .env
# Edit .env -- fill in required values
# For production, initialize .release.env as described under Continuous Deployment.
```

4. Generate a secret key and add it to `.env` (use a different key per stack):

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

5. Start the stack:

```bash
docker compose up -d
```

6. Run initial migrations and create a superuser:

```bash
docker compose exec app django-admin migrate
docker compose exec app django-admin createsuperuser
```

## Services

Each app stack includes:

- **app** — Gunicorn web server (internal port 8000)
- **worker** — Huey background worker
- **db** — PostgreSQL 17
- **redis** — Redis 8 (cache + job queue)

The shared Caddy proxy handles TLS and routing (ports 80, 443).

## OIDC Signing Key

Foxtail can act as an OpenID Connect identity provider, which requires an RSA signing key. Generate one with:

```bash
openssl genrsa 2048 | openssl pkcs8 -topk8 -nocrypt
```

Add the output to your `.env` file as `OIDC_RSA_PRIVATE_KEY`, wrapped in quotes with `\n` for newlines:

```
OIDC_RSA_PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\nMIIEvQIBADA...\n-----END PRIVATE KEY-----"
```

## TLS / Caddy

Caddy automatically obtains TLS certificates via Let's Encrypt. Make sure ports 80 and 443 are open and DNS points to your server before starting.

If you need to use the Cloudflare DNS challenge (e.g. the server isn't publicly reachable on port 80), you'll need to build a custom Caddy image with the `caddy-dns/cloudflare` plugin — see the [caddy-dns/cloudflare](https://github.com/caddy-dns/cloudflare) docs.

## Continuous Deployment

Pushes to `master` publish `latest` and deploy staging. For production, push a
signed annotated version tag such as `v1.2.3`. The signature authorizes the
release. The build checks the signer, signed tag name and commit before login,
publishes the versioned image, attests it, then promotes that digest to `stable`.
Production runs are serialized. Sentry follows each successful deployment.

### One-time release setup

- Set Actions repository variables `RELEASE_PUBLIC_KEY` (ASCII-armored public
  key from `gpg --armor --export FINGERPRINT`) and `RELEASE_FINGERPRINT`
  (full uppercase primary fingerprint without spaces). Keep the private key
  offline from CI. Update the public key when subkeys change or are revoked.
- Protect release tags and workflow edits. The server trusts this workflow's
  hosted tag builds. A writer to the registry can still replay a previously
  attested release. Keep the production environment restricted to release tags.
  Required reviewers, if configured, add a separate gate after promotion.
- Install the production script, `compose.yaml` and `stack.yaml` together.
  In `/opt/foxtail/prod`, create a root-owned `.release.env` (mode 600)
  containing `IMAGE_DIGEST=sha256:...` with the known-good manifest digest.
  For a new installation, create an empty `.release.env` and run the deploy
  script once before normal startup. Keep IMAGE_DIGEST out of `.env` and
  the shell environment. Compose loads both files via `include`. Check
  `docker compose config --images` before restarting. Boot jobs should use
  `docker compose up -d` and never invoke the deployment script.
- The deployment account needs Buildx, Compose with `include` and `--wait`, flock and a
  recent GitHub CLI with attestation verification.
  The production step passes its short-lived, read-only attestation token as
  `GH_TOKEN`. No persistent GitHub CLI login is needed. Keep scripts,
  configuration and parent directories outside runner write access. Use
  `visudo` to allow this variable for the deployment command only, replacing
  `runner` with the actual runner user. Avoid SETENV and Docker access.

  ```sudoers
  Defaults!/opt/foxtail/scripts/deploy-prod.sh env_keep += "GH_TOKEN"
  runner ALL=(root) NOPASSWD: /opt/foxtail/scripts/deploy-prod.sh ""
  ```

The production script resolves `stable` once, verifies the digest, then uses it
for migrations, app and worker. Only after health checks pass does it replace
the saved digest. Failure preserves the previous pin. It does not undo
migrations or replace containers already started. Check database compatibility
before recreating services from an older pin.
