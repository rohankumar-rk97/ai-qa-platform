# TravelGPT / Voya — domain knowledge (narrative)

Companion to `travel_gpt.yaml`. The YAML holds **enumerable, deterministic** facts;
this file holds nuance. Both are product-owned.

## What TravelGPT is (and is not)

**Voya / TravelGPT** is an AI itinerary-planning SPA for TBO agents (TBOH / TBOI /
Classic Vacations). Agents chat (or upload / customize a template), get a multi-city
day-by-day itinerary, edit inventory, price with markup, share quotes, **prebook**,
then **Confirm & Push to Trips**.

It is **not** a replacement for HotelsNext / TripFE search-book flows. Booking
settlement after push lives in **Trips**. Do not invent hotel-search or trip-payment
cases inside TravelGPT unless AC/diffs touch those surfaces — use
`integration_repos` / `participates_in trips` and `CONTEXT_MISSING` when Trips
repos are absent from the run.

## Taxonomy used by M1

| Tier | Meaning | Matrix completion? |
|------|---------|-------------------|
| **Travel products** | Inventorable itinerary lines: hotel, sightseeing, transfer, flight, eurorail | Yes — primary scenario × each travel product when TGPT-INV-1 applies |
| **Booking add-ons** | Dining; agent markup/pricing | Targeted when pricing/share/edit dining is in scope — **not** full matrix |
| **Schema-only** | Custom breaks; comments on share | Grouped/targeted when AC/code references them |
| **Candidates** | Live events, luxury | Never matrix-expand; emit `consider` gaps if AC touches them |

Prebook (Check Availability) explicitly covers **hotels, transfers, sightseeing**.
Flights/Eurorail are inter-city planning components — include them in edit/matrix
coverage when those drawers/APIs change, but do not assume they appear in the
prebook summary unless AC/code says so.

## Primary agent journey (standing flows)

1. **SSO** from HNext / platform login → TravelGPT landing → Home/Discover  
2. **Create New with AI** → Chat → secondary inputs (guests, dates, optional flights) → Generate  
3. **Processing** → Playground itinerary (edit / DnD / Ask AI)  
4. **Check Availability** (prebook) → resolve unavailables → countdown  
5. **Confirm & Push to Trips** → TripFE booking journey  

Parallel paths: **template customize**, **upload itinerary** (feature-gated),
**OnBehalfAgency** (admin selects agency + member, then same planning/push path).

## OnBehalfAgency

Admin `/admin` flow supports agency search by **name** and by **AccountCode**.
Results display `AgencyName (AccountCode)`. After Proceed, planning runs in the
selected agency context. Standing id: `TGPT-ONBEHALF`. Story AB#166825 is the
reference for account-code search + display; keep name-based search as regression
when account-code path changes.

## Automation anchors (do not cite frameworks in M1 plans)

Playwright suite (TTL-QA/tbo-playwright-automation): `apps/travelgpt`,
`tests/tbo_holidays/travelgpt` — chat/new-flow E2E, playground edits (hotel/
sightseeing/transfer), check availability + push, OnBehalf search/display/push E2E,
LLM regression, My Trips / listing (some listing/search paths marked deprecated).

API suite (TTL-QA/tbo-api-automation): `voya_*` domains — auth, planning_sessions,
hotels, site_seeing, transfers, flights/trains, booking (prebook/push), quotes,
comments, user_assets, luxury/CMS, utilities.

Use these only as **domain coverage hints** when deriving standing scenarios —
M1 output stays surface-agnostic (`ui` / `api`).

## Brands / platforms

Catalog lists `tbo_holidays`, `classic_vacations`, and `tboi`. Shared voya code
fans out across brands; Classic Vacations often runs via cvprod/cvlab env with
the same TBO_HOLIDAYS platform entry in Playwright. Prefer brand-agnostic
standing cases unless AC names a brand-specific rule.

## Maintenance

Update `travel_gpt.yaml` (and bump `version`) when product taxonomy or standing
invariants change — not per story. Keep candidates out of `travel_products`
until product confirms them for matrix coverage.
