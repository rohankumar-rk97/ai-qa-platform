# Trips — domain knowledge (narrative)

Companion to `trips.yaml`. The YAML holds **enumerable, deterministic** facts;
this file holds nuance. Both are product-owned.

## Not everything in `ProductType` is a travel product

TripAPI's GraphQL `enum ProductType` lists every row type the system can store.
**Business taxonomy differs:**

| Tier | Meaning | Matrix completion? |
|------|---------|-------------------|
| **Travel products** | Real inventory: hotel, flight, sightseeing, transfer, car rental | Yes — primary scenario × each travel product |
| **Booking add-ons** | User-added at booking: insurance, trip planning fee | Targeted/grouped cases in payment/refund flows — **not** the travel-product matrix |
| **Schema-only line items** | Special request, amendment — modeled as ProductType but not travel | Grouped/targeted only when code/AC references them — **never** matrix-expanded like hotel/flight |

Bootstrap from schema gives you the **technical** enum; a product/QA owner **classifies**
each value into a tier and sets `schema_enum_value` to the exact GraphQL member.
Never promote schema-only types into `travel_products`.

## Combo trip (`TRIPS-INV-2`)

Defects in trip-level flows often appear only when **multiple travel products** coexist
(mixed paid/unpaid, partial cancellation, cross-component settlement). Combo-trip
coverage means mixing **travel_products** — not necessarily every add-on on every trip.

Add-ons and schema line items still need regression under `TRIPS-INV-1` when the
changed flow applies to them, but with **lighter, targeted** cases.

## How M1 uses this

- **Matrix completion (bridging rule):** complete the primary scenario only across
  `travel_products` (and AC-named members that map to travel products).
- **Booking add-ons:** when payment/refund/pricing/booking is in scope, emit one
  relevant case per add-on (or one grouped add-ons case) — do not clone every
  "pending hotel payment" variant for insurance/planning fee.
- **Schema-only line items:** do not invent travel-style variants; cover when diffs
  or AC mention them, else a `consider` gap.
- Everything from this pack is `origin: standing` / `source: product_knowledge`.

## Integration repos (cross-repo E2E)

Trip cart, payment, and passenger flows live in **TripFE**. Hotel search, rooms,
sightseeing/transfer search pages live in **separate product repos** (`integration_repos`
in `trips.yaml`). When a Trips story's AC names those touchpoints:

- Default `qa-agent context -w <trip-story>` only sees Trip-linked PRs → M1 should emit
  **`CONTEXT_MISSING`**, not `DIVERGENCE (formal AC vs code)`, for missing product-repo diffs.
- For full E2E analysis, re-run with **`--companion-work-item <hotels-azure-id>`** so M0
  merges that story's linked PRs/commits. AC stays on the primary Trip work item.
- Add each product repo to `qa-catalog.yaml` with its GitHub connection GUID (from any
  Azure work item linked to that repo).

## Maintenance

Update `trips.yaml` (and bump `version`) when product taxonomy changes — not per story.
