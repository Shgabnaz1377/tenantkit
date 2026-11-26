# tenantkit

[![CI](https://github.com/Shgabnaz1377/tenantkit/actions/workflows/ci.yml/badge.svg)](https://github.com/Shgabnaz1377/tenantkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A multi-tenant SaaS starter with Django REST Framework, Celery and Vue 3.

It covers the parts every B2B SaaS app has to get right from the start:

- **Tenant resolution** from the subdomain (`acme.example.com`) or an `X-Tenant` header.
- **Tenant-scoped data** that *fails closed*: a scoped query that runs without an
  active tenant raises an error. It never returns every tenant's rows.
- **SSO-style JWT auth**: one sign-in covers every tenant the user belongs to. Each
  access token is minted for exactly one tenant and carries a `tenant` claim.
- **Per-tenant theming** (colours, logo, font) served by an API and applied at runtime
  through CSS variables.
- **Background work** with Celery and Redis: tenant onboarding and a periodic cleanup
  job.

## Contents

- [Architecture](#architecture)
- [Quickstart](#quickstart)
- [Design decisions](#design-decisions)
- [API overview](#api-overview)
- [Project layout](#project-layout)
- [Testing](#testing)
- [Extending it](#extending-it)

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        SPA["Vue 3 SPA<br/>login · tenant switcher<br/>runtime theme (CSS vars)"]
    end

    SPA -- "/api/* + Bearer JWT + X-Tenant" --> NGINX["nginx<br/>(static SPA, proxy)"]
    NGINX --> MW

    subgraph Django["Django + DRF (gunicorn)"]
        MW["TenantMiddleware<br/>subdomain / X-Tenant → request.tenant"]
        AUTH["TenantJWTAuthentication<br/>tenant claim == request tenant?<br/>membership still active?"]
        VIEWS["Views<br/>TenantScopedViewMixin activates tenant"]
        ORM["TenantScopedManager<br/>WHERE tenant_id = current"]
        MW --> AUTH --> VIEWS --> ORM
    end

    ORM --> PG[("PostgreSQL<br/>shared schema, tenant_id FK")]
    VIEWS -- "on_commit: onboard_tenant.delay()" --> REDIS[("Redis<br/>broker")]
    REDIS --> WORKER["Celery worker<br/>onboard_tenant<br/>archive_stale_projects"]
    BEAT["Celery beat"] -- "daily 03:00" --> REDIS
    WORKER --> PG
```

What happens on a request to `GET /api/projects/`:

1. **`TenantMiddleware`** reads the subdomain and the `X-Tenant` header. If both are
   present and disagree, it returns 400. An unknown or inactive tenant gets 404.
   Otherwise it sets `request.tenant`, which may still be `None`.
2. **`TenantJWTAuthentication`** validates the access token. The token's `tenant` claim
   must match `request.tenant` when one was resolved. If none was, the claim decides.
   The user's membership is re-checked against the database, so removing someone from a
   tenant takes effect on their next request, not when their token expires.
3. **`TenantScopedViewMixin`** puts the tenant into a `ContextVar` for the rest of the
   request and resets it in `finalize_response`, which DRF calls on every path,
   including errors.
4. **`Project.objects`** adds `WHERE tenant_id = <current>` to every query. Writes take
   their tenant from the same context, and the request body cannot set it.

## Quickstart

### With Docker

```bash
cp .env.example .env        # or: make env
docker compose up --build -d
docker compose exec backend python manage.py seed_demo   # or: make seed
```

Open <http://localhost:8080> and sign in as `alice` / `tenantkit-demo`. Alice belongs to
two tenants (owner of **acme**, member of **globex**). `bob` belongs only to **globex**.
Use the tenant switcher in the top bar: the projects list and the whole colour scheme
change, and you are never asked for the password again.

Subdomain mode: <http://acme.localhost:8080> shows the Acme-branded login page before
anyone signs in. Most browsers resolve `*.localhost` to 127.0.0.1 without any setup.

Services: `postgres`, `redis`, `backend` (gunicorn, :8000), `worker` (Celery), `beat`
(Celery beat), and `frontend` (nginx serving the built SPA and proxying `/api`, :8080).

### Without Docker

You need Python 3.12 and Node 20 or newer. Without `DATABASE_URL` the backend uses
SQLite, and with `CELERY_TASK_ALWAYS_EAGER=1` tasks run inline, so you don't need Redis.

```bash
# backend
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
export DJANGO_DEBUG=1 CELERY_TASK_ALWAYS_EAGER=1
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api to :8000
```

`make help` lists shortcuts for all of the above (`make install`, `make seed-local`,
`make dev-backend`, `make dev-frontend`, `make test`, `make lint`).

## Design decisions

### Shared schema with a `tenant` foreign key

Every tenant-owned table has a `tenant_id` column, and all tenants share one schema.
The alternative is a PostgreSQL schema (or a whole database) per tenant.

| | Shared schema + `tenant_id` (this repo) | Schema per tenant |
|---|---|---|
| Migrations | Run once | Run N times; a failure halfway leaves tenants on different versions |
| Onboarding a tenant | Insert a row | `CREATE SCHEMA` plus a full migration run |
| Cross-tenant queries (analytics, admin, billing) | A plain `GROUP BY tenant_id` | Loop over schemas or `UNION` across them |
| Connection pooling | Normal | `search_path` per request; harder behind PgBouncer in transaction mode |
| Scale to many small tenants | Thousands of tenants are fine | Catalog bloat and slow migrations after a few hundred schemas |
| Isolation strength | Enforced by application code | Enforced by the database (`search_path`) |
| Per-tenant backup or restore | Needs filtered dumps | `pg_dump -n tenant_x` |
| Noisy-neighbour control | Shared indexes and tables | Somewhat better, but the server is still shared |
| Data residency | Needs separate deployments | Needs separate deployments |

For a typical B2B SaaS with many small or medium tenants, a shared schema is cheaper to
run and simpler to evolve. Its real weakness is that **one forgotten filter leaks data**.
This repo answers that in code instead of relying on reviewers to catch it:

- **Fail closed.** `TenantScopedManager` is the *default* manager, and it raises
  `TenantNotSetError` when no tenant is active. A forgotten filter turns into a crash in
  tests, not a leak in production. Code that really needs every tenant (admin,
  maintenance tasks) has to say so with `Model.all_tenants`.
- **The tenant can't be chosen by the client.** The model is created with the tenant
  from the context (`tenant` is `editable=False`). `save()` refuses to write an object
  that belongs to a different tenant than the active one (`CrossTenantWriteError`).
- **Context, not thread-locals.** The current tenant lives in a `contextvars.ContextVar`,
  so it is isolated per thread and per asyncio task. The `tenant_context()` block always
  restores the previous value.
- **Composite constraints and indexes** (`UNIQUE (tenant_id, name)`,
  `INDEX (tenant_id, status)`) keep uniqueness per tenant and queries index-friendly.

If one large customer later needs hard isolation, it can get its own deployment and
database. The application code does not change, because it only ever sees "the current
tenant".

A next step for defence in depth would be PostgreSQL row-level security keyed on
`SET app.tenant_id`. The ContextVar is already the single place where that value would
be set.

### Auth: one sign-in, tenant-scoped access tokens

- `POST /api/auth/login/` returns a **refresh token** that identifies only the user. It
  is the SSO credential and is valid for every tenant the user belongs to. The response
  also includes an **access token** for one tenant.
- The access token carries `tenant` (slug) and `role` claims. It is short-lived
  (15 minutes by default).
- Switching tenants means `POST /api/auth/refresh/ {refresh, tenant}`, which returns a new
  access token for that tenant. No password is needed, and membership is checked first.
- Every request re-checks membership. The token claim alone is not trusted for
  authorization, so revocation is immediate.
- A token for tenant A sent with `X-Tenant: B` (or to `b.example.com`) is rejected with
  401 and `code: "tenant_mismatch"`.

The trade-off: stateless JWTs can't be revoked individually before they expire. Short
access-token lifetimes plus the per-request membership check cover the important case,
which is removing a user from a tenant. If you need logout-everywhere, add
`rest_framework_simplejwt.token_blacklist`.

The SPA keeps tokens in `localStorage` to stay simple. For a production app, consider
an httpOnly refresh cookie on the parent domain, which also lets the session follow the
user across tenant subdomains.

### Theming via CSS variables

The theme endpoint is public, because the login page must be branded before anyone signs
in. Only owners and admins can change it. The backend validates colours (`#RRGGBB`),
logo URLs (http/https only) and font stacks (a strict character set, so no CSS
injection). The frontend's `applyTheme()` validates again, derives contrast and shade
colours, and writes `--tk-*` variables on `:root`. Every style in the SPA reads those
variables, so a tenant switch re-skins the whole app without a reload or a rebuild.

### Async work

- `onboard_tenant` runs after the tenant-creation transaction commits (via
  `transaction.on_commit`), so the worker can never see a tenant row that doesn't exist
  yet. The task is idempotent and locks the tenant row. It creates the theme and then
  sends a `tenant_onboarding` signal with the tenant active. Other apps connect to that
  signal to seed their own defaults. The projects app uses it to create a welcome
  project, and `tenancy` never imports `projects`.
- `archive_stale_projects` runs daily from Celery beat. It walks the tenants one at a
  time inside `tenant_context`, so it uses the same scoped manager as the API instead of
  a bulk query across tenants.

## API overview

All endpoints are under `/api/`. "Tenant" means the one resolved from the subdomain or
`X-Tenant`, or the token's claim when neither is present.

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health/` | none | Liveness probe |
| `POST` | `/auth/login/` | none | `{username, password, tenant?}` → `{access, refresh, tenant, tenants}` |
| `POST` | `/auth/refresh/` | none | `{refresh, tenant?}` → `{access, tenant, tenants}`; also used to switch tenant |
| `GET` | `/auth/me/` | member | Current user, current membership, all memberships |
| `GET` | `/tenants/` | user | Tenants the user belongs to (with role) |
| `POST` | `/tenants/` | user | `{slug, name}` creates a tenant; the caller becomes owner; onboarding is queued |
| `GET` | `/tenant/theme/` | none | The tenant's theme |
| `PATCH`/`PUT` | `/tenant/theme/` | owner/admin | Update colours, `logo_url`, `font_family` |
| `GET` | `/projects/?status=` | member | Paginated list of the tenant's projects |
| `POST` | `/projects/` | member | Create (`name` is unique per tenant, case-insensitive) |
| `GET`/`PATCH`/`PUT` | `/projects/{id}/` | member | Read or update; another tenant's id returns 404 |
| `DELETE` | `/projects/{id}/` | owner of project or tenant admin | Delete |

Example:

```bash
# sign in (tenant optional, defaults to the user's first membership)
curl -s localhost:8000/api/auth/login/ -H 'Content-Type: application/json' \
  -d '{"username":"alice","password":"tenantkit-demo","tenant":"acme"}'

# use the access token
curl -s localhost:8000/api/projects/ -H "Authorization: Bearer $ACCESS" -H 'X-Tenant: acme'

# switch to globex with the same refresh token
curl -s localhost:8000/api/auth/refresh/ -H 'Content-Type: application/json' \
  -d "{\"refresh\":\"$REFRESH\",\"tenant\":\"globex\"}"
```

Error bodies are DRF's usual `{"detail": ...}` or `{field: [errors]}`. Authentication
failures specific to tenancy also include a `code`: `tenant_mismatch`, `no_tenant_claim`
or `membership_revoked`.

## Project layout

```
backend/
  config/        settings (env-driven), test settings, urls, Celery app
  tenancy/       Tenant, Membership, TenantTheme, scoped manager, context,
                 resolution middleware, permissions, onboarding task, seed_demo
  accounts/      JWT issuing (tenant claim), tenant-aware authentication, login/refresh/me
  projects/      example tenant-scoped resource: model, API, periodic task
  tests/         pytest suite
frontend/
  src/theme/     applyTheme.js: theme → validated CSS variables
  src/api/       fetch client (bearer, X-Tenant, refresh-and-retry once)
  src/auth/      session store (tokens, tenant switching, theme loading)
  src/views/     Login, Projects (CRUD), Tenants, Branding (live theme editor)
  tests/         vitest
```

## Testing

```bash
make test              # or, separately:
cd backend && pytest   # SQLite in memory, Celery eager
cd frontend && npm test
make lint              # ruff check + ruff format --check
```

The backend suite covers:

- **Isolation**: the scoped manager fails closed; querysets, `get`, bulk update and
  delete stay inside the tenant; cross-tenant `save()` is refused; another tenant's
  object returns 404 for GET, PATCH, PUT and DELETE; a `tenant` field in the request
  body is ignored; a token for A is refused on B by header or by subdomain; the tenant
  context doesn't leak past a request.
- **Auth**: the tenant claim, the default tenant, the subdomain-driven login, one refresh
  token across tenants, a refused switch to a non-member tenant, immediate revocation,
  tokens without a claim, and tampered tokens.
- **Theme**: public read, per-tenant values, owner/admin-only writes, and validation of
  colours, URL schemes and font stacks.
- **Tasks**: onboarding enqueued on commit, idempotency, seeding only the target
  tenant, the periodic archive job, the beat schedule, and `seed_demo`.

CI (`.github/workflows/ci.yml`) runs ruff, the backend suite against both SQLite and
PostgreSQL 16, a migrations-are-current check, and the frontend tests and production
build.

## Extending it

To add a new tenant-owned resource:

```python
from tenancy.models import TenantScopedModel
from tenancy.mixins import TenantScopedViewMixin

class Invoice(TenantScopedModel):
    number = models.CharField(max_length=30)

class InvoiceViewSet(TenantScopedViewMixin, viewsets.ModelViewSet):
    serializer_class = InvoiceSerializer

    def get_queryset(self):
        return Invoice.objects.all()      # already scoped to the current tenant
```

In Celery tasks or management commands, wrap the work in
`with tenant_context(tenant): ...`. To seed defaults for new tenants, connect a receiver
to `tenancy.signals.tenant_onboarding`.

## License

[MIT](LICENSE)
