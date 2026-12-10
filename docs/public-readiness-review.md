# Public launch readiness review

**Decision: Local code is prepared for a controlled release; the product is not yet cleared for open public signup, paid billing, or production promotion.** Critical legal, operational, privacy, credential-rotation, and provider facts still need owner evidence. This review does not authorize deployment or invitations.

## Fixed in this review

- Production frontend no longer silently sends API requests to a visitor's localhost when `NEXT_PUBLIC_API_URL` is missing. Non-production builds retain a local development default.
- Canonical URLs now use the configured application origin or the Vercel deployment origin. Preview/local builds default to noindex, and only a configured public origin produces sitemap entries. Authenticated/product pages receive `X-Robots-Tag: noindex` and stay out of the sitemap.
- Added a branded social share card and route-specific titles, descriptions, and canonicals for the primary public pages and skill listings.
- Content Security Policy now limits `connect-src` to the configured API origin and Plausible; `unsafe-eval` is limited to development. Added camera/microphone/geolocation denial. Existing inline-script allowance remains and needs a nonce-based follow-up review.
- Client error reporting no longer transmits exception text, stack traces, or route paths. It sends only a fixed error category; API rejects extra fields.
- Pipeline and earnings CSV exports now use authenticated bearer-token downloads with a refresh retry. The previous links sent no bearer token; pipeline URLs also repeated the API prefix in production.
- Public status page reports API reachability only, not internal database/worker readiness. Pricing no longer promises “free forever” or an absolute ranking guarantee, and the displayed price comes from the plan response.
- Subscription checkout now requires explicit `STRIPE_CHECKOUT_ENABLED`; production additionally requires `STRIPE_LIVE_CHARGES_ENABLED`. Both are false in the production example. Marketplace payments remain independently disabled.
- Privacy copy now separates browser site analytics from consented product events and describes the currently instrumented save/skip/external-click actions.
- Notifications now reads auth state from the SSR-safe auth store and applies its session cache after mount, removing browser-only state from the first hydration render.
- Free-plan usage is labeled as included access rather than an inactive subscription; paid plan status remains visible for paid accounts.
- Removed ineffective global Cache-Control overrides for Next.js immutable/image routes. Next.js owns those cache headers; the production build now completes without the related warning.

## Release blockers requiring external evidence or owner decisions

| Severity | Gate | Evidence still required |
|---|---|---|
| Critical | Operator identity and jurisdictions | Confirm legal contracting entity, registration jurisdiction, service regions, and qualified legal review of Terms, Privacy, cancellation/refund and data-rights copy. Current copy explicitly identifies this as incomplete. |
| Critical | Privacy and retention | Confirm provider list, processing locations/transfers, retention periods, deletion across backups/logs/analytics, and support process. Configure an approved product-event retention period and verify the scheduled purge on staging. |
| Critical | Production account and security | Verify domain/DNS/TLS, Vercel project, API origin, CORS and OAuth callbacks; run security review and rotate the credentials implicated by the earlier local-config diagnostic. Rotation has not been verified here. |
| Critical | User support and incident response | Verify the public support address is owned and monitored; name staffed support, privacy, moderation, on-call and incident owners with response hours and an exercised disable/rollback path. |
| High | Listing legitimacy and usefulness | Verify source licenses/terms for each enabled adapter and run a dated, authorized sample of up to 200 fresh listings for relevance, dead links, staleness, duplicates, budget uncertainty and attribution. Do not describe the preview pool as verified until measured. |
| High | Billing | Confirm account/provider eligibility, price/currency/tax, cancellation, refunds, invoicing, dispute and support procedures. Keep checkout flags off until the separate approval and sandbox/reconciliation gate passes. |
| High | Accessibility and browser quality | Run real-browser staging journeys with keyboard, screen reader, mobile layouts, auth, recovery, deletion, export, error/failure paths, and consent behavior. |
| High | CI and release integrity | Commit/review a clean release SHA; pass Node 22/Linux build, backend Python 3.12/Linux full tests, dependency/security review, migration/restore rehearsal, staging smoke and monitoring checks. |
| High | Secret incident | Rotate any applicable API/provider/OAuth/JWT/database credentials from the exposed local configuration and review logs/access. Never paste replacement values into this repository's public materials or chat. |

## Local verification

- Frontend: `npm run lint` passed; `npm test -- --reporter=dot` passed (23 files / 65 tests); `npm run build` passed on Next.js 16.3.4 and Node 26.13.1.
- Backend: the complete API suite passed (402 passed, 2 skipped); worker suite passed (9 passed). These local runs used the available Windows/Python 3.13.11 environment, not the release target Linux/Python 3.12 image.
- Alembic reports one migration head: `20261210_auth_security`.
- The test harness still prints React's `<html> cannot be a child of <div>` warning for the root-layout unit test; that test wrapper warning is not the live Notifications hydration error.
- An authenticated Chrome check of the Vercel site previously observed React error #418 on `/notifications`. The code fix is present locally and production build passes, but it has not been deployed or verified against the live Vercel build.
- No DB migration, staging deployment, production setting change, credential rotation, charge, payout, or user invitation was performed.
- Node 22/Linux CI build, Python 3.12/Linux backend tests, dependency/security review, migration and restore rehearsal, staging smoke, mobile/accessibility journeys, and production monitoring checks remain release gates.

## Public-facing copy and configuration

The Terms page lists `support@signaldesk.com`; ownership, mailbox delivery and legal operator identity have not been verified. The production example identifies a Vercel origin, but actual Vercel, DNS, TLS, CORS, OAuth callback, SMTP/Resend, and provider settings were not inspected. Missing frontend API configuration now fails visibly instead of silently targeting localhost.

**Next release scope:** a no-payment, invite-only discovery preview after legal/operator identity, support coverage, source review, fresh inventory sampling, credential rotation, staging restoration and CI evidence are supplied and explicitly approved by the release owner. Marketplace/payment flags remain off.
