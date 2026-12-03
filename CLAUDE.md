# Habbaday — project brief (source of truth)

Mobile app for families coordinating care for a loved one. Three things no single
competitor does together: **Coordination** (tasks, meds, appointments, journal
across caregivers and recipients), **Team** (family roles + professional
providers), and **Money** — the wedge: tracking what care costs, splitting it,
and *paying the people who do the work*. Competitors (CaringBridge, Lotsa
Helping Hands, ianacare, Kin) do coordination and some team; **none do money.**

`care-app-prototype.html` is the clickable prototype — a spec for *what screens
exist*, not production code, and **wrong about payment rails** (see Payments).

## Who's building this

Senior GNC engineer. Expert: Python, C/C++, MATLAB/Simulink, estimation &
control (EKF, LQR, SISO/MIMO stability, state-space, covariance tuning), 6-DOF
sim, Monte Carlo, V&V, Git. **No prior exposure:** mobile dev, JS/TS, web
backends, databases, cloud/DevOps beyond Netlify, payments/fintech/compliance.
Built **Nominal** (nominalmoney.netlify.app) — a Kalman-filter expense tracker;
directly relevant to the estimator.

**In her domain: be terse, precise, assume expertise. Outside it (mobile, TS,
SQL, auth, deploy, payments): teach — the why, the failure modes, no black
boxes.** She maintains this solo and debugs it alone at 2am.

## The estimator (the differentiator — hers)

The Money tab projects spend with a warning. **Do not draw a naive linear
extrapolation.** Care cost is noisy, non-stationary, with structural breaks
(rate changes, new meds, hospitalizations). Use a **state-space estimator**
producing a projection **with a covariance envelope** — "$3,400 ± $600, with
meaningful probability of blowing August's budget," not a bare mean. Design the
money data model so this is natural, not bolted on (clean categorized time
series). Don't implement until the data model can feed it; don't design a data
model that forecloses it.

## Brand & voice

Name **Habbaday** ("habba day" not "have a good day" — takes the pressure off
the day being good). **The name never appears in the UI** — icon/store/invites
only. The app says "Good morning," not "Habbaday."

- **Warm on care surfaces, plain on money surfaces.** Journal/tasks/onboarding
  warm ("How'd today go?", "However it went is fine."); anything with dollars
  is precise, neutral, uncharming.
- Never tell a caregiver their day should be good (there's a "Hard day" state).
- No exclamation marks in system copy. No confetti. Sentence case everywhere.

## Stack

- **Backend: Python + Postgres** (chosen). FastAPI vs Django — argue it, don't
  decide silently (see ADR 0003, pending). Postgres is new to her — explain
  schema, migrations, indexes, when a query hurts.
- **Mobile: Expo / React Native, iOS-first** — decided in
  [ADR 0001](docs/adr/0001-mobile-stack.md).

## Users & access model

- **Circle** = unit of tenancy: one care recipient set + the people around them.
  A user can belong to several circles.
- **Care recipients** are records, not users. They don't log in.
- **Caregivers** are users with a role **scoped per circle**: **Admin** (full,
  incl. money + members), **Caregiver** (coordination/journal/meds/appts; sees
  costs, can't move money), **Viewer** (read-only).
- **Providers** are records, and payee entities when paid. No accounts in v1.
- **Enforce circle scoping at the database row level.** The access-control test
  suite is treated like a fault-detection campaign — not done until you've tried
  to break it. See [schema §2](docs/schema/0001-m1-m2-schema.md).

## Data model

Get schema review before endpoints. Two rules: **anything clinical is
append-only** (a dose is superseded with reason + author, never edited/deleted —
flight telemetry, not a mutable record); **everything is attributed** (who did
it, when). `expenses` = clean categorized time series for the estimator.
Proposed: [docs/schema/0001-m1-m2-schema.md](docs/schema/0001-m1-m2-schema.md).

## Payments (read before any payment code — the prototype is wrong here)

1. **Venmo & Zelle are not rails** (no usable third-party API). Keep only as a
   "mark as paid externally" bookkeeping note; the app doesn't move that money.
2. **This is payroll, not payments.** A family-directed aide is usually a
   **household employee** (nanny tax): withholding, FICA, W-2, SUTA, sometimes
   workers' comp. Don't ship "pay your aide" that ignores classification.
3. **Never take custody of funds** (money-transmitter licensing). Architect so
   funds move **directly family bank → payee bank**, licensed partner of record.
4. **Apple's 30% doesn't apply** — real-world services, normal rails, not IAP.

Stack to confirm in `docs/adr/0002-payments-architecture.md` (before any impl):
Plaid (linking) + Stripe Connect or Dwolla (ACH) + embedded payroll (Check /
Zeal / Gusto Embedded) for tax/filing/W-2. **Open risk (from ADR 0001): the
standard embedded-payroll trio targets business, not household, employers — the
household-employer partner of record is unresolved.**

## Security & privacy

Holds med schedules, symptom/BP logs, mental-health-adjacent journals, bank
creds, possibly SSNs. Likely **not** HIPAA-covered as D2C, but confirm with
counsel; changes with any provider/insurer integration. Encrypt at rest and in
transit; never log PHI or payment identifiers; full audit trail on clinical &
financial access; MFA required for Admin; build the deletion path now.

## Build order

- **M1 Foundations** — mobile ADR, Postgres schema, auth, circle+role with
  row-level enforcement, and the isolation test suite (most important code here).
- **M2 Coordination** — tasks, meds (append-only dosing), appointments, journal
  w/ mood + structured observations. Shippable on its own.
- **M3 Team + documents** — providers, roles, document storage by category.
- **M4 Money, read-only** — expenses, categorization, budget vs actual, **the
  estimator** (covariance envelope). No money moves. Zero regulation.
- **M5 Money, live** — Plaid, payee onboarding, ACH, embedded payroll. Only
  after 0002 is reviewed by a fintech attorney and a household-employment
  attorney. **Get M2 in front of real families before writing M5.**

## How we work

- Ask before anything hard to reverse; don't ask before naming a variable.
- Real trade-offs get an ADR in `docs/adr/`, not a silent decision.
- Access-control and medication-audit tests are not "later."
- If something in this brief is wrong, say so.
