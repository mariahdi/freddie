# Schema proposal — M1–M2 (+ expenses forward-design)

- Status: **Proposed** (awaiting review — do not implement yet)
- Date: 2026-07-12
- Scope: M1 (foundations: users, circles, roles, row-level isolation) and
  M2 (coordination: tasks, meds, appointments, journal). Plus the `expenses`
  time series designed forward so the M4 estimator isn't bolted on.

This is written to be reviewed, not run. Where something is new to you
(Postgres-specific), there's a short **why** — because you'll be debugging this
alone.

---

## 0. Conventions and the three load-bearing rules

**Money is integer cents, never float.** `amount_cents BIGINT`. Floats can't
represent 0.10 exactly; summing them drifts. You know this instinct from
fixed-point vs floating-point in flight code — same reason. Formatting to
dollars happens in the client, never in storage.

**Every row is attributed and timestamped.** `created_by uuid`, `created_at
timestamptz default now()`. Half this app's emotional value is "someone showed
up" — the data model has to be able to prove who and when. `timestamptz` (not
`timestamp`) so we store an absolute instant, not a wall-clock string.

**Every tenant-scoped row carries `circle_id`, and isolation is enforced in the
database, not just the app.** See §2. A missing `WHERE circle_id = …` is one
family's medical history leaking to a stranger; we don't want that guarded only
by application politeness.

**Primary keys are UUIDs** (`uuid primary key default gen_random_uuid()`).
Why not auto-increment integers: sequential IDs are guessable and enumerable
(`/circles/1`, `/circles/2`…) — a cross-tenant enumeration risk. UUIDs aren't
guessable and don't leak how many circles exist.

**Enums**: use Postgres `enum` types (or a `text` + `CHECK` constraint) for
fixed vocabularies (roles, moods, categories). A typo'd role string is a
security bug; the type makes it impossible to insert one.

---

## 1. Core tenancy — M1

```sql
create table users (
  id            uuid primary key default gen_random_uuid(),
  email         citext unique not null,      -- citext = case-insensitive text
  full_name     text not null,
  phone         text,
  mfa_enabled   boolean not null default false,
  created_at    timestamptz not null default now()
);

create table circles (
  id            uuid primary key default gen_random_uuid(),
  name          text not null,               -- "The Harris family"
  created_by    uuid not null references users(id),
  created_at    timestamptz not null default now()
);

create type circle_role as enum ('admin', 'caregiver', 'viewer');

create table circle_members (
  id            uuid primary key default gen_random_uuid(),
  circle_id     uuid not null references circles(id) on delete cascade,
  user_id       uuid not null references users(id) on delete cascade,
  role          circle_role not null,
  invited_by    uuid references users(id),
  created_at    timestamptz not null default now(),
  unique (circle_id, user_id)                -- a user has exactly one role per circle
);

-- care recipients are RECORDS, not users. They never log in.
create table care_recipients (
  id            uuid primary key default gen_random_uuid(),
  circle_id     uuid not null references circles(id) on delete cascade,
  name          text not null,
  relationship  text,                        -- "Grandmother"
  care_type     text,                        -- "Home care" / "Memory care" / ...
  dob           date,
  created_by    uuid not null references users(id),
  created_at    timestamptz not null default now()
);
```

Note `circle_members.unique(circle_id, user_id)` and the `circle_role` enum —
these two constraints are the backbone of the access model. A user is `admin`
in one circle and `viewer` in another; role is **per circle**, never global.

---

## 2. Row-level isolation — the qualification-campaign part

**What Row-Level Security (RLS) is:** a Postgres feature where you attach a
policy to a table, and Postgres itself appends a `WHERE` clause to *every* query
against that table — invisibly, at the engine level. Even if application code
forgets the filter (or is tricked into dropping it), the database still returns
only rows the current user is allowed to see. It's defense-in-depth: the app
filters *and* the database filters, so a single mistake isn't a breach.

**How we drive it:** each request opens a DB session and sets a session variable
to the authenticated user, e.g. `SET app.current_user_id = '<uuid>'`. Policies
reference it.

```sql
alter table care_recipients enable row level security;

create policy cr_isolation on care_recipients
  using (
    circle_id in (
      select circle_id from circle_members
      where user_id = current_setting('app.current_user_id')::uuid
    )
  );
```

The same policy shape repeats on every tenant-scoped table (tasks, medications,
appointments, journal_entries, expenses, …). Write-side policies (`with check`)
additionally forbid *inserting* a row into a circle you don't belong to.

**The test suite the brief calls "the most important code in this project":**
treat it like a fault-detection campaign, not a unit test. It should, at minimum,
prove — as user A in circle A, with a live DB and RLS on —

- cannot `SELECT` any row (task, med, appointment, journal, expense, recipient,
  member) belonging to circle B, by any endpoint;
- cannot `INSERT`/`UPDATE`/`DELETE` into circle B;
- cannot escalate their own role;
- a `viewer` cannot write; a `caregiver` cannot move money;
- and — the adversarial part — cannot do any of the above via a crafted filter,
  a leaked UUID, or a nested/related-object read (e.g. reading circle B's
  journal *through* a shared provider). Try to break it on purpose.

Row-level enforcement means these tests exercise the DB policy, not just Python.

---

## 3. Coordination — M2

```sql
create table tasks (
  id                uuid primary key default gen_random_uuid(),
  circle_id         uuid not null references circles(id) on delete cascade,
  care_recipient_id uuid references care_recipients(id) on delete set null,
  title             text not null,
  due_at            timestamptz,
  assigned_to       uuid references users(id),
  status            text not null default 'open',   -- open | done
  completed_by      uuid references users(id),       -- attribution
  completed_at      timestamptz,
  created_by        uuid not null references users(id),
  created_at        timestamptz not null default now()
);

create table medications (
  id                uuid primary key default gen_random_uuid(),
  circle_id         uuid not null references circles(id) on delete cascade,
  care_recipient_id uuid not null references care_recipients(id) on delete cascade,
  name              text not null,           -- "Metformin 500mg"
  purpose           text,                    -- "Diabetes · with dinner"
  schedule          jsonb,                   -- structured dosing schedule
  active            boolean not null default true,
  created_by        uuid not null references users(id),
  created_at        timestamptz not null default now()
);
```

### 3a. Medication events — **append-only clinical telemetry**

A logged dose is **never edited or deleted**. Think flight telemetry: you don't
overwrite a bad sample, you record a correction that supersedes it, and both
stay in the record. If a family disputes whether Grandma got her evening
Metformin, this log has to be trustworthy.

```sql
create type med_event_type as enum ('administered', 'skipped', 'refused', 'correction');

create table medication_events (
  id             uuid primary key default gen_random_uuid(),
  circle_id      uuid not null references circles(id) on delete cascade,
  medication_id  uuid not null references medications(id),
  event_type     med_event_type not null,
  scheduled_for  timestamptz,               -- the dose this refers to
  occurred_at    timestamptz not null default now(),
  performed_by   uuid not null references users(id),   -- who logged it
  -- supersession, never mutation:
  supersedes     uuid references medication_events(id),
  reason         text,                      -- required when event_type='correction'
  created_at     timestamptz not null default now()
);
```

**Enforcing append-only** — two layers, teach yourself both:

1. **Privilege:** the app's DB role gets `SELECT, INSERT` on this table but **not
   `UPDATE`/`DELETE`**. `GRANT SELECT, INSERT ON medication_events TO app_role;`
   The database refuses mutation regardless of what the code asks.
2. **Trigger backstop** (belt and suspenders):

```sql
create function forbid_mutation() returns trigger as $$
begin
  raise exception 'medication_events is append-only';
end;
$$ language plpgsql;

create trigger med_events_immutable
  before update or delete on medication_events
  for each row execute function forbid_mutation();
```

A correction is a new row with `event_type='correction'`, `supersedes = <old id>`,
and a `reason`. Reads reconstruct current truth by ignoring superseded rows.

```sql
create table appointments (
  id                uuid primary key default gen_random_uuid(),
  circle_id         uuid not null references circles(id) on delete cascade,
  care_recipient_id uuid not null references care_recipients(id) on delete cascade,
  provider_id       uuid references providers(id),
  title             text not null,
  starts_at         timestamptz not null,
  location          text,
  transport_by      uuid references users(id),   -- "Vanessa driving"
  created_by        uuid not null references users(id),
  created_at        timestamptz not null default now()
);

create type journal_mood as enum ('good', 'okay', 'hard');

create table journal_entries (
  id                uuid primary key default gen_random_uuid(),
  circle_id         uuid not null references circles(id) on delete cascade,
  care_recipient_id uuid not null references care_recipients(id) on delete cascade,
  author            uuid not null references users(id),
  entry_date        date not null,
  mood              journal_mood,
  body              text,
  observations      jsonb,   -- structured: {"bp":"122/78","pain":6,"appetite":"good"}
  created_at        timestamptz not null default now()
);
```

On `observations`: it's `jsonb` so the *shape* can evolve (BP today, glucose
later) without a migration per field — but the common vitals (BP, pain score)
should be **promoted to real typed columns** the moment the estimator or trend
charts need to query them, because you can't put a good index on an arbitrary
JSON blob (see §6). Start jsonb, promote on demand.

---

## 4. Providers and payees (records now, money later)

```sql
create type provider_kind as enum ('physician', 'aide', 'therapist', 'other');

create table providers (
  id                uuid primary key default gen_random_uuid(),
  circle_id         uuid not null references circles(id) on delete cascade,
  name              text not null,
  kind              provider_kind not null,
  specialty         text,                    -- "Neurologist"
  org               text,                    -- "Howard Univ. Hospital"
  phone             text,
  created_by        uuid not null references users(id),
  created_at        timestamptz not null default now()
);

-- a provider linked to a specific recipient (Dr. Johnson → Grandpa Earl)
create table provider_assignments (
  id                uuid primary key default gen_random_uuid(),
  provider_id       uuid not null references providers(id) on delete cascade,
  care_recipient_id uuid not null references care_recipients(id) on delete cascade,
  unique (provider_id, care_recipient_id)
);
```

`payees`, `payments`, `payment_events` are **deferred to M5** and will be
designed in `0002-payments-architecture.md`. They are named here only so the
`expenses` foreign keys below have somewhere to point later (`payee_id` stays
nullable until then). We are **not** designing money movement in this doc.

---

## 5. `expenses` — the clean time series the estimator depends on

This is the one table designed *forward*. M4's estimator is a state-space model
over the family's spend producing a projection **with a covariance envelope**.
For that to be natural rather than bolted on, the raw data must be a clean,
categorized, evenly-resamplable time series — and, critically, it must let us
separate **known deterministic changes** (an aide's rate goes up Aug 1) from
**stochastic process noise** (spend wobbles month to month).

```sql
create type expense_category as enum (
  'home_aide', 'live_in_care', 'medical', 'therapy',
  'medication', 'medicare', 'insurance', 'other'
);

create type expense_source as enum ('manual', 'plaid', 'payroll', 'import');

create table expenses (
  id                uuid primary key default gen_random_uuid(),
  circle_id         uuid not null references circles(id) on delete cascade,
  care_recipient_id uuid references care_recipients(id) on delete set null, -- null = circle-level
  payee_id          uuid,                    -- FK added with payees in M5
  category          expense_category not null,
  amount_cents      bigint not null check (amount_cents >= 0),
  currency          char(3) not null default 'USD',
  incurred_on       date not null,           -- the event date (drives the time series)
  -- insurance vs out-of-pocket split, both integer cents:
  out_of_pocket_cents bigint not null default 0,
  insurance_cents     bigint not null default 0,
  source            expense_source not null default 'manual',
  recurrence_id     uuid,                    -- groups a recurring series (see §5a)
  note              text,
  created_by        uuid not null references users(id),
  recorded_at       timestamptz not null default now(),  -- when we learned of it
  created_at        timestamptz not null default now()
);
```

Two timestamps on purpose: `incurred_on` is *when the cost happened* (the
measurement time for the filter); `recorded_at` is *when it entered the system*
(so late-arriving data — a bill logged three weeks after the fact — doesn't
silently corrupt the series; the estimator can account for reporting lag).

### 5a. Rate schedules — known structural breaks as control inputs, not noise

The prototype's headline is *"live-in aide rate increase adds $640 above plan
in August."* That is **not** something the estimator should have to *infer* from
noisy residuals after the fact — it's a **known, dated, deterministic input**.
Modeling it as process noise would both smear the covariance envelope and delay
the warning. Modeling it as a scheduled step gives you an exact projected mean
with tight bounds and a warning the moment the rate is entered.

So store known recurring costs and their scheduled changes explicitly:

```sql
create table rate_schedules (
  id                uuid primary key default gen_random_uuid(),
  circle_id         uuid not null references circles(id) on delete cascade,
  payee_id          uuid,                    -- the aide, once payees exist
  care_recipient_id uuid references care_recipients(id),
  category          expense_category not null,
  amount_cents      bigint not null,         -- the rate
  period            text not null,           -- 'monthly' | 'weekly' | 'per_session'
  effective_from    date not null,
  effective_to      date,                    -- null = open-ended; set when superseded
  created_by        uuid not null references users(id),
  created_at        timestamptz not null default now()
);
```

A rate change = close the old row (`effective_to`) and insert a new one
(`effective_from = 2026-08-01`). The estimator reads `rate_schedules` as the
**deterministic control term u(t)** in the process model, and reads `expenses`
as the **noisy measurements y(t)**. Residuals are then true innovation against a
model that already knows about the August step — exactly the structure you tune
process/measurement noise against, and compare against a 3σ envelope.

This is the hook the brief means by "design the money model so the estimator is
natural, not bolted on." The data model gives you: evenly resamplable measured
spend (`expenses.incurred_on` + `category` + `amount_cents`), a reporting-lag
guard (`recorded_at`), and a clean separation of deterministic scheduled changes
(`rate_schedules`) from stochastic variation. Nothing here forecloses the model;
it feeds it.

---

## 6. Indexes and where a query will hurt

An index is a sorted lookup structure so Postgres can *seek* to matching rows
instead of scanning the whole table. Without one, a filter is a **sequential
scan**: Postgres reads every row. Fine at 100 rows, a latency and cost problem
at 100k, and — because *every* query is scoped by `circle_id` — the single most
important index is on `circle_id`.

```sql
create index on circle_members (user_id);                 -- RLS policy lookups
create index on tasks (circle_id, due_at);
create index on medication_events (circle_id, medication_id, occurred_at);
create index on appointments (circle_id, starts_at);
create index on journal_entries (circle_id, entry_date);
-- the estimator's hot path: resample spend per circle/category over time
create index on expenses (circle_id, category, incurred_on);
create index on expenses (circle_id, incurred_on);
```

Rule of thumb: **if you filter or sort by a column, and the table will grow,
index it — leading with `circle_id`** since it's in every query. You can verify
a query isn't doing a seq scan with `EXPLAIN ANALYZE <query>` — the SQL
equivalent of profiling a hot loop.

---

## 7. Migrations (new to you — the short version)

A migration is a versioned, ordered script that changes the schema (add a table,
add a column) and is checked into git, so the database's shape is reproducible
and reviewable like code — never hand-edited in a GUI. Pick per the backend
decision (see the open question below): **Alembic** if FastAPI, **Django
migrations** if Django. Either way: one migration per logical change, committed
with the code that needs it, and runnable forward on a fresh database to
reproduce production exactly.

---

## Open question blocking implementation: FastAPI vs Django

The brief says use FastAPI unless Django earns its weight, and to argue it, not
decide it silently. Short version of the trade-off, for a solo engineer who has
never built a backend and must not hand-roll auth:

- **Django + DRF** — batteries included: a real **auth system**, an **admin UI**
  (hugely useful for support/debugging real families' data without writing
  screens), ORM, and migrations, all first-party. Cost: more "magic" to learn to
  trust. RLS still layers underneath.
- **FastAPI** — explicit, small, and closer to how you think (you see every
  wire), but you assemble auth (via a managed provider — Clerk/Auth0/Supabase —
  *not* hand-rolled), SQLAlchemy/SQLModel, and Alembic yourself.

**My recommendation: Django + DRF for M1**, precisely because "don't hand-roll
auth" and "solo, debugging at 2am" both point at batteries + a built-in admin.
But this is your call and deserves its own ADR (0003). It changes which
migration tool and auth layer the code above assumes, so **it should be settled
before I write endpoints.**

---

## What I need from you to proceed

1. Sign-off (or redlines) on this schema.
2. The FastAPI-vs-Django decision (or tell me to write ADR 0003 arguing it in full).
3. Confirmation that `expenses` + `rate_schedules` matches how you'd want to feed
   the estimator — you know that model better than I do; if the state/measurement
   split wants different structure, this is the moment to change it.
