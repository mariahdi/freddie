# ADR 0001 — Mobile stack

- Status: **Proposed** (awaiting review)
- Date: 2026-07-12
- Decision owner: Mariah
- Supersedes: none

## Context

Habbaday is an iOS-first mobile app (Android later, not never). The engineer is
expert in Python/C++/MATLAB and estimation/controls, and has **no** prior
JavaScript/TypeScript, Swift, Dart, or mobile experience. She maintains this
solo, on nights and weekends, and must be able to debug it alone.

Per the brief, the deciding weights, **in order**, are:

1. SDK availability for what the app requires — **Plaid, an ACH rail
   (Stripe Connect or Dwolla), and embedded payroll must all have first-class,
   maintained SDKs.** This is the first filter because it eliminates options
   fastest.
2. Solo maintainability by an engineer whose day job is elsewhere.
3. Learning curve from a Python/C++/MATLAB background, and transferability.
4. Time to a TestFlight build in front of real families.

## The SDK filter (done first, as instructed)

| Capability | React Native (Expo) | Native Swift (iOS) | Flutter |
|---|---|---|---|
| **Plaid Link** | ✅ Official `react-native-plaid-link-sdk` (v12.x), Plaid-maintained; runs under Expo via config plugin + Dev Client | ✅ Official LinkKit (Swift), first-party | ✅ Official `plaid_flutter`, Plaid-maintained |
| **Stripe (ACH via Connect)** | ✅ Official `@stripe/stripe-react-native`, first-class Expo support; ACH Direct Debit in PaymentSheet / `collectBankAccountForPayment` | ✅ Official `stripe-ios`, first-party, most complete | ⚠️ `flutter_stripe` is **partner/community**-maintained, not first-party |
| **Dwolla (ACH alternative)** | Server-side REST API; **no rich client SDK needed** on any framework (account linking is done via Plaid) | same | same |
| **Embedded payroll (Check / Gusto Embedded / Zeal)** | **Backend REST API + hosted/web components for all three.** No native mobile SDK exists for any framework — on mobile you render their hosted flows in a webview and drive the rest server-side | same (webview) | same (webview) |

**Two conclusions fall out of this table:**

1. **Embedded payroll does not differentiate the client stack.** None of Check,
   Gusto Embedded, or Zeal ships a native mobile SDK; you integrate them
   server-side (Python) and, where a UI is unavoidable, drop their hosted flow
   into a webview. This is identical work in RN, Swift, or Flutter. So payroll
   is an ADR 0002 problem, not a mobile-stack problem. (It *does* raise a
   separate red flag — see "Open question" below.)

2. **The filter comes down to Plaid + Stripe.** Both are first-class on RN and
   native iOS. On **Flutter, Stripe is only community-maintained** — for an app
   whose entire wedge is moving money, depending on a non-first-party payments
   SDK maintained by someone else is exactly the kind of single-point failure
   you don't want to discover at 2am after a breaking Stripe API change. That
   knocks Flutter down the list on criterion #1, before we even get to language.

## Options, against the remaining criteria

### Option A — Expo / React Native, iOS-first **(recommended)**

- **SDK (#1):** Best combined coverage. Plaid + Stripe both first-party. ACH,
  Apple Pay, bank linking all supported today.
- **Maintainability (#2):** Largest ecosystem of any option → the most Stack
  Overflow answers, the most AI-assistant training data, the most hireable if
  you ever bring in help. One codebase gets you Android later for near-free.
- **Learning curve (#3):** You learn JS/TS — new, but **transferable** (it's the
  lingua franca of web + tooling, and it's what Neo/youraria would use too). You
  do *not* learn Xcode/Swift build arcana.
- **TestFlight speed (#4):** Fastest. **EAS Build** compiles in the cloud and
  submits straight to TestFlight — no Mac build farm, no manual signing rituals.

**Failure modes (name them so they don't ambush you):**

- **The Expo Go trap.** Plaid and Stripe contain native code, so they do **not**
  run in the Expo Go sandbox app. You must use an **Expo Dev Client** (a custom
  dev build) and config plugins from day one. If you start in Expo Go you will
  hit a wall the moment you add Plaid. *Mitigation: `expo prebuild` + Dev Client
  from the first commit; never rely on Expo Go.*
- **Version coupling.** Each Expo SDK release pins specific compatible versions
  of `stripe-react-native` and friends. A careless upgrade breaks the native
  layer. *Mitigation: upgrade deliberately, pin versions, read the Expo SDK
  changelog before bumping.*
- **Two-layer stack traces.** A crash can originate in JS or in the native
  bridge; RN debugging is genuinely harder than a single-language native app.
  *Mitigation: Sentry from M1, keep the native surface area small, use the Dev
  Client's native logs.*
- **npm supply chain.** This app holds bank credentials; the npm dependency tree
  is a real attack surface. *Mitigation: minimal dependencies, committed
  lockfile, `npm audit` in CI, no casual `npm install` of unvetted packages.*

### Option B — Native Swift (iOS)

- **SDK (#1):** Best-in-class. Every provider's iOS SDK is first-party and most
  complete. If any single SDK edge case matters, it works here first.
- **Maintainability (#2):** Worse for you. Swift + Xcode + provisioning is a
  large surface for a solo non-mobile dev, and **Android would be a full second
  codebase** in a second language.
- **Learning curve (#3):** Steepest, and least transferable. Swift/Xcode
  knowledge doesn't carry to your web work.
- **TestFlight speed (#4):** Slower to first build (local Xcode signing), though
  fine once configured.
- **Pick this only if** you commit to iOS-only indefinitely and want maximum
  platform fidelity over velocity. That's not the stated trajectory.

### Option C — Flutter

- **SDK (#1):** Fails the filter as described — Stripe is community-maintained.
  For a payments-critical app, that's a disqualifier, not a footnote.
- **Learning curve (#3):** Dart is pleasant but a **dead-end skill** for you —
  it doesn't transfer to Neo/youraria or anything else in your world.
- Single codebase and good performance are real strengths, but they don't
  outweigh the payments-SDK risk here.

## Decision

**Adopt Expo / React Native, iOS-first, built as an Expo Dev Client (custom
dev build) — not the pure managed / Expo Go workflow — with EAS Build for
TestFlight.** Ship iOS first; keep the Android door open by not writing
iOS-only native modules unless forced.

Concretely, the M1 client baseline:

- Expo (Dev Client) + TypeScript + Expo Router
- `react-native-plaid-link-sdk` and `@stripe/stripe-react-native` via config plugins
- Sentry for crash/error reporting
- EAS Build + EAS Submit → TestFlight

## Consequences

- You will learn TypeScript. Budget for that; it's the tax, and it's a
  transferable one.
- "Expo managed vs bare" is settled in the middle: **Dev Client + config
  plugins** gives you native SDKs without owning the whole Xcode/Gradle project.
- Android is deferred, not designed out.
- Nothing here commits the money architecture — that's ADR 0002.

## Open question this surfaced (for ADR 0002, flagged now)

The standard embedded-payroll trio (Check, Gusto Embedded, Zeal) is built for
**business employers**. The research did **not** confirm first-class
**household-employer** support (the "nanny tax" case: withholding, FICA, W-2,
state SUTA at household thresholds — CA $750/qtr, NY/DC $500/qtr, federal FICA
$3,000/yr in 2026). The household-employer specialists are Care.com HomePay,
Poppins, Nest, SurePayroll; there are also nanny-tax **calculation** APIs
(e.g. NannyKeeper, all-50-states REST). Whether any of these can be the
**embedded partner of record** — carrying filing and W-2s under our app — is the
central unknown for M5 and must be resolved in `0002-payments-architecture.md`
before any payment code. It does not affect this mobile decision.

## Sources

- [Plaid Link — React Native | Plaid Docs](https://plaid.com/docs/link/react-native/)
- [plaid/react-native-plaid-link-sdk](https://github.com/plaid/react-native-plaid-link-sdk)
- [Stripe React Native SDK — Expo Documentation](https://docs.expo.dev/versions/latest/sdk/stripe/)
- [Accept an ACH Direct Debit payment (React Native) | Stripe](https://docs.stripe.com/payments/ach-direct-debit/accept-a-payment?payment-ui=mobile&platform=react-native)
- [Payroll API | Gusto Embedded](https://embedded.gusto.com/product/payroll-api)
- [Embedded Payroll APIs: Check vs Gusto vs Salsa vs Zeal — PayrollEx](https://payrollex.io/articles/embedded-payroll-apis.html)
- [Compare Dwolla vs Stripe Connect | G2](https://www.g2.com/compare/dwolla-vs-stripe-connect)
- [Nanny taxes: complete guide for 2026 — Care.com](https://www.care.com/hp/nanny-tax-guide/)
- [Nanny Tax API for developers — NannyKeeper](https://www.nannykeeper.com/developers)
