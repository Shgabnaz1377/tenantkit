# tenantkit

[![CI](https://github.com/Shgabnaz1377/tenantkit/actions/workflows/ci.yml/badge.svg)](https://github.com/Shgabnaz1377/tenantkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A multi-tenant SaaS starter with Django REST Framework, Celery and Vue 3.

It covers the parts every B2B SaaS app has to get right from the start:

- **Tenant resolution** from the subdomain (`acme.example.com`) or an `X-Tenant` header.
- **Tenant-scoped data** that *fails closed*: a scoped query that runs without an
  active tenant raises an error. It never returns every tenant's rows.
- **PostgreSQL row-level security** as a second wall: even raw SQL, or a query that
  forgets its filter, only sees the active tenant's rows.
- **SSO-style JWT auth**: one sign-in covers every tenant the user belongs to. Each
  access token is minted for exactly one tenant and carries a `tenant` claim.
- **Per-tenant theming** (colours, logo, font) served by an API and applied at runtime
  through CSS variables.
- **Members, roles and invitations**: owners and admins invite people by username or
  confirmed email address, and nobody joins without accepting. Invite links with a
  role, expiry, use limit and optional email domain bring in many people at once. Inviting can't be used to
  find out who has an account. Roles change under a guard that a tenant can never lose
  its last owner. Self-service sign-up creates a user and their first tenant in one
  step.
- **Production-minded auth**: email confirmation and password reset, server-side logout
  (refresh-token revocation, "sign out everywhere"), rate limits per IP and per username
  on sign-in, and hardened security settings driven by environment variables.
- **Audit log per tenant** ("alice changed dave from member to admin") with an
  Activity page, plus request ids and tenant-aware log lines.
- **OpenAPI 3 schema and Swagger UI** at `/api/docs/`, checked in CI.
- **Background work** with Celery and Redis: tenant onboarding and a periodic cleanup
  job.

One sign-in, two tenants, two looks: the same Projects page for Acme and for Globex,
themed at runtime from each tenant's settings.

<p>
  <img src="docs/screenshots/projects-acme.png" alt="Projects page in Acme's theme: crimson buttons on a cream background, serif font" width="49%">
  <img src="docs/screenshots/projects-globex.png" alt="Projects page in Globex's theme: green buttons on a pale mint background, sans-serif font" width="49%">
</p>
<p>
  <img src="docs/screenshots/members.png" alt="Members page: current members, an invite form and a pending invitation" width="49%">
  <img src="docs/screenshots/branding.png" alt="Branding page: colour pickers, logo URL, font and a live preview" width="49%">
</p>

## Contents

- [Architecture](#architecture)
- [Quickstart](#quickstart)
- [Design decisions](#design-decisions)
- [API overview](#api-overview)
- [Production settings](#production-settings)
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

    ORM -- "set_config('app.tenant_id')" --> PG[("PostgreSQL<br/>shared schema, tenant_id FK<br/>row-level security")]
    VIEWS -- "on_commit: onboard_tenant.delay()" --> REDIS[("Redis<br/>broker")]
    REDIS --> WORKER["Celery worker<br/>onboard_tenant<br/>archive_stale_projects<br/>purge_trashed_projects"]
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
5. **PostgreSQL** applies its row-level security policy with the same tenant id, so even
   a query that skipped step 4 only sees and writes this tenant's rows.

## Quickstart

### With Docker

```bash
cp .env.example .env        # or: make env
docker compose up --build -d
docker compose exec backend python manage.py seed_demo   # or: make seed
```

Open <http://localhost:8080> and sign in as `alice` / `tenantkit-demo`. Alice belongs to
two tenants (owner of **acme**, member of **globex**). `bob` belongs only to **globex**.
`carol` owns **initech** and has a pending invitation to **acme**: sign in as her and
accept it on the Tenants page. Each tenant has example projects in every status, and
acme's Activity page already has history.
Use the tenant switcher in the top bar: the projects list and the whole colour scheme
change, and you are never asked for the password again.

Subdomain mode: <http://acme.localhost:8080> shows the Acme-branded login page before
anyone signs in. Most browsers resolve `*.localhost` to 127.0.0.1 without any setup.

If you started the stack before row-level security was added, recreate the database
volume once (`docker compose down -v`), so the init script can create the app role.

Every email the app sends (address confirmation, password reset, invitations) lands in
Mailpit at <http://localhost:8025>, so you can follow the links without a real mail
server. Try "Forgot your password?" on the login page.

Services: `postgres`, `redis`, `backend` (gunicorn, `127.0.0.1:8000`), `worker` (Celery), `beat`
(Celery beat), `mailpit` (catches outgoing mail, `127.0.0.1:8025`), and `frontend` (nginx
serving the built SPA and proxying `/api`, :8080).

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
| Isolation strength | Application code, plus row-level security in PostgreSQL | Enforced by the database (`search_path`) |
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

### Row-level security in PostgreSQL (defence in depth)

The ORM rules above live in application code. On PostgreSQL, the database enforces
the same boundary a second time, so a mistake the ORM can't see still can't leak data:

- **What it catches.** Raw SQL, `.extra()`, `Model.all_tenants` used by mistake inside a
  request, and any insert or update that would put a row into another tenant. With
  tenant A active, `SELECT * FROM projects_project` returns only A's rows, and writing a
  row for B fails with `new row violates row-level security policy`.
- **How the database knows the tenant.** `tenancy.db.postgresql` is a thin subclass of
  Django's PostgreSQL backend. Before each query it makes sure the session setting
  `app.tenant_id` matches the active tenant (the ContextVar), sending `set_config()` only
  when the value changes. A rollback can silently undo a `set_config()` made inside the
  rolled-back transaction or savepoint, so the backend forgets its cached value on every
  rollback. A regression test reproduces that leak without the fix.
- **The policy.** `tenancy/rls.py` turns on `ENABLE` and `FORCE ROW LEVEL SECURITY` with
  one policy: while a tenant is active, only its rows are visible or writable. With no
  tenant active (admin, migrations, maintenance between tenants) the policy steps aside,
  because that code has already opted in to cross-tenant access with `all_tenants`.
- **The role matters.** PostgreSQL skips RLS for superusers and `BYPASSRLS` roles. Docker
  Compose therefore creates an ordinary `tenantkit` role that owns the app database
  (`docker/postgres/10-app-role.sh`), and the superuser is only used for that. The system
  check `tenancy.E001` fails when the app connects as a role that would bypass RLS, and
  `tenancy.W002` warns about any tenant-scoped table that has no policy. The backend runs
  `manage.py check --database default` on start-up, so in Docker Compose it refuses to
  start rather than run with the isolation silently off.
- **Server-side cursors and broken connections.** The setting is sent on the psycopg
  connection itself, never on the query's cursor, because `.iterator()` uses a
  server-side cursor where the statement would only be declared, not run. Failures go
  through Django's error wrapping, so a dead connection is closed at the end of the
  request instead of being reused. Both cases have regression tests.

New tenant-scoped tables get the policy with one migration operation:

```python
from tenancy.rls import EnableRowLevelSecurity

operations = [EnableRowLevelSecurity("billing_invoice")]
```

On SQLite (local development, the fast test run) the operation does nothing and the
ORM rules still apply. `TENANT_RLS=0` turns the PostgreSQL backend off.

**Upgrading an existing database.** If your database user is a superuser (the old
Compose setup made `tenantkit` one), the start-up check stops with `tenancy.E001`. For
Docker Compose with throwaway data, `docker compose down -v` and start again. To keep
the data, give the app an ordinary role that owns its tables:

```sql
-- as a superuser
CREATE ROLE tenantkit_app LOGIN PASSWORD '...' NOSUPERUSER NOBYPASSRLS;
REASSIGN OWNED BY tenantkit TO tenantkit_app;   -- run in the app database
ALTER DATABASE tenantkit OWNER TO tenantkit_app;
```

Then point `DATABASE_URL` at `tenantkit_app`.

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
- A user who belongs to no tenant yet (invited but not joined, or who left their last
  tenant) still signs in. The session's `tenant` is `null` and the access token has no
  tenant claim. Such a token is accepted only by the few views that set
  `allow_without_tenant = True`: the tenant list and create, "my invitations", and the
  public theme. Every tenant-scoped endpoint refuses it. The web app sends these users
  to the Tenants page, and accepting an invitation or creating a tenant moves the
  session into it.

- `POST /api/auth/logout/ {refresh}` revokes that refresh token (simplejwt's
  `token_blacklist`). Revoking a token that is already invalid succeeds, as RFC 7009
  recommends. A daily beat task removes expired rows from the blacklist.
- `"everywhere": true` signs out every device. The blacklist only knows tokens it has a
  row for, so this also stores a per-user cutoff (`accounts.SessionCutoff`), and the
  refresh endpoint refuses any refresh token whose `iat` is older. That covers tokens
  minted before the blacklist was installed, too.

**Usernames** are unique in any case: sign-up refuses "alice" next to "Alice", and holds
a PostgreSQL advisory lock on the folded name (and the address) while it checks, so two
sign-ups at once can't both take it (`accounts/locks.py`). Sign-in, password resets,
invitations and handing a project on all find a name the same way
(`accounts.emails.by_username`): folded as sign-up stores it (NFKC), then one match in
any case. Accounts made before that rule (or by Django admin) may differ only in case;
then only the exact name matches, never a guess between them. One known limit of those
older pairs: they share one invitation per tenant, because invitations are keyed on the
text typed, never on the account it names. Keying them on the account would show
inviters which names are real. "Send again" (`resend: true`) keeps the account the
invitation found first; typing a name resolves it afresh.

The trade-off: access tokens are stateless and stay valid until they expire, even after
logout. Short access-token lifetimes plus the per-request membership check cover the
important case, which is removing a user from a tenant.

**Rate limits** (`accounts/throttles.py`):

| Limit | Applies to | Counts | Default |
|---|---|---|---|
| `THROTTLE_AUTH_IP` | login, sign-up | every attempt, per client IP | 30/min |
| `THROTTLE_AUTH_USER_FAILURES` | login | failed attempts only, per account (however its name is spelt) | 10/min |
| `THROTTLE_AUTH_REFRESH` | refresh, logout | every call, per client IP | 300/min |
| `THROTTLE_JOIN_IP` | invite-link preview and join | every call, per client IP | 120/min |
| `THROTTLE_UNSUBSCRIBE_IP` | unsubscribe links (mail apps send these from shared servers) | every call, per client IP | 600/min |
| `THROTTLE_EXPORT` | tenant and account export | every call, per user | 10/hour |
| `THROTTLE_PROJECT_EXPORT` | the projects CSV download | every call, per user | 60/hour |
| `THROTTLE_TWO_FACTOR_FAILURES` | two-factor codes | wrong codes only, per username | 20/day |

The per-username limit is what stops many IPs guessing one account's password. Each
attempt reserves a slot with an atomic cache increment before the password is checked,
so a burst of parallel guesses can't all slip past the check, and a successful sign-in
hands its slot back, so the user's own sign-ins never use it up. The slot is taken
inside the login view, after the per-IP limit, so a request refused for another reason
costs nothing. The windows are fixed, so up to twice the rate can get through around a
window boundary, which is still far too slow to guess a password. Someone who keeps failing can
still delay the real user by one window: that is the cost of any per-account limit, and
it is a delay, not a lockout. Refresh has its own, higher limit because it already needs
a valid signed token, and many users behind one office NAT refresh often.

The counters live in Django's cache, so set `CACHE_URL` to Redis when more than one
process serves the API. The client IP comes from `REMOTE_ADDR` unless
`DJANGO_NUM_PROXIES` says how many proxies to trust in `X-Forwarded-For`. Only raise it
when clients can't reach Django except through those proxies. In Docker Compose the
backend port is bound to `127.0.0.1` for that reason.

**In the web app, a tenant switch can land while a change is still on its way.** Each
page drops answers for a tenant it no longer shows. So the API client tells the whole
app instead: "Done in Acme, after this page moved away from it", or the error. A
request is never retried in a tenant it wasn't sent for. It fails with
`code: "tenant_changed"`. A one-time secret (an API key, a signing secret, an invite
link) that comes back after a switch is shown app-wide until dismissed, because it
can't be shown again. Tabs share one saved session. Another tab's move counts as a move
here too. A late answer for a session that has since signed out, or that another person
has taken over, is dropped, and every page starts afresh for the new person (pages
opened from an email link excepted). `frontend/src/auth/session.js` and
`frontend/src/api/client.js` hold the rules, and their unit tests cover each case.

The SPA keeps tokens in `localStorage` to stay simple. For a production app, consider
an httpOnly refresh cookie on the parent domain, which also lets the session follow the
user across tenant subdomains.

### Members and roles

| | owner | admin | member |
|---|---|---|---|
| See members | yes | yes | yes |
| See other members' email addresses | yes | yes | no (only their own) |
| Download the member list as CSV (it has everyone's email) | yes | yes | no |
| Invite a member or admin, withdraw the invitation | yes | yes | no |
| Invite an owner, or change or remove an owner | yes | no | no |
| Change roles of members and admins, remove them | yes | yes | no |
| Leave the tenant | yes, if another owner remains | yes | yes |

The rules live in `tenancy/members.py`, not in the views, so they can be read in one
place. The last-owner check locks the tenant's owner rows (`SELECT ... FOR UPDATE`), so two
owners demoting each other at the same moment can't leave the tenant without one. Role
changes take effect on the next request, because the role is read from the database and
not from the token.

**Invitations.** Nobody joins a tenant without agreeing. An owner or admin invites a
username or email address, and the invited person sees the invitation on their Tenants
page and accepts or declines it. Invitations expire after `INVITATION_EXPIRY_DAYS`
(default 14).
**Send again** on a pending invitation invites the same person with the same role once
more: that replaces it, with a new expiry date and a new notice if they have an account.
(Admins don't get the button on an owner invitation, which only owners may replace.)

- The inviting side gets the same answer whether or not an account matches, and only
  ever sees what it typed, so inviting can't be used to find out who has an account.
- An address with `@` matches a *verified* email address only, never a username, and an
  address shared by more than one account matches nobody. Anyone can type any address
  at sign-up, so until it is confirmed, an invitation to it must not reach that account. Sign-up refuses usernames containing `@`, so
  nobody can register someone else's address as a username to catch their invitations.
- Declining hides the invitation from the invited person only. The tenant keeps seeing
  it as pending until it expires, just like an invitation for an unknown address, because
  a disappearing invitation would reveal that a real account saw it. For the same reason
  it keeps its plan seat until it expires.
- An invitation is only as good as its sender's authority when it is accepted. If the
  inviter has left the tenant or lost the admin role since (or, for an owner invitation,
  is no longer an owner), the invitation stops being offered. Removing, demoting or the
  leaving of the sender withdraws those invitations (logged), so they don't hold seats
  nobody can fill. An admin can't replace an owner's pending owner invitation with one of
  their own (an expired one they can).
- Accepting an invitation spends the person's other invitations to that tenant (by
  username and by email), as joining by link does. Joining by link leaves the seats of
  other people's pending invitations alone.
- Invitations to a tenant the person has already joined aren't offered, and deleting the
  invited account leaves the invitation pending on the tenant's side, like any other.
- The "my invitations" view is deliberately not tenant-scoped: those invitations belong
  to tenants the user isn't in yet, so it runs with no tenant active (with one active,
  row-level security would hide them).

**Invite links.** For a team that wants to bring in many people at once, an owner or
admin can make a link instead (Members page, `tenancy/invite_links.py`). Anyone who
opens it and signs in, or signs up, joins with the link's role.

- A link has a role (member, or admin when an owner makes it), an expiry of 1 to 90
  days, an optional number of uses, and an optional email domain. With a domain, only
  accounts with a *confirmed* address at that domain can join.
- Only a SHA-256 hash of the token is stored, and the link is shown once, when it is
  made. Revoking it deletes it. Admins can't revoke links that hand out the admin role.
- Joining locks the link row, so its last use can't be taken twice, and takes a seat
  on the plan like an accepted invitation. Someone already in the tenant uses nothing.
- The preview (`GET /api/join/{token}/`) needs no sign-in and shows only the tenant's
  name, the role and the domain. Preview and join have their own per-IP limit
  (`THROTTLE_JOIN_IP`), so a team joining from one office address doesn't use up its
  sign-ins. Every unusable link gets the same answer.
- A link is only as good as its maker's authority when it is used: if the maker is no
  longer an owner (or an admin, for a member link), the link stops working.
- Joining spends any pending invitation the person had to that tenant.
- Sign-up from a link (`invite_token` instead of `tenant_slug` and `tenant_name`)
  creates the account without a tenant of its own, then the Join page finishes.
- After signing in or signing up from a link, the app comes back to it: `?next=` only
  takes paths in the app, never `//host` or a full URL.

Invited people with a confirmed address also get an email (see Email below). An
address with no account yet gets nothing: binding an invitation to an account created
later would need that account's address confirmed first, and is left as an extension.

### API keys

For scripts and integrations (`apikeys` app). Any member makes keys on the **API keys**
page; a key is sent as `Authorization: Api-Key tk_<prefix>_<secret>`.

- A key acts as the user who made it, in the tenant it was made in, and can do no
  more than that user can there right now. Read-only keys (the default) can only make
  GET, HEAD and OPTIONS requests.
- Keys are opt-in per view: only views with `allow_api_keys = True` accept them. Out of
  the box that is projects and (for owners and admins) the audit log. Account
  endpoints, members, invitations, theme, export, closing the tenant and the keys
  themselves all refuse them, so a leaked key can reach data but never take over the
  account or the tenant, or guess the password. Add the flag to your own data views.
- A key belongs to its membership: leaving or being removed deletes it, and rejoining
  doesn't bring it back. Changing or resetting the password, "sign out everywhere" and
  turning on two-factor revoke all of the user's keys (the `all_sessions_ended`
  signal), so recovering an account cuts off keys an intruder made.
- Only a SHA-256 of the key and its prefix are stored; the key is shown once. A plain
  hash is enough because the secret is 256 random bits, unlike a password.
- Keys can expire (1 to 365 days). "Last used" is updated at most every five minutes.
  A week before a key expires (`API_KEY_EXPIRY_WARNING_DAYS`, default 7), a daily task
  (`apikeys.tasks.warn_expiring_api_keys`, 8:10) tells its owner once, in their
  Notifications and by email to a confirmed address, so a script doesn't just stop.
  Revoking the key takes the line away.
  Making or revoking one is in the audit log, and making one emails a security notice.
  Owners and admins see every key in the tenant and can revoke any of them, so a
  departing member's keys are easy to clean up. `API_KEYS_PER_USER` (default 10) caps
  keys per user and tenant.
- Requests made with keys are rate limited: `THROTTLE_API_KEY` per key (600/min) and
  `THROTTLE_API_TENANT` for all of a tenant's keys together (3000/min), so making more
  keys doesn't buy more requests. A key's own budget is checked first and the tenant's
  only if that passes, so a runaway script exhausts its own key, not its neighbours'.
  Counters are fixed one-minute windows kept with an atomic `incr`, so no count is
  lost when many workers serve one tenant (the price: up to twice the rate around a
  window boundary). Signed-in browser sessions aren't counted. Each
  response says where the tighter limit stands in `RateLimit-Limit`,
  `RateLimit-Remaining` and `RateLimit-Reset` (seconds) headers, and a 429 carries
  `Retry-After`. A test checks that every view with `allow_api_keys = True` applies
  both limits, even one that sets its own `throttle_classes`.
- The `ApiKey` table is tenant-scoped, under the same row-level security as the rest.
  Keys are listed (without the hash) in both data exports.

### Webhooks

Outgoing webhooks (`webhooks` app): owners and admins add URLs on the **Webhooks** page,
and every event in the tenant's audit log is sent to them as a signed JSON `POST`.

- An endpoint gets every action, or only those it picked (`GET /api/webhooks/events/`
  lists them). New audit actions are webhook events for free, because events come from
  `audit.signals.event_recorded`, sent by `record()`.
- The body is `{id, type, created_at, tenant, actor, target, data}`. Headers:
  `Tenantkit-Event`, `Tenantkit-Delivery` (the `id`, kept across retries so receivers
  can drop repeats) and `Tenantkit-Signature: t=<unix time>,v1=<hex>`, an HMAC-SHA256
  of `"<t>.<body>"` with the endpoint's secret. To check it:

  ```python
  expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
  ok = hmac.compare_digest(expected, v1) and abs(time.time() - int(t)) < 300
  ```

  The secret (`whsec_...`) is shown when the endpoint is made or rotated, never again.
- Any 2xx is a success. Anything else, including redirects (never followed) and
  timeouts, is retried after 1 min, 5 min, 30 min, 2 h and 8 h, then marked failed.
  `WEBHOOK_TIMEOUT` (5 s) bounds each network step and three times that the whole
  request, so a receiver that drips its answer can't hold a worker. Retries are driven
  from the database by a Celery beat task that runs every minute, so they survive a
  restarted worker, and a five-minute lease stops two workers sending the same
  delivery. After `WEBHOOK_DISABLE_AFTER_FAILURES` (30) failed attempts in a row the
  endpoint turns itself off (audited as `webhook.disabled`); turning it on again starts
  afresh. Turning an endpoint off fails its pending deliveries, so turning it back on
  doesn't send a backlog. Nothing is sent for a closed or suspended tenant.
- Queueing a webhook never undoes the change being audited: if it fails, the error is
  logged and the change still goes through.
- **Requests can't reach internal hosts.** URLs must be `https`, with no user name or
  password. Every address the host resolves to must be public (no loopback, private,
  link-local such as cloud metadata, or reserved ranges, nor IPv6 forms that wrap one:
  IPv4-mapped, NAT64, 6to4, Teredo), and the connection goes to
  the address that was checked, with the certificate still verified for the host name,
  so a second DNS answer can't swap in a private address. `WEBHOOK_ALLOW_HTTP` and
  `WEBHOOK_ALLOW_PRIVATE` lift these rules for local development; `check --deploy`
  warns if either is on.
- The page shows each endpoint's recent deliveries with their status and response,
  sends a test `ping`, and sends a finished delivery again. Deliveries are kept for
  `WEBHOOK_DELIVERY_RETENTION_DAYS` (30). API keys can't manage webhooks: a key that
  could add an endpoint could copy every future event out. Endpoints are in the tenant
  export, without the secret. The tenant's plan caps how many it can have.

### Security notices

The account owner gets a short email (`accounts/notices.py`) when:

- the account is signed in to from a browser family (say "Firefox on macOS") it never
  used before, kept in `KnownDevice` so a sign-in after a long break still counts,
- with two-factor on, the password is entered correctly on such a new device (at most
  once an hour), because then someone knows it even though they can't get in,
- the password is changed or reset,
- two-factor sign-in is turned on or off (by them or by an operator), or
- new recovery codes are made.

Each one says when, and for sign-ins which device and address, then how to react if it
wasn't them. The device check is best effort: it goes by the User-Agent header, which a
careful attacker can copy, and browser updates don't count as new devices. Notices go only to a confirmed address, since an unconfirmed one may belong
to someone else, and are queued after the change commits. `SECURITY_NOTICES=0` turns
them off.

### Sessions and devices

- A session is one refresh token (they don't rotate). Each new one records the browser's
  user agent and the client address (by the same `DJANGO_NUM_PROXIES` rule as the rate
  limits) in `SessionDetail`, and refreshing updates its "last active" time at most
  every five minutes.
- Access tokens carry a `sid` claim naming their session, so `GET /api/auth/sessions/`
  can mark "this device". The Account page lists the sessions, with a **Sign out**
  button on each other device and **Sign out all other devices**. Both need the
  password, so a leaked access token alone can't sign the owner out.
- Deleting the account deletes its token rows too, and with them the addresses and
  user agents.
- Ending a session blacklists its refresh token. Access tokens already issued from it
  keep working until they expire (`JWT_ACCESS_MINUTES`, 15 by default), which is the
  usual trade-off of stateless access tokens.
- `python manage.py flushexpiredtokens` (from simplejwt) clears expired tokens and their
  details; run it from cron or add it to Celery beat.

### Two-factor sign-in

- Any user can add an authenticator app (TOTP, RFC 6238: 6 digits, 30 seconds, SHA-1,
  which every app supports) on the Account page. It is written with the standard
  library only, in `accounts/two_factor.py`.
- Setup takes the password, shows a key (and an `otpauth://` link), and only turns on
  once a code from the app matches, so a mistyped key can't lock anyone out. Turning
  it on signs out every other device and returns ten one-time recovery codes, shown
  once and stored only as hashes.
- With it on, a correct password at `POST /api/auth/login/` returns
  `{two_factor_required: true, challenge}` instead of tokens. `POST /api/auth/login/2fa/`
  with the challenge and a code (or a recovery code) returns the session. The challenge
  is signed, lasts five minutes and dies if the password changes.
- A code is accepted one step either side of now (clock drift) and never twice. Wrong
  codes count against their own per-user limit (`THROTTLE_TWO_FACTOR_FAILURES`,
  default 20 a day), on top of the IP limit. Someone who already has the password then
  has about a 2% chance a year of guessing a code; lower it for accounts that matter
  more.
- Turning it off, or making new recovery codes, needs the password and a code.
  Restarting setup while it is on is refused, so a stolen session can't swap the app.
  Deleting the account and changing the email address also need a code while it is on.
  The session payload's `user.two_factor` says whether it is.
- **A tenant can require it.** On the Members page an owner can require two-factor
  sign-in for every member (`PATCH /api/tenant/security/` with
  `{require_two_factor, code}`). Changing it either way takes the owner's own code:
  turning it on needs it on for them anyway, and a stolen session must not turn it off.
  Both changes go in the activity log. Owners and admins see who has it on, as a badge
  per member and a count of who doesn't.
- After that, a member without it can't open the tenant. Their tokens and API keys
  answer 403 with `code: "two_factor_required"`, and switching in is refused the same
  way. Sign-in still works and picks a tenant that doesn't ask, or none, so the
  Account page is always reachable. A banner names the tenants that are waiting, and
  turning two-factor on goes straight into one. The check costs no query unless the
  tenant asks, since the membership already comes with its tenant. The session
  payload's `tenants[].requires_two_factor` says which tenants ask. Nothing from that
  tenant reaches them another way either: its lines leave their Notifications, its
  mention and due-date mails stop, and their account download leaves it out.
- Someone who lost both their phone and their recovery codes needs an operator: delete
  their row under **Two-factor** in the Django admin (after checking who is asking).
- The secret is stored as is, because checking a code needs it. Keep database backups
  as private as the password hashes.
- The Django admin's own login doesn't ask for a code. Keep `/admin/` off the public
  internet, or put it behind your SSO.

### Email: verification, password reset, invitations

- **Confirming an address.** Sign-up sends a link; the app shows a banner with "send
  the link again" (at most once a minute) until it is used. The link is signed over the
  user id and the address and lasts a week (`EMAIL_VERIFICATION_MAX_AGE`). What was
  verified is stored as the address itself (`accounts.VerifiedEmail`), so changing
  `User.email` makes the account unverified again without any extra bookkeeping.
- **Password reset.** `POST /api/auth/password-reset/` takes a username or address and
  always answers 202. The link uses Django's token generator, which is tied to the
  password hash and last login, so it works once and expires after an hour
  (`PASSWORD_RESET_TIMEOUT`). Setting the new password signs the user out on every
  device. Links go only to a confirmed address, as sign-in links do: a reset link
  opens the account, and an address typed wrong at sign-up belongs to someone else.
  (Someone who never confirmed theirs and forgot the password asks an operator.)
- **Signing in with an emailed link.** On the sign-in page, "Email me a sign-in link
  instead" asks for a username or address; `POST /api/auth/login/link/` always answers
  202 and looks the account up in the worker. The link is signed over the user id and a
  stamp of the password hash, the last login and the address, so it lasts 15 minutes
  (`SIGN_IN_LINK_TIMEOUT`) and works once: the sign-in it starts changes the last login.
  Changing the password or the address also kills it. Opening the link shows a "Sign in"
  button rather than signing in on page load, so a mail scanner that follows links
  spends nothing, and the token is taken out of the address bar. Two-factor still asks
  for a code: the link proves the inbox, not the phone. A link asked for on a tenant's
  subdomain signs in to that tenant; a tenant in the link that the user isn't in
  (anyone can ask for a link in someone's name) falls back to their default. Links go only to a confirmed address, since an
  address nobody confirmed (a typo at sign-up, or someone else's) must not open the
  account, and with two-factor on, a link opened on a new device warns the owner.
  Checking the link locks the user row until the sign-in is saved, so two requests with
  one link can't both get in.
- **Your account page** changes the password (asks for the current one, signs out every
  other device and gives this one fresh tokens) and the email address. A new address
  takes effect only when a link sent to it is opened, and the old address is told
  first. Changing or resetting the password kills a pending change, and an address
  another account uses is refused. Both ask for the current password, under the same failed-attempt
  limit as sign-in, so a stolen access token can't take the account over.
- **Invitations** to an account with a confirmed address send it a short notice with a
  link to the Tenants page. An invitation sent to an address before anyone confirmed it
  is handed to the account that confirms it later. An invitation by email is only
  offered while that address is confirmed on the account.
- Mail is queued after the transaction commits, so a rolled-back change sends nothing,
  and a failure to queue or send is logged instead of failing a change that was already
  saved. A reset request always queues the same task and the account is looked up in
  the worker, so the request's timing doesn't reveal whether an account exists.
- Nobody can use these endpoints to flood an inbox: one reset, sign-in or confirmation mail per
  person a minute, and one invitation notice per person and tenant an hour (counted in
  the shared cache).
  Texts are plain-text templates in `accounts/templates/accounts/email/`.
- SMTP settings come from `EMAIL_HOST` and friends. With no `EMAIL_HOST`, mail is printed
  to the console, which `manage.py check --deploy` refuses (Django's `mail.E001`): set
  `EMAIL_HOST` in production.
- Upgrading: accounts that existed before this start unverified, so invitations by email
  stop reaching them until they confirm (invitations by username still work). The
  banner asks them to.

### Plans and limits

Each tenant is on a plan (`Tenant.plan`), and a plan caps members, projects and
webhooks. Plans live in settings, so editing them needs no migration:

```python
PLANS = {
    "free": {"label": "Free", "limits": {"members": 5, "projects": 50, "webhooks": 1}},
    "team": {"label": "Team", "limits": {"members": 50, "projects": 1000, "webhooks": 10}},
    "unlimited": {"label": "Unlimited", "limits": {}},  # A missing limit is no limit.
}
DEFAULT_PLAN = "free"  # Env: DEFAULT_PLAN. New tenants start here.
```

- Limits are checked when something is added (`tenancy.plans.enforce`), with the tenant
  row locked, so two requests can't both take the last seat. Going over answers 403
  with `{"code": "plan_limit", "resource", "limit", "detail"}`.
- Pending invitations take a seat, so a tenant can't invite past its limit and have
  everyone accept. Accepting checks again, in case the plan shrank meanwhile.
- Moving to a smaller plan deletes nothing. The tenant keeps what it has and can't add
  more until it is back under the limit.
- Every member sees the plan and its usage on the **Plan** page
  (`GET /api/tenant/plan/`).
- Operators change plans in the Django admin or with `manage.py set_plan <slug> <plan>`.
  Both go through `tenancy.plans.change_plan`, which audits `tenant.plan_changed` and
  sends the `plan_changed` signal. There is no payment code: a billing integration
  calls `change_plan` from its own webhook, and plans work the same whoever charges.
- To limit something new, add a counter to `tenancy.plans.COUNTERS` and call
  `enforce(tenant, "<name>")` where it is created. A system check rejects plans
  that limit unknown resources, and a `DEFAULT_PLAN` that isn't defined.
- When upgrading, tenants that already exist go on `unlimited`, so no one's limits
  tighten; move them with `set_plan`. New tenants start on `DEFAULT_PLAN`. The old
  `WEBHOOKS_PER_TENANT` setting is gone (a system check warns if it is still set):
  use the plan's `webhooks` limit.

### Closing a tenant, deleting an account

- An owner closes a tenant at `POST /api/tenant/close/`, typing the slug again and their
  password. Closing sets `is_active=False` and `closed_at`. From that moment every
  member's access token for it is refused, sign-in no longer lists it, and nobody can
  switch to it. A superuser can reopen it in the Django admin by ticking `is_active`.
- `purge_closed_tenants` (daily, Celery beat) deletes tenants closed more than
  `TENANT_PURGE_AFTER_DAYS` (default 30) ago. The delete cascades through every
  tenant-scoped table, audit log included.
- Anyone deletes their own account at `POST /api/auth/account/delete/` with their
  password. Tenants where they were the only member are closed with it. Tenants with
  other members keep running: the departure is logged as `member.left`, and rows that
  pointed at the user (project owner, inviter, audit actor) keep their data with the
  link set to null. One case is refused with `code: "sole_owner"`: the only owner of a
  tenant that has other members must hand ownership over (or close the tenant) first,
  so a tenant is never left without an owner. The owner rows are locked while this is
  checked, so two owners deleting their accounts at once can't each count on the other.
  Suspended tenants (turned off by an operator but not closed) count too.
- Invitations the user sent that nobody accepted yet are withdrawn and logged, since an
  invitation is only as good as its sender's standing.
- Closing from the tenant's own subdomain ends the session on that address, which no
  longer resolves; the user's other tenants are on the main site.
- The delete runs with no tenant in context, so the `SET NULL` updates reach rows in
  every tenant even under row-level security, and in one transaction.
- Both actions check the password under the same failed-sign-in limit as login, so a
  stolen access token can't be used to guess it.

### Data export

- An owner downloads everything the tenant holds at `GET /api/tenant/export/`: members
  (with email), invitations, theme, projects and the full audit log, as one JSON
  document with `format: "tenantkit.tenant-export"` and a `version`. The download is
  logged as `tenant.exported`.
- Anyone downloads what the app holds about them at `GET /api/auth/account/export/`:
  profile, memberships, invitations they sent, projects they own and everything they
  did, in each tenant they still belong to (`format: "tenantkit.account-export"`).
  Only their own rows are included, never other members' projects. Rows in a tenant
  they left stay out: a project they owned there is that tenant's data now.
- Declined invitations are exported without `declined_at`, as in the API, so an owner
  can't learn that an identifier belongs to a real account.
- Apps add sections through the `tenant_export` and `account_export` signals and return
  `(section_name, data)`. `projects/export.py` and `audit/export.py` are the examples,
  so `tenancy` never imports them. A new app that stores tenant data should add one.
- Both are rate-limited (`THROTTLE_EXPORT`, default `10/hour` per user) and built
  during the request, which is fine at a starter's data sizes. For very large tenants,
  move the build to a Celery task that emails a link.

### Audit log

`audit.AuditEvent` records who did what in a tenant: invitations sent, withdrawn and
accepted, role changes, removals and departures, theme changes, and projects created or
deleted. Owners and admins read it at `GET /api/audit/` (and on the Activity page).

- Events are written by `audit.log.record()` inside the same transaction as the change,
  so a change that fails or is refused leaves no event, and an event never describes a
  change that didn't happen.
- It is a tenant-scoped model like any other, so the fail-closed manager and
  row-level security keep one tenant's history away from another.
- The actor's username is stored as text next to the foreign key, so the log still
  reads correctly after an account is deleted.
- Declining an invitation is deliberately not recorded: the tenant would learn that the
  address belongs to a real account (see Invitations above).
- Nothing in the app edits or deletes events. `prune_audit_log` (daily, Celery beat)
  removes those older than `AUDIT_RETENTION_DAYS` (default 365). The Django admin shows
  them read-only; a superuser deleting a tenant deletes its history with it.
- Filters: `action`, `actor` (a username, any case), `since` (at or after) and
  `before` (strictly before), ISO 8601 times. A bad value answers 400 rather than
  being ignored. The Activity page turns its local From and To dates into those
  times, so both days are included in the viewer's time zone.
- Pages follow a cursor, not a page number (`config/pagination.py`, also used for
  webhook deliveries). The log grows while
  someone reads it, and with page numbers each new event shifts every later page by
  one, so "next page" repeats or skips events. A cursor names a place in the log, so
  reading `next` until it is null sees every event once, and no page counts the whole
  log. The answer has `next` and `previous` links and no `count`. `page_size` goes up
  to 200 (default 50). This replaced `?page=`, which now answers 400 rather than
  quietly returning the first page again: API clients follow `next` instead. The
  cursor sits on the unique `id` (with an index per list), so even thousands of rows
  sharing one timestamp page without repeats.
- `GET /api/audit/export/` takes the same filters and streams the matching events as
  CSV (UTF-8 with a byte-order mark, so Excel reads it), newest first, up to
  `AUDIT_EXPORT_MAX_ROWS` (100,000). Cells that would start a spreadsheet formula
  (`= + - @`, tab, carriage return) get a leading `'`, since project names and
  emails are typed by users. Downloads share the `export` rate limit and are logged
  as `audit.exported`. The rows are read inside the tenant, so row-level security
  still applies while the response streams.

### Request ids and logs

`config.observability.RequestIdMiddleware` gives each request an id and returns it in
`X-Request-ID`. An incoming `X-Request-ID` from a load balancer is kept if it looks safe
(8 to 64 characters of letters, digits, `.`, `_` or `-`), otherwise a fresh one is
made. A logging filter adds `request_id` and `tenant` to every log line, so a single
search finds everything one request did, and in which tenant.

### Theming via CSS variables

The theme endpoint is public, because the login page must be branded before anyone signs
in. Only owners and admins can change it. The backend validates colours (`#RRGGBB`),
logo URLs (http/https only) and font stacks (a strict character set, so no CSS
injection). The frontend's `applyTheme()` validates again, derives contrast and shade
colours, and writes `--tk-*` variables on `:root`. Tenants pick brand colours for
their look, not their contrast, so the colours used *as text* (links, the current menu
item, muted text) are derived from the theme and nudged toward the text colour just far
enough to reach WCAG AA (4.5:1) on every background they appear on. The Branding
editor also shows the contrast of the pairs a tenant picks directly, live. Every style in the SPA reads those
variables, so a tenant switch re-skins the whole app without a reload or a rebuild.

**Dark mode.** Each person picks Same as this device, Light or Dark on the Account
page. The choice is kept in the browser (not the account, so it survives signing
out), and "same as this device" follows the system's setting live.

- `darkVariant()` swaps a light tenant theme's background and text for dark ones,
  with a hint of the tenant's primary colour, and keeps the brand colours. The same
  contrast rules then derive link, muted and error colours for the dark page. A
  tenant whose own theme is already dark keeps it as it is.
- Error colours are theme variables too (`--tk-color-danger*`), so alerts stay
  readable in both modes. `color-scheme` is set on the page, so scrollbars, date
  pickers and checkboxes follow.
- The chosen appearance is drawn as the script loads, before any request, and before
  that `styles.css` follows `prefers-color-scheme`, so nobody gets a white flash.
- The Branding editor shows the theme exactly as it will be saved, even in dark mode,
  since it edits the background and text colours dark mode replaces (it says so).
- Tests check WCAG AA contrast for several brand themes in both modes, and the
  accessibility suite runs every page again with the system in dark mode.

### Async work

- `onboard_tenant` runs after the tenant-creation transaction commits (via
  `transaction.on_commit`), so the worker can never see a tenant row that doesn't exist
  yet. The task is idempotent and locks the tenant row. It creates the theme and then
  sends a `tenant_onboarding` signal with the tenant active. Other apps connect to that
  signal to seed their own defaults. The projects app uses it to create a welcome
  project, and `tenancy` never imports `projects`.
- `onboard_stragglers` runs every 10 minutes and queues onboarding again for tenants
  still not onboarded 5 minutes after they were made. Their task may never have been
  queued (the broker was down) or may have used up its retries. It covers live tenants
  made in the last day only, so a closed tenant gets no welcome project and one whose
  onboarding always fails isn't retried for good.
- `purge_closed_tenants` runs daily and deletes tenants past their grace period (see
  above).
- `archive_stale_projects` runs daily from Celery beat. It walks the tenants one at a
  time inside `tenant_context`, so it uses the same scoped manager as the API instead of
  a bulk query across tenants.
- `purge_trashed_projects` runs daily and deletes projects that have been in the trash
  for `PROJECT_TRASH_DAYS` (30). Each one is logged as `project.deleted` first.

### Project trash

Deleting a project moves it to the trash (`deleted_at` is set) instead of deleting it.
The list, detail, edit and search endpoints see only live projects. The trash is at
`GET /api/projects/trash/`, and `restore/` and `purge/` act only on trashed projects.
The same people who may delete (the project's owner or a tenant admin) may restore
or delete for good, and the Projects page offers Undo right after a delete.

- Names are unique among live projects only, in any case: a partial unique constraint
  on `(tenant, lower(name)) WHERE deleted_at IS NULL`, so the database backs up the
  API's check even under concurrent requests. A new project can therefore reuse a
  trashed name. Restoring then answers 409 `name_taken`, and `restore/` takes an
  optional `{"name": ...}` to bring it back under another name. The Trash panel offers
  that name field when it happens.
- Trashed projects don't count against the plan's `projects` limit, and restoring
  one checks it again.
- The audit log tells the steps apart: `project.trashed`, `project.restored` and
  `project.deleted`, which is now only the final deletion (by a person, or by the
  purge with `from_trash: true`). A migration adds `project.trashed` and
  `project.restored` to every webhook endpoint that asked for `project.deleted`, so
  existing receivers still hear about a delete when it happens.
- The purge task carries on past a tenant whose purge fails (logging it), and
  seeding ignores trashed copies of the welcome and demo projects.
- Both exports include trashed projects, with their `deleted_at`.

**Bulk changes.** `POST /api/projects/bulk/` takes `{ids, action, status?}` and sets
the status of, trashes or restores up to 100 projects at once. The Projects page
uses it for the ticked projects, with Undo after a bulk trash.

- All or nothing: the rows are locked, and if any project can't be changed, none is.
  The answer names the ids in the way: 404 `not_found` (not there, another tenant's,
  or not in the trash for a restore), 403 `permission_denied` (trash and restore
  need the project's owner or an admin, as for one project), or 409 `name_taken` (a
  restore would repeat a live name, or two restored projects share one).
- Restoring checks the plan's project limit for all of them together, after the
  checks above, so a wrong id or a missing right is reported as such.
- Undo after a bulk trash restores what it can: if some can't come back (restored
  meanwhile, purged, or their name is taken again), the rest are restored and the
  page names the ones left.
- Each project changed is audited (and sent to webhooks) as if done one by one, with
  `bulk: true` in the event's data. Every save bumps its ETag.
- It takes `Idempotency-Key`, so a retried bulk request isn't done twice.

**CSV import.** `POST /api/projects/import/` takes `{csv, dry_run?}`: CSV text whose
first line names the columns, `name` (required), and optionally `description`,
`status`, `due_on` (YYYY-MM-DD) and `owner` (`projects/importer.py`). The Projects page has an Import CSV panel that
previews the file with a dry run, then imports it in one click.

- Every line is checked before anything is made: a name is needed, at most 200
  characters, not used by a live project (in any case) or by another line, and the
  status must be known. If any line is wrong, nothing is made, and the answer is 400
  `invalid_rows` with every line and its errors, by line number in the file.
- A file that can't be read (no header, an unknown column, a column named twice,
  more than `PROJECT_IMPORT_MAX_ROWS` lines, default 1000) is 400 `unreadable_file`.
  Unknown columns are refused rather than dropped, so a typo in a header doesn't
  silently lose a column. A byte-order mark, as spreadsheets write, is fine.
- The plan's project limit counts the whole file, on a dry run too.
- Each project made is audited as `project.created` with `import: true`, and the
  request takes `Idempotency-Key`.
- `owner` is the user name of an active member of the tenant, in any case; left out
  or empty, it's whoever imports. A project given to someone else is handed on as
  usual: `project.owner_changed` in the log, and they get a notification.

**CSV export.** `GET /api/projects/export/` downloads the live projects the list would
show, every page of them, with the same `status`, `owner`, `due`, `search` and
`ordering` parameters (`projects/csv_export.py`). It writes the importer's columns
(`name, description, status, due_on, owner`), so a file goes back in as it is: into
another tenant, say, after the names in the first have been changed. Download CSV on
the Projects page exports what the filters show.

- Like the activity log export, it starts with a byte-order mark and puts an
  apostrophe before a cell that a spreadsheet would read as a formula (`=`, `+`, `-`,
  `@`...). The importer takes that apostrophe off again.
- An owner who is no longer an active member of the tenant is left blank, so the
  importer gives those projects to whoever imports instead of refusing the file.
- The export has no row limit, but an import takes at most `PROJECT_IMPORT_MAX_ROWS`
  lines: split a bigger file, or filter the export (by status, say) and send each.
- Any member can export: it's the same rows the list already shows them. Each download
  is logged as `project.exported`, with the filters it used.

### Comments on projects

Every project has a thread of comments: the **Comments** button on its row opens it.

- `GET /api/projects/{id}/comments/` lists them oldest first, paged by cursor like the
  activity log. `POST` adds one, with `{body}` of up to 5,000 characters. API keys work
  too, and a read-only key only reads.
- Only the author edits a comment (`PATCH`, which marks it edited). The author, or a
  tenant owner or admin, deletes it. When an admin deletes someone else's comment, the
  activity log records it with the author's name.
- A comment keeps its author's name after the account is deleted. It goes with its
  project: hidden while the project is in the trash, back when it is restored, and
  gone when it is purged. Comments are in the tenant export, and each person's own
  comments are in their account export.
- `projects_comment` has row-level security like every tenant table, and an index on
  (project, id) for the paging.
- **Mentions.** Typing `@` in a comment box lists the tenant's members to pick from
  (arrow keys and Enter or Tab, or a click). Writing `@name` mails that member: "alice mentioned you on
  Apollo", with the comment and a link that opens the project's comments in the right
  tenant (`/projects?tenant=acme&comments=7`). Only active members of the tenant, never
  the author, at most 20 people a comment, and only to a confirmed address. Each person
  gets at most one such mail per project every ten minutes, and editing a comment mails
  only the people it newly names. The worker checks again when it sends, so a comment
  deleted, a project trashed or a member gone by then sends nothing.
- Anyone can turn these mails off on their Account page under **Email**
  (`GET`/`PATCH /api/auth/preferences/` with `{mentions}`). Security notices and
  links people ask for always come.
- Or straight from the mail, without signing in: its last line links to
  `/unsubscribe?token=…`, which asks before turning mentions off. The mail also carries
  `List-Unsubscribe` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click` (RFC 8058),
  so the mail app's own Unsubscribe button works in one step. That one goes to
  `API_URL` (by default `APP_URL`, which passes `/api/` on). Both end at
  `POST /api/auth/unsubscribe/` (token in the JSON body or the URL); a `GET` does
  nothing, so link scanners can't unsubscribe anyone. The links are signed, don't
  expire, and can only turn a kind of mail off.

### Project history

Every change to a project goes in the activity log as `project.updated`, naming each
field that changed (`name`, `description`, `status`, `due_on`) with its value before
and after (descriptions cut at 200 characters in the log), bulk status changes and
the nightly auto-archive (by no one, `automatic: true`) included; a save that changes
nothing logs nothing. A restore under a new name says what it was called. **History** under a project lists
what happened to it, newest first, worded like the activity log: made, changed, handed
on, trashed, restored. Any member can read it (`GET /api/projects/{id}/history/`, by
cursor), unlike the whole log, which is for owners and admins. It reaches back as far
as the log keeps events (`AUDIT_RETENTION_DAYS`).

### Duplicating a project

**Duplicate** under a project, or `POST /api/projects/{id}/duplicate/`, makes a new
project from it: same description and due date, status active, owned by whoever asked.

- It's named "Apollo (copy)", then "Apollo (copy 2)" and so on (cut to fit 200
  characters), or `{name}` if you send one; a name a live project has is 409
  `name_taken`.
- Any member may duplicate a project they can see. The plan's project limit applies.
- It's logged as `project.created` with `copied_from` (the source's name and id), and
  the request takes `Idempotency-Key`. Comments and history stay with the original.

### Handing a project on

A project's owner, or a tenant owner or admin, can give it to another member: **Hand
on** under the project, or `POST /api/projects/{id}/owner/` with `{user}` (a username;
`If-Match` works as for edits). Only an active member of the tenant can receive it. The
change goes in the activity log (`project.owner_changed`, from and to), the new owner
gets a line in their Notifications, and the project's due reminders go to them from then
on. Giving it to its current owner changes nothing.

- Many at once: `POST /api/projects/bulk/` with `action: "set_owner"` and `user`, under
  the same rules, all or none. On the Projects page, tick them and use **Give to** in
  the bulk bar.
- Before someone leaves: the Members page says how many projects each member owns
  (`projects_owned`, not counting the trash), linking to `/projects?owner=<name>`, the
  list filtered to theirs (`GET /api/projects/?owner=`), ready to tick and give away.
- **Only mine** on the Projects page is the same filter with your own name.

### Due dates

A project can have a due date (`due_on`, a calendar day; set it when adding or editing
on the Projects page, or as a CSV column). The list says "Due tomorrow", "Due Mar 31"
or "Was due Mar 30", and an active project past its date gets an **overdue** badge
(`is_overdue` in the API, by the server's date; done and archived ones never are).

- `GET /api/projects/?due=overdue` lists active projects past their date, and
  `?due=soon` those due today or in the six days after. `ordering=due_on` sorts by it.
  The Projects page has both as a **Due** filter, and "Due soonest" as a sort.
- Every morning at 7:00 (`projects.tasks.remind_due_projects`) the owner of each
  active project due today or tomorrow gets a line in their Notifications; it opens
  the projects due soon. Once per date: moving the date reminds again. The line shows
  the project as it is now, and hides while the project is done, archived or in the
  trash.
- The same morning the owner also gets one email listing everything of theirs due
  today or tomorrow, with a link into the right tenant. It is optional ("Due
  reminders" under **Email** on the Account page, `due_reminders` in
  `/api/auth/preferences/`), only goes to a confirmed address, and carries the same
  one-click unsubscribe as mention mails.
- Due dates are in the tenant export.

### Notifications

Each person has an inbox across all their tenants: the **Notifications** link in the
header, with an unread count that updates on every page and once a minute.

- It gets a line when someone mentions you in a comment (whatever your mail setting),
  invites your account to a tenant, changes your role, gives you a project, or a project
  you own is due. Clicking one marks it read,
  moves into its tenant if needed and opens the thing: the project's comments, the
  Tenants page for an invitation, the Members page for a role.
- `GET /api/me/notifications/` (newest first, by cursor; `?unread=true` for the unread
  ones alone, which **Only unread** on the page uses), `GET .../unread/` →
  `{unread}`, and `POST .../read/` with `{ids}` (or nothing, for all) → `{unread}`.
  Only your own, and only with a session, never an API key.
- A line from a tenant you have left is hidden (invitations stay: you aren't in that
  tenant yet). Lines go with their tenant when it is purged, and are deleted after
  `NOTIFICATION_RETENTION_DAYS` (90) by a daily task.
- The server sends facts (kind, actor, tenant, data) and the app words them
  (`src/util/describeNotification.js`), so a new kind needs a line there and nothing
  else in the API.

### Edits that cross: ETags on projects

Two people editing the same project shouldn't silently overwrite each other. Every
project has a `version` that goes up by one on each save, counted in the database
(`version = version + 1`), so even saves that race both count. Answers that carry one
project send it as a strong ETag: `ETag: "7"` (`projects/preconditions.py`).

- **`If-Match` on `PATCH`, `PUT` and `DELETE`**: the row is locked and the version
  compared before writing. If it changed, nothing is written and the answer is
  `412` with `code: "stale"` and the project as it is now, under `current`. `*` and
  lists of tags work. Weak tags (`W/"7"`) never match, as the HTTP spec says for
  `If-Match`. Permission checks come first, so a 412 tells nobody more than a 403
  would.
- The nightly archive task bumps the version too, since a bulk `update()` skips
  `save()`. Any new bulk update of projects must do the same.
- **Without `If-Match`** a write goes through as before, so existing API clients
  keep working. Send it from any client that edits from a copy it read earlier.
- **`If-None-Match` on `GET /projects/{id}/`** answers `304` with no body when the
  copy you have is current.
- The Projects page sends `If-Match` with every edit and status change. When an edit
  crosses someone else's, it shows what they saved and offers "Save mine over it" or
  "Start from theirs". A stale status change reloads the list and says why.

### Safe retries: Idempotency-Key

A client whose `POST /api/projects/` times out can't tell whether the project was
made. If it sends an `Idempotency-Key` header (any unique string, such as a UUID) and
retries with the same key, the retry gets the first answer back, with
`Idempotent-Replayed: true`, and nothing is made twice (`idempotency/mixins.py`).

- Project create, restore, bulk changes and CSV import take it. Views opt in through `idempotent_actions`.
  Answers that show a secret once (new API keys, webhook secrets, invite links)
  deliberately don't, since keeping the answer would store the secret.
- Keys are per sender (each user and each API key) and tenant, and are kept for
  `IDEMPOTENCY_KEY_TTL_HOURS` (default 24). An hourly task forgets older ones.
- The same key on a different request (method, path or body, compared as JSON so
  key order and spacing don't matter) answers 422 `idempotency_key_reused`. While
  the first request is still running, a retry answers 409 `idempotency_key_in_use`.
  A first try with no answer after `IDEMPOTENCY_LEASE_SECONDS` (default 300) is taken
  as dead (a killed worker, say), and the next retry runs. A claim inside its lease
  is never expired, however short the TTL.
- 2xx and 4xx answers are kept. 5xx, 429 and crashes free the key, so a retry runs
  again.
- Without the header nothing changes. The table has row-level security like every
  tenant-scoped table.

## API overview

All endpoints are under `/api/`. "Tenant" means the one resolved from the subdomain or
`X-Tenant`, or the token's claim when neither is present.

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health/` | none | Liveness probe |
| `GET` | `/health/ready/` | none | Readiness probe: 503 when the database is down |
| `GET` | `/docs/` · `/schema/` | none | Swagger UI · OpenAPI 3 schema |
| `POST` | `/auth/signup/` | none | `{username, email, password, tenant_slug, tenant_name}` → same as login, 201 |
| `POST` | `/auth/login/` | none | `{username, password, tenant?}` → `{access, refresh, tenant, tenants}`, or `{two_factor_required, challenge}` |
| `POST` | `/auth/login/2fa/` | none | `{challenge, code}` → same as login |
| `POST` | `/auth/login/link/` | none | `{user, tenant?}` (username or email) → always 202; emails a one-time sign-in link |
| `POST` | `/auth/login/link/confirm/` | none | `{token, tenant?}` from the link → same as login |
| `POST` | `/auth/refresh/` | none | `{refresh, tenant?}` → `{access, tenant, tenants}`; also used to switch tenant |
| `POST` | `/auth/logout/` | none | `{refresh, everywhere?}` → 204; revokes the refresh token(s) |
| `GET` | `/auth/me/` | member | Current user, current membership, all memberships |
| `POST` | `/auth/verify-email/` | none | `{token}` from the confirmation link → 204 |
| `POST` | `/auth/verify-email/resend/` | user | Sends the link again (once a minute) → 202 |
| `POST` | `/auth/password-reset/` | none | `{user}` (username or email) → always 202 |
| `POST` | `/auth/password-reset/confirm/` | none | `{uid, token, password}` → 204; signs out everywhere |
| `POST` | `/auth/password/` | user | `{current_password, new_password}` → new session; other devices signed out |
| `POST` | `/auth/email/` | user | `{email, password}` → 202; sends a confirmation link to the new address |
| `POST` | `/auth/email/confirm/` | none | `{token}` from that link → 204; the address changes |
| `POST` | `/auth/account/delete/` | user | `{password}` → `{closed_tenants}`; the account is gone |
| `GET` | `/auth/account/export/` | user | Your data in every tenant, as a JSON download |
| `GET` | `/auth/sessions/` | user | Your signed-in devices, with `current` marking this one |
| `DELETE` | `/auth/sessions/{id}/` | user | `{password}` → 204; signs that device out |
| `POST` | `/auth/sessions/end-others/` | user | `{password}` → `{ended}`; signs out every other device |
| `GET` | `/auth/2fa/` | user | `{enabled, recovery_codes_left}` |
| `POST` | `/auth/2fa/setup/` | user | `{password}` → `{secret, otpauth_uri}` |
| `POST` | `/auth/2fa/confirm/` | user | `{code}` → `{recovery_codes}` plus a new session; other devices signed out |
| `POST` | `/auth/2fa/disable/` | user | `{password, code}` → 204 |
| `POST` | `/auth/2fa/recovery-codes/` | user | `{password, code}` → `{recovery_codes}`; the old ones stop working |
| `GET` | `/tenants/` | user | Tenants the user belongs to (with role) |
| `POST` | `/tenants/` | user | `{slug, name}` creates a tenant; the caller becomes owner; onboarding is queued |
| `GET` | `/tenant/current/` | none | `{tenant, name}` for this host or `X-Tenant`; `null` on the main site |
| `GET` | `/tenant/theme/` | none | The tenant's theme |
| `PATCH`/`PUT` | `/tenant/theme/` | owner/admin | Update colours, `logo_url`, `font_family` |
| `POST` | `/tenant/close/` | owner | `{slug, password}` → 204; closes the tenant for everyone |
| `GET` | `/tenant/export/` | owner | All of the tenant's data as a JSON download |
| `GET` | `/tenant/plan/` | member | `{plan, label, usage: {members, projects, webhooks: {used, limit}}}` |
| `GET` | `/tenant/security/` | admin | `{require_two_factor, members_without_two_factor}` |
| `PATCH` | `/tenant/security/` | owner | `{require_two_factor, code}`; needs two-factor on for the owner |
| `GET` | `/members/` | member | Members of the tenant, with roles |
| `GET` | `/members/export/` | owner/admin | the member list as CSV, logged as `member.exported` |
| `GET` | `/invitations/` | owner/admin | Pending invitations to this tenant |
| `POST` | `/invitations/` | owner/admin | `{user, role?}` invites a username or email address |
| `DELETE` | `/invitations/{id}/` | owner/admin | Withdraws an invitation |
| `GET` | `/me/invitations/` | user | Invitations addressed to me, from any tenant |
| `POST` | `/me/invitations/{id}/accept/` · `decline/` | user | Join the tenant, or say no |
| `GET` | `/invite-links/` | owner/admin | Invite links, with uses and expiry |
| `POST` | `/invite-links/` | owner/admin | `{role?, expires_in_days?, max_uses?, allowed_domain?}`; the reply's `url` is shown once |
| `DELETE` | `/invite-links/{id}/` | owner/admin | Revokes a link (admin links: owners only) |
| `GET` | `/join/{token}/` | anyone | Where a link leads: tenant name, role, domain |
| `POST` | `/join/{token}/` | user | Join through the link; 400 `domain_mismatch`, 403 when the plan is full |
| `PATCH` | `/members/{id}/` | owner/admin | `{role}` changes a role |
| `DELETE` | `/members/{id}/` | owner/admin, or self | Removes a member, or leaves the tenant |
| `GET` | `/audit/?action=&actor=&since=&before=&page_size=` | owner/admin | The tenant's audit log, newest first; follow `next` (a cursor) for older pages |
| `GET` | `/audit/export/?action=&actor=&since=&before=` | owner/admin | The same events as a CSV download |
| `GET` | `/audit/actions/` | owner/admin | Every action the log records, `[{value, label}]` |
| `GET` | `/api-keys/` | member | Your keys here (owners and admins: everyone's) |
| `POST` | `/api-keys/` | member | `{name, read_only?, expires_in_days?}` → the key, shown once |
| `PATCH` | `/api-keys/{id}/` | member (own keys) | `{name}`: renames it; the key itself keeps working |
| `DELETE` | `/api-keys/{id}/` | member | Revoke your key (owners and admins: any key) |
| `GET` | `/webhooks/` · `/webhooks/events/` | owner/admin | The tenant's webhook endpoints · the event types they can ask for |
| `POST` | `/webhooks/` | owner/admin | `{url, description?, events?}` → the endpoint with its `secret`, shown once |
| `PATCH`/`DELETE` | `/webhooks/{id}/` | owner/admin | Change (`url`, `description`, `events`, `is_active`) or remove |
| `POST` | `/webhooks/{id}/rotate-secret/` · `ping/` | owner/admin | `{secret}` · sends a test event → 202 |
| `GET` | `/webhooks/{id}/deliveries/?status=&page_size=` | owner/admin | Deliveries, newest first; follow `next` (a cursor) for older pages |
| `POST` | `/webhooks/{id}/deliveries/{delivery_id}/redeliver/` | owner/admin | Send a finished delivery again → 202 |
| `GET` | `/projects/?status=&search=&ordering=&page=` | member | Paginated list of the tenant's projects |
| `POST` | `/projects/` | member | Create (`name` is unique per tenant, case-insensitive). Takes `Idempotency-Key` |
| `GET`/`PATCH`/`PUT` | `/projects/{id}/` | member | Read or update; another tenant's id returns 404. Sends an `ETag`; honours `If-Match` (412 when stale) and `If-None-Match` (304) |
| `DELETE` | `/projects/{id}/` | owner of project or tenant admin | Move to the trash; honours `If-Match` |
| `POST` | `/projects/import/` | member | `{csv, dry_run?}`: make projects from CSV, all or none |
| `GET` | `/projects/export/` | member | the filtered list as CSV, in the importer's columns |
| `POST` | `/projects/bulk/` | member (trash, restore: owner of each project or admin) | `{ids, action: set_status\|trash\|restore, status?}` for up to 100, all or nothing |
| `GET` · `POST` | `/projects/{id}/comments/` | member | Comments, oldest first (cursor) · `{body}` → 201 |
| `PATCH` · `DELETE` | `/projects/{id}/comments/{cid}/` | author (delete: also admin) | `{body}` · 204; an admin's delete is logged |
| `GET` · `PATCH` | `/auth/preferences/` | user | `{mentions, due_reminders}`: which optional mails I get |
| `POST` | `/auth/unsubscribe/` | — | `{token}` from the mail (or `?token=`): turn that kind off |
| `GET` | `/me/notifications/` · `/me/notifications/unread/` | user | My inbox, newest first (cursor) · `{unread}` |
| `POST` | `/me/notifications/read/` | user | `{ids?}` → `{unread}`; no ids marks all read |
| `GET` | `/projects/trash/?page=` | member | Projects in the trash, with `deleted_by` and `purge_at` |
| `POST` | `/projects/{id}/restore/` · `purge/` | owner of project or tenant admin | `{name?}` takes it out of the trash (409 if the name is taken) · delete it for good |
| `POST` | `/projects/{id}/owner/` | owner of project or tenant admin | `{user}`: give it to another active member |
| `POST` | `/projects/{id}/duplicate/` | member | `{name?}`: a new active copy, owned by you |
| `GET` | `/projects/{id}/history/` | member | What happened to the project, newest first (by cursor) |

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

The full, typed contract is in the OpenAPI schema. With the stack running, open
<http://localhost:8080/api/docs/>, click **Authorize**, and paste an access token and a
tenant slug.

Error bodies are DRF's usual `{"detail": ...}` or `{field: [errors]}`. Authentication
failures specific to tenancy also include a `code`: `tenant_mismatch`, `no_tenant_claim`
or `membership_revoked`.

## Production settings

With `DJANGO_DEBUG=0` the settings refuse to start without `DJANGO_SECRET_KEY`, mark
cookies `Secure`, and read the HTTPS options from the environment. A typical deployment
behind a TLS-terminating load balancer sets:

```bash
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<50+ random characters>
DJANGO_ALLOWED_HOSTS=.example.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://example.com,https://*.example.com
DJANGO_BEHIND_TLS_PROXY=1        # trust X-Forwarded-Proto from the proxy
DJANGO_SSL_REDIRECT=1
DJANGO_HSTS_SECONDS=31536000     # start lower (e.g. 3600) until HTTPS is proven
DJANGO_NUM_PROXIES=1
CACHE_URL=redis://redis:6379/2
TENANT_BASE_DOMAIN=example.com
APP_URL=https://example.com      # where links in emails point
EMAIL_HOST=smtp.example.com      # plus EMAIL_PORT, EMAIL_HOST_USER, EMAIL_HOST_PASSWORD
DEFAULT_FROM_EMAIL="Example <no-reply@example.com>"
```

CI runs `manage.py check --deploy --fail-level WARNING` with these options, so a
settings change that weakens them fails the build. `SIGNUP_ENABLED=0` turns off
self-service sign-up for invite-only products.

The frontend image's nginx sends a strict Content-Security-Policy with the SPA (only
its own scripts, styles and API; tenant logos may be any http(s) image), plus
`X-Frame-Options`, `nosniff` and a referrer policy. Hashed assets are cached for a
year and `index.html` never, so a deploy is picked up at once. CI builds the images,
starts the whole compose stack and smoke-tests it through nginx, including a sign-up
whose confirmation mail must reach Mailpit through the Celery worker.

## Project layout

```
backend/
  config/        settings (env-driven), test settings, urls, Celery app,
                 request ids and log context (observability.py)
  tenancy/       Tenant, Membership, TenantTheme, scoped manager, context,
                 resolution middleware, permissions, members rules, plans and limits,
                 onboarding task,
                 seed_demo, row-level security (rls.py, db/postgresql/, checks.py)
  accounts/      JWT issuing (tenant claim), tenant-aware authentication, login/refresh/me
  audit/         audit log: model, record() (sends event_recorded), admin-only API,
                 retention task
  apikeys/       API keys: model, Api-Key authentication, API
  webhooks/      outgoing webhooks: endpoints, deliveries, signing, safe HTTP client
                 (net.py), retry and retention tasks
  idempotency/   Idempotency-Key for creates: stored answers, view mixin, prune task
  projects/      example tenant-scoped resource: model, API (ETags, trash),
                 periodic tasks
  tests/         pytest suite
frontend/
  src/theme/     applyTheme.js: theme → validated CSS variables
  src/api/       fetch client (bearer, X-Tenant, refresh-and-retry once)
  src/auth/      session store (tokens, tenant switching, theme loading)
  src/views/     Login, Sign-up, Projects (CRUD, search, paging), Members, Tenants,
                 Branding (live theme editor), Activity (audit log), Account,
                 API keys, Webhooks, Plan,
                 password reset and email confirmation pages
  src/router/    routes; Login and Projects ship in the first download (a
                 project's comments and history panels load when opened), every
                 other page is its own chunk (a stale one after a deploy
                 reloads the page once)
  tests/         vitest
```

## Testing

```bash
make test              # or, separately:
cd backend && pytest --cov   # SQLite in memory, Celery eager, coverage report
cd frontend && npm test
make lint              # ruff, plus ESLint and Prettier on the frontend
```

`tests/test_query_counts.py` measures the queries each list endpoint makes with a little
data and again with more: the counts must match, so an N+1 query fails the suite.

End-to-end tests drive the production build in Chromium through Vite's proxy, against a real
Django server with the demo data. They start both servers themselves and reset their
own database each run (a throwaway SQLite file unless `E2E_DATABASE_URL` is set):

```bash
cd frontend
npx playwright install chromium        # once
E2E_PYTHON=../backend/.venv/bin/python npm run test:e2e
```

They check that a new person can sign up, confirm their address from the email and
reset a forgotten password, move the account to a new address and change the password
(the backend writes mail to files the test reads), that one
sign-in reaches two tenants and the app re-themes on a switch, that
a project made in one tenant never shows in the other, that a token for one tenant is
refused for another, and that an invited person can accept and join, with the join
showing in the inviting tenant's activity log. CI runs them on PostgreSQL as an ordinary
role (created by the same init script docker compose uses), so row-level security is
on. An accessibility suite runs axe-core on every page, in two tenants' themes, and
fails on any WCAG 2.1 A or AA violation.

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
- **Invitations**: nobody joins without accepting; the same answer for known and unknown
  accounts; email never matches a username; expiry; someone else's invitation can't be
  accepted.
- **Members**: who may re-role and remove whom; the last-owner guard; a demoted
  admin loses rights on the next request even with an old token; a removed member is
  locked out at once.
- **Sign-up, logout and rate limits**: transactional sign-up, duplicate and weak-password
  rejection, single and all-device logout (including tokens the blacklist never saw),
  failure-only per-username limits across many IPs, and a separate refresh limit.
- **Row-level security** (PostgreSQL only): raw SQL and `all_tenants` see only the
  active tenant, cross-tenant inserts and updates fail, the setting follows tenant
  switches, survives savepoint rollbacks and reaches server-side cursors, connection
  errors are wrapped, and the system checks report a superuser connection or a table
  without a policy.
- **Audit log**: each action is recorded once, refused changes leave nothing, only
  changed theme fields are logged, admins-only reads, retention.
- **Query counts**: every list endpoint runs the same number of queries for 2 rows as for
  30, which catches N+1 regressions without hard-coding totals.
- **Tasks**: onboarding enqueued on commit, idempotency, seeding only the target
  tenant, the periodic archive job, the beat schedule, and `seed_demo`.

CI (`.github/workflows/ci.yml`) runs ruff, the backend suite against both SQLite and
PostgreSQL 16 (with a 95% coverage floor on the PostgreSQL run), a migrations-are-current check, OpenAPI schema
validation, Django's deploy checks, and ESLint, Prettier, the frontend tests and the
production build. Dependabot keeps pip, npm and GitHub Actions dependencies current.
`.github/workflows/audit.yml` checks for known advisories every Monday, and on any change
to the dependency files: `pip-audit` on the backend's runtime and test packages, and
`npm audit` on the frontend's lockfile. Run it by hand from the Actions tab too.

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
