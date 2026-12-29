# Deployment

This guide installs the platform on one server with Docker Compose. Caddy gets the TLS
certificate and is the only service with public ports.

## Requirements

- A Linux server with 4 GB of memory or more, Docker Engine and the Compose plugin.
- A DNS record that points to the server. Open ports 80 and 443.
- A Gemini API key for the embeddings, and a key for each other LLM provider in use.
  A model name `omniroute/<model>` uses the OmniRoute gateway: set `OMNIROUTE_URL` and
  `OMNIROUTE_API_KEY`. Use different models for `LLM_MODEL` and `MERGE_CONFIRM_MODEL`.
  Use a paid tier: one claim can cause about 10 LLM calls.

## Install

1. Get the code on the server.
2. Make the configuration file:

   ```bash
   cp deploy/.env.example deploy/.env
   chmod 600 deploy/.env
   ```

3. Set each value in `deploy/.env`. Make the passwords with `openssl rand -hex 32`.
4. Build and start the stack:

   ```bash
   docker compose -f deploy/compose.yml up -d --build --wait
   ```

5. Make the first owner key. The command shows the key one time only, so save it.

   ```bash
   docker compose -f deploy/compose.yml exec platform \
     python scripts/create_api_key.py --role owner --name admin
   ```

6. Do a check:

   ```bash
   curl https://$DOMAIN/ready
   curl -H "Authorization: Bearer $KEY" https://$DOMAIN/stats
   ```

The platform does not start if a password is the default or a necessary LLM key is absent.
The log gives the names of the incorrect settings.

## Access keys

Send `Authorization: Bearer <key>` with each request. `/health`, `/ready`, `/dashboard` and
the API documentation are public.

| Role | Permits |
|---|---|
| `viewer` | Read, and `POST /query` |
| `contributor` | Also submit and challenge claims |
| `admin` | Also constitutional claims, amendments, webhooks and agent identities |
| `owner` | Also API keys (`/auth/keys`) |

Give each client its own key with the lowest role that it needs. `DELETE /auth/keys/{id}`
revokes a key immediately.

There is no rate limit for each key. Each query and claim costs LLM calls, so set a budget
limit at the LLM provider, and give keys only to known clients.

## Civilization service (optional)

1. Make a platform key with the `admin` role. Set it as `PLATFORM_API_KEY`.
2. Set `CIV_API_KEY`.
3. Start the service: `docker compose -f deploy/compose.yml --profile civilization up -d --wait`

It listens on `127.0.0.1:8100` only.

## Webhooks

The URL must use `https` and have a public address. Each delivery has these headers:

- `X-RCiv-Delivery`: the delivery ID. Use it to ignore duplicates.
- `X-RCiv-Signature`: `sha256=` and the HMAC-SHA256 of the raw body with the webhook secret.

Delivery is best-effort. The platform tries 4 times, and does not send an event again after
a restart. A client that must not miss a change must also read `GET /claims`.

## Upgrade

1. Make a backup.
2. Get the new code, then run `docker compose -f deploy/compose.yml up -d --build --wait`.

The platform adds new tables and columns at the start. A running job goes back to the queue.

## Backup and restore

PostgreSQL and Neo4j must agree, so stop the platform and save both together. The Neo4j
Community edition cannot make a backup while it runs.

```bash
C="docker compose -f deploy/compose.yml"
$C stop platform neo4j
$C exec -T postgres pg_dump -U ras -Fc ras > ras.dump
$C run --rm -T --no-deps --user neo4j --entrypoint neo4j-admin neo4j \
  database dump neo4j --to-stdout > neo4j.dump
$C up -d --wait
```

To restore, stop `platform` and `neo4j`. Then load both files and start the stack again:

```bash
$C stop platform neo4j
$C exec -T postgres pg_restore -U ras -d ras --clean --if-exists < ras.dump
$C run --rm -T --no-deps --user neo4j --entrypoint neo4j-admin neo4j \
  database load neo4j --from-stdin --overwrite-destination=true < neo4j.dump
$C up -d --wait
```

If you use the civilization service, also save and restore the `rciv_civ` database.

## Operation

- **Monitor:** send a request to `/ready` each minute. It returns 503 if PostgreSQL, Neo4j
  or the worker does not operate. Also examine `jobs.failed` in `/stats`.
- **Scale:** run one platform process. Claims resolve one at a time by design.
- **Failed jobs:** a job fails after 6 attempts. Find the cause in `last_error`, then put
  the failed jobs back in the queue:

  ```sql
  SELECT id, claim_id, attempts, last_error FROM jobs WHERE status = 'failed';
  UPDATE jobs SET status = 'pending', attempts = 0, run_after = NOW() WHERE status = 'failed';
  ```
