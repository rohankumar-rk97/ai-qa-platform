---
inclusion: manual
---

# Luxury Collections — Product Document

> **Important**: Luxury Collections is a completely separate flow from Signature experiences. They are two independent features with no shared logic, data models, or workflows. Do not conflate or reference one when working on the other.

## 1. Product Vision

Luxury Collections is a curated marketplace of premium, ready-to-send travel itineraries that empowers travel agents to instantly showcase world-class luxury experiences to their high-net-worth clients — without spending hours building proposals from scratch.

---

## 2. Problem Statement

Travel agents serving the luxury segment spend significant time manually assembling bespoke itinerary proposals. They need:
- Access to expertly curated, visually rich itinerary content they can share immediately
- A simple way to personalize and send proposals to clients
- Confidence that the itineraries reflect current inventory and pricing from vetted DMCs (Destination Management Companies)

Without this, agents lose deals to competitors who respond faster, or waste time producing subpar proposals.

---

## 3. Target Users

| Persona | Description |
|---------|-------------|
| **Travel Agent** | Primary user. Browses the collection, filters by destination/theme/duration, views detailed itineraries, and sends enquiries to clients. |
| **Luxury CMS Admin** | Internal operations user. Uploads, manages, and curates the itinerary catalogue via the CMS admin panel. |
| **End Client** | Receives beautifully formatted itinerary emails from their travel agent. Does not interact directly with the platform. |

---

## 4. Key Features

### 4.1 Collection Catalogue (Agent-facing)

**Browse & Discover**
- Responsive grid of luxury itinerary cards showing cover images, destinations, duration, and pricing
- Multi-faceted filtering: by destination, country, theme (e.g., honeymoon, adventure, wellness), and duration bucket
- Sorted by editorial rank (curated positioning) then alphabetically
- Real-time price display in agent's preferred currency

**Itinerary Detail View**
- Rich, tabbed presentation: Overview, Experiences, Day-by-Day, Accommodations, Inclusions, Pricing
- High-quality image galleries for each section
- Signature experiences highlighted with dedicated imagery
- Accommodation details with star ratings, amenities, and photos
- Complete inclusion/exclusion lists, terms, and important information

**Enquiry & Send**
- Multi-step enquiry form capturing client details and travel preferences:
  - Client name, email, phone
  - Type of travel, must-include experiences
  - Preferred dates (with flexible option)
  - Number of travelers, budget range
  - Special requests
- Professional email delivered to client via SendGrid
- Internal ops notification via SES for follow-up
- Duplicate-send protection (10 sends per recipient per 24 hours)

**Enquiry History**
- "My Luxury Itineraries" tab in My Trips section
- Paginated list of all sent enquiries with details
- Quick navigation back to the source itinerary

**Export Options**
- PDF export of full itinerary
- Microsoft Word export for customization

### 4.2 CMS Administration (Ops-facing)

The Luxury CMS admin panel has **three separate tabs**:

| Tab | Purpose |
|-----|---------|
| **Itinerary** | Manage luxury travel itineraries (batch upload, content updates, state/rank management) |
| **Villa** | Manage luxury villa listings (state, pricing, images) |
| **Collection** | Manage the curated collection groupings |

All three tabs share the same lifecycle model (Live / Draft / Disabled) with no delete option.

**Batch Import** (Itinerary tab)
- Upload itineraries via structured Excel workbook + images ZIP archive
- Multi-sheet support with selective sheet processing
- Automated validation with row-level error reporting
- Images auto-organized in S3 by folder hierarchy

**Content Management**
- Excel-only content updates for existing draft itineraries (preserves images)
- Matched by itinerary code; atomic updates (all-or-nothing)
- Individual image uploads per slot (cover, template, experience, signature, hotel)
- Image reordering within each section

**Lifecycle Management**
- Three-state workflow: Disabled ↔ Draft ↔ Live
- Draft mode for admin review before publishing
- Bulk state transitions (up to 100 at once)
- There is **no delete option** — itineraries can only be disabled, not removed

**Catalogue Ordering**
- Rank-based editorial positioning (1 = top of catalogue)
- Conflict detection: two live items cannot share a rank
- Warnings for draft items that will conflict when published

**Dashboard**
- Summary statistics: total, live, draft, disabled counts
- Full table view with inline state toggles and rank editing

### 4.3 Feature Gating

- Per-agency/country/member feature flag controls who sees the Luxury Collection
- Separate admin access list for CMS operations
- Configurable via etcd without deployments
- Global bypass flag for rollout testing

---

## 5. User Journeys

### Journey 1: Agent Browses and Sends an Itinerary

```
Agent logs in → Sees "Luxury Collection" in navbar
  → Clicks → Arrives at collection grid
  → Filters by "Southeast Asia" + "Honeymoon" + "7-10 nights"
  → Sees 4 matching itineraries ranked by editorial priority
  → Clicks "View Details" on "Bali & Lombok Luxury Escape"
  → Reviews day-by-day, accommodations, signature experiences
  → Clicks "Send to Client"
  → Fills enquiry form (client email, travel dates, budget, special requests)
  → Submits → Client receives beautiful email
  → Enquiry appears in agent's "My Luxury Itineraries" history
```

### Journey 2: Admin Publishes New Itineraries

```
Admin logs in → Opens CMS → Luxury Itineraries tab
  → Clicks "Batch Upload"
  → Selects Excel file + Images ZIP → Chooses sheets to import
  → System validates → Shows success (5 itineraries imported in Draft)
  → Admin reviews each in Draft mode (eye icon → opens detail page)
  → Adjusts rank for one itinerary (sets to rank 2)
  → Selects all 5 → Bulk transitions to Live
  → Itineraries appear in agent-facing catalogue immediately
```

### Journey 3: Admin Updates Existing Content

```
Admin receives updated Excel from DMC partner
  → Opens CMS → Clicks "Edit Existing"
  → Uploads Excel → Selects relevant sheets
  → System matches rows to existing drafts by itinerary code
  → Validates all rows → Updates content (images preserved)
  → Admin reviews → Transitions updated items to Live
```

### Pricing Updates (CMS)

Pricing in the CMS is updated **per week**, with separate rate tiers for:
- **Low season** rates
- **High season** rates

There is **no "add date" option** in the CMS. Admins update pricing on a per-week basis across season tiers only.

---

## 6. Information Architecture

```
/luxury-collection                    ← Collection listing (grid + filters)
/luxury-experiences/:id               ← Itinerary detail page
/cms/luxury/:id                       ← Admin draft review (same detail UI, all states visible)
/cms → Luxury Itineraries Tab         ← Admin management panel
/my-trips → Luxury Itineraries Tab    ← Agent's enquiry history
```

---

## 7. Data Model (Product View)

### Luxury Itinerary

A luxury itinerary represents a complete, bookable travel package:

- **Trip identity**: Name, code, slug, destination, region, countries
- **Trip characteristics**: Duration (nights), accommodation type, best season, travel style, themes
- **Narrative content**: Highlights summary, itinerary summary, city-by-city breakdown
- **Visual content**: Cover images, template images (for exports/emails)
- **Structured experiences**: Overview + signature experiences with descriptions and galleries
- **Day-by-day plan**: Each day has a title, highlight, description, linked accommodation, and timeline (time-of-day activities)
- **Accommodations**: Name, category, city, star rating, description, gallery, amenities list
- **Pricing**: Starting price per person with currency, displayable in agent's preferred currency
- **Logistics**: What's included, what's not, pricing overview, important info, T&Cs
- **State**: Publication lifecycle (disabled / draft / live)
- **Rank**: Editorial position in the catalogue

### Enquiry Record

Captures every send action:
- Which itinerary, who sent it, who received it
- Client travel preferences (type, dates, budget, party size, special requests)
- Timestamp

---

## 8. Key Business Rules

| Rule | Description |
|------|-------------|
| **Live-only catalogue** | Only `live` itineraries appear in the agent-facing collection |
| **Draft for admins** | `draft` items visible only to luxury admins via direct URL |
| **No delete** | Itineraries cannot be deleted; they can only be disabled |
| **Rank uniqueness** | No two live itineraries can share the same rank |
| **Atomic content updates** | All-or-nothing: if any Excel row fails validation, nothing is written |
| **Idempotent sends** | Max 10 sends of the same itinerary to the same email within 24 hours |
| **Rate limiting** | Per-user rate limit on email sends to prevent abuse |
| **Currency localization** | Prices displayed in agent's preferred currency (agency profile → USD fallback) |
| **Immutable identifiers** | Slug and itinerary code never change after creation |
| **Legacy compatibility** | Items without explicit state are treated as live |

---

## 9. Integrations

| System | Purpose |
|--------|---------|
| **DynamoDB** | Primary data store (single-table design) |
| **S3** | Image storage (cover, experience, signature, hotel, template) |
| **Redis** | Catalogue cache (15-min TTL, invalidated on writes) |
| **SendGrid** | Client-facing email delivery |
| **SES** | Internal ops notification on enquiries |
| **etcd** | Feature flag configuration (per-agency/country/member gating) |

---

## 10. Success Metrics

| Metric | Description |
|--------|-------------|
| **Catalogue engagement** | Number of agents browsing the collection weekly |
| **Detail view rate** | % of catalogue visitors who open at least one itinerary |
| **Enquiry send rate** | Number of itineraries sent to clients per agent per week |
| **Time to send** | Average time from catalogue entry to enquiry submission |
| **Repeat usage** | % of agents who return to the collection within 30 days |
| **Catalogue freshness** | Number of new itineraries published per month |
| **Conversion** | Enquiries that lead to confirmed bookings (tracked externally) |

---

## 11. Design Principles

1. **Speed to value** — Agents should find and send a relevant itinerary in under 3 minutes
2. **Visual richness** — High-quality imagery at every level builds client confidence
3. **Editorial curation** — Ranked, themed content beats an unsorted dump of options
4. **Zero friction sending** — One-click-to-form, form-to-email in minimal steps
5. **Admin efficiency** — Batch operations over individual edits for ops productivity
6. **Safe publishing** — Draft state prevents premature exposure; atomic updates prevent half-baked content

---

## 12. Future Considerations

- **Individual itinerary fetch** — As catalogue grows, load single items via API instead of full list from Redux memory (backend endpoint exists but is unused by frontend today)
- **Subcollections** — Grouping itineraries by theme/season for promotional campaigns
- **Client-side personalization** — Agent-customizable elements (swap hotels, adjust days) before sending
- **Booking integration** — Direct path from enquiry to confirmed booking within the platform
- **Analytics dashboard** — Which itineraries get the most sends, which convert best
- **Multi-language** — Itinerary content in agent's or client's preferred language
- **Video content** — Support for video media in experience/accommodation galleries
