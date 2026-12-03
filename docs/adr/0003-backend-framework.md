# ADR 0003 — Backend framework: Django vs FastAPI

- Status: **Proposed** (awaiting review)
- Date: 2026-07-12
- Decision owner: Mariah
- Related: [0001-mobile-stack](0001-mobile-stack.md), [schema/0001](../schema/0001-m1-m2-schema.md)

## Context

Backend language and datastore are fixed: **Python + Postgres**. The brief says
use FastAPI unless Django earns its weight, and to *argue* it rather than decide
silently. Two constraints dominate, both from the engineer profile:

- **She has never built a web backend** — no REST design, no auth/session/token
  systems, no ORM, no migrations. She must be able to debug this alone at 2am.
- **"Do not hand-roll auth."** This app holds bank credentials, medication logs,
  and possibly SSNs. Rolling your own password hashing / session management is
  exactly the class of thing that goes subtly wrong and becomes a breach.

The controls-engineer instinct is to reach for the small, explicit tool you can
see all of (FastAPI). That instinct is right in her domain. Here it cuts the
other way, and it's worth being explicit about why.

## Options

### FastAPI

- **What it is:** a thin, explicit async web framework. You assemble the rest —
  SQLAlchemy/SQLModel (ORM), Alembic (migrations), and an auth layer — yourself.
- **Strengths:** minimal magic; you see every wire; excellent for a
  well-scoped API when you already know backend patterns; async-first; great
  auto-generated OpenAPI docs.
- **Costs here:**
  - **Auth is yours to source.** "Don't hand-roll auth" with FastAPI means
    bolting on a managed provider (Clerk / Auth0 / Supabase Auth) or wiring
    `fastapi-users` + JWT yourself. Either is a new system to learn, and the
    managed route adds a vendor + monthly cost + a second identity store to
    reconcile with `users`/`circle_members`.
  - **No admin.** There's no built-in way to look at a real family's data to
    answer a support ticket or debug a corrupted state. You build screens or
    poke the DB by hand.
  - **You wire ORM + migrations + validation yourself.** More decisions, each a
    new thing to learn, before you write a single feature.

### Django + Django REST Framework (DRF)

- **What it is:** a batteries-included framework. Auth, ORM, migrations, an
  admin UI, and a mature REST layer (DRF) all ship first-party and are designed
  to work together.
- **Strengths here:**
  - **Auth is built in and battle-tested** — password hashing, sessions, tokens,
    permissions. Directly satisfies "don't hand-roll auth" with *zero* extra
    vendors. MFA (required for Admin per the brief) has well-trodden Django
    packages.
  - **The admin UI is a real operational asset.** A solo founder can inspect
    circles, members, and (carefully permissioned) records to debug and support
    real families without building internal tooling. This is worth a lot at M2
    when the first families are on it.
  - **ORM + migrations are first-party and integrated** — one system, one set of
    docs, migrations that you'll actually understand because they're generated
    from models you wrote.
  - **Fewer independent decisions** = fewer new things to master before shipping.
- **Costs:**
  - **More "magic."** Django does things implicitly; you trust more than you see.
    For someone who values understanding the whole system, that's real friction —
    but it's *learnable* magic with the best docs in the Python web world, and
    the payoff is not owning auth.
  - **Sync-first.** Django's async story is improving but less native than
    FastAPI's. **Not a constraint for this app** — it's CRUD over Postgres at
    family scale, not a high-concurrency streaming service.
  - **Row-Level Security (RLS) takes a bit of plumbing.** Django's ORM doesn't
    set the Postgres session variable our RLS policies need out of the box; we
    add middleware that runs `SET app.current_user_id` per request inside the
    request's DB transaction. Straightforward, and documented in the schema.

## The RLS point, made concrete (applies to either framework)

Our isolation model (schema §2) enforces `circle_id` scoping *in Postgres*, not
just in Python. Both frameworks need one piece of glue: per request, open the DB
transaction and `SET app.current_user_id = <uuid>` so the RLS policies resolve.
In Django that's a small middleware; in FastAPI it's a dependency. Neither gives
it for free, so this doesn't distinguish them — but it means the isolation test
suite (the "qualification campaign") is framework-independent and portable.

## Decision

**Adopt Django + Django REST Framework for the backend.**

The deciding factor is the intersection of the two hard constraints: *never
built a backend* + *must not hand-roll auth* + *maintains it solo*. Django
collapses the largest, riskiest, most security-sensitive piece (auth + user
management) into a first-party, battle-tested default, and throws in an admin UI
that materially helps a solo founder operate the thing. The cost — more implicit
behavior — is the price of not owning auth, and it's the most-documented magic in
Python. FastAPI's explicitness is genuinely nicer *once you know backends*; the
time to learn it here would be spent re-implementing what Django gives you, in
the one area (auth) where mistakes are breaches.

If this were a high-concurrency, mostly-stateless service, or if she already knew
web backends, I'd argue the other way. Neither holds.

## Consequences

- **Migrations:** Django migrations (not Alembic). Schema doc §7 assumes this.
- **Auth:** Django auth + DRF token/session auth; MFA via a maintained Django
  package for Admin roles.
- **RLS:** add request middleware to set `app.current_user_id`; keep the DB
  policies as the source of truth for isolation.
- **Admin:** enable Django admin early, but **lock it down** — it can see across
  circles by design, so it's staff-only, MFA-required, and audit-logged. Treat
  admin access itself as a privileged, logged action (it touches PHI).
- **Async:** accept sync views for M1–M4; revisit only if a real hotspot appears.

## Open / revisit

- If a specific endpoint later needs true async throughput (unlikely before
  payments webhooks in M5), we can run that piece differently or offload to a
  worker — a local exception, not a reason to reject Django now.
