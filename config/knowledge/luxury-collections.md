---
inclusion: auto
---

# Luxury Collections — Domain Knowledge

This document describes the Luxury Collections feature across both the voya-backend (Go) and voya-frontend (React/TypeScript) repositories. Use it as authoritative reference when working on any luxury-related code.

> **Important**: Luxury Collections is a completely separate flow from Signature experiences. They are two independent features with no shared logic, data models, or workflows. Do not conflate or reference one when working on the other.

---

## Overview

Luxury Collections is a curated catalogue of pre-built luxury travel itineraries. Travel agents browse, filter, and send these itineraries to their clients via email enquiry. The feature is separate from the regular trip-planning and booking flow — it is a standalone content catalogue for inspiration and sales.

The term "collection" refers to the **entire luxury itinerary catalogue**, not subcollections or groupings. Each catalogue item is a `LuxuryItinerary`.

---

## Architecture Summary

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Frontend (React + Redux)                       │
│  LuxuryCollection page ─► luxurySlice ─► luxuryApi ─► /api/v1/...  │
│  LuxuryItinerary detail page                                         │
│  CMS LuxuryItinerariesTab ─► cmsApi ─► /api/v1/cmsluxury/...       │
└────────────────────────────────────┬────────────────────────────────┘
                                     │ HTTP (Fiber)
┌────────────────────────────────────▼────────────────────────────────┐
│                         Backend (Go / Fiber)                          │
│  routes.go ─► handlers ─► services ─► repository ─► DynamoDB        │
│                                   └─► S3 (images)                    │
│                                   └─► Redis (cache)                  │
│                                   └─► SendGrid / SES (email)         │
└─────────────────────────────────────────────────────────────────────┘
```

---

## CMS Tab Structure

The Luxury CMS admin panel is organized into **three separate tabs**:

| Tab | Content Managed |
|-----|-----------------|
| **Itinerary** | Luxury travel itineraries — batch upload, Excel content updates, state/rank management, image uploads |
| **Villa** | Luxury villa listings — state management, pricing (per week: low season / high season), images |
| **Collection** | Curated collection groupings |

All three tabs share:
- The same lifecycle model: **Live / Draft / Disabled** (no delete option)
- Pricing updates are done **per week** with low season and high season tiers only — there is no "add date" option

---

## Data Model

### Core Entity: `LuxuryItinerary`

Stored in DynamoDB (plans table) with single-partition design:
- **PK**: `"LUXURY_ITINERARY"` (constant for all items)
- **SK**: UUID (exposed as `id` to the frontend)

#### Key Fields

| Category | Fields |
|----------|--------|
| Identity | `slug`, `trip_name`, `trip_name2`, `itinerary_code`, `folder_name` |
| Location | `destination`, `destination_region`, `country` ([]string) |
| Trip details | `duration`, `duration_nights`, `accommodation_type`, `best_season`, `travel_style`, `themes` ([]string), `highlights`, `itinerary_summary`, `city_breakdown` |
| Pricing | `price_from`, `price_currency`, `price_unit`, `price_from_usd`, `price_in_agent_preferred_currency`, `agent_preferred_currency` |
| Images | `cover_image_keys` ([]string S3 keys), `template_image_keys` ([]string) |
| Content | `whats_included`, `whats_not_included` ([]string), `pricing_overview`, `important_information`, `terms_and_conditions` |
| State | `state` (disabled / draft / live), `rank` (int, 1 = highest) |
| Metadata | `dmc`, `created_on`, `modified_on` |

#### Nested Structures

- **`experience`** (`ExperienceSection`): description + image_keys
- **`signature_experiences`** ([]`SignatureExperience`): title, description, image_keys
- **`day_by_day`** ([]`DayItinerary`): day_number, title, highlight, description, accommodation_id, timeline[]
- **`accommodations`** ([]`LuxuryAccommodation`): id, name, label, city, star_ratings[], description, image_keys[], amenities[]
- **`DayTimeline`**: time, label, summary, description

### Secondary Entity: `LuxuryItinerarySendRecord`

Tracks email enquiries. Stored **twice** per send (dual-key pattern):
1. `pk = LUXURY_ENQUIRY#<itineraryID>` — query all sends for an itinerary
2. `pk = USER#<senderUserID>` — query all sends by a user

Fields: itinerary_id, trip_name, sender_user_id, recipient_email, first_name, last_name, phone, type_of_travel, must_include, special_requests, destination, preferred dates, flexible_dates, num_travelers, budget, cover_image_url, sent_at.

---

## State Machine

```
disabled ◄──► draft ◄──► live
    ▲                       ▲
    └───────────────────────┘
```

- **disabled**: Hidden everywhere except CMS admin panel
- **draft**: Hidden from catalogue list; accessible by direct ID for luxury admins (CMS "eye icon" preview)
- **live**: Visible to all authenticated agents in the public catalogue
- Legacy records without a `state` field default to **live**
- **There is no delete operation** — itineraries can only be moved between these three states

---

## Rank System

- Integer field (`rank`); 1 = highest priority in the catalogue
- Two **live** itineraries cannot share the same rank (blocked)
- Draft/disabled items may reuse a live rank (warning surfaced to admin)
- `rank = nil/0` clears the rank
- Transitioning to live with a conflicting rank is rejected

Frontend sorting: rank ascending (nulls last), then alphabetical by `trip_name`.

---

## API Endpoints

### Public / Agent Endpoints (prefix: `/api/v1/`)

| Method | Path | Handler | Purpose |
|--------|------|---------|---------|
| GET | `/luxury-itineraries` | `GetLuxuryItineraries` | List all live itineraries (respects agent currency) |
| GET | `/luxury-itineraries/:id` | `GetLuxuryItineraryByID` | Single itinerary by UUID (admins see draft/disabled) |
| GET | `/luxury-itineraries/enquiries/me` | `GetMyLuxuryItineraryEnquiries` | Paginated user enquiry history |
| POST | `/luxury-itineraries/send` | `SendLuxuryItineraryEmail` | Send itinerary to client (rate-limited, idempotent) |

### CMS Admin Endpoints (prefix: `/api/v1/cmsluxury/`)

Requires `luxury-member-id-list` membership.

| Method | Path | Handler | Purpose |
|--------|------|---------|---------|
| GET | `/luxury-itineraries` | `GetCMSLuxuryItineraries` | List all + stats (total/live/draft/disabled) |
| GET | `/luxury-itineraries/:id` | `GetCMSLuxuryItineraryByID` | Single (all states visible) |
| POST | `/luxury-itineraries/list-sheets` | `ListCMSLuxuryExcelSheets` | List Excel worksheet names |
| POST | `/luxury-itineraries/batch-upload` | `BatchUploadLuxuryItineraries` | Import from Excel + images ZIP |
| POST | `/luxury-itineraries/update-content` | `UpdateCMSLuxuryItinerariesContent` | Update drafts from Excel only |
| PATCH | `/luxury-itineraries/:id/state` | `UpdateCMSLuxuryItineraryState` | Change state |
| PATCH | `/luxury-itineraries/:id/rank` | `UpdateCMSLuxuryItineraryRank` | Set/clear rank |
| PATCH | `/luxury-itineraries/:id/image-order` | `UpdateCMSLuxuryItineraryImageOrder` | Reorder images within sections |
| POST | `/luxury-itineraries/:id/images` | `UploadCMSLuxuryItineraryImage` | Upload image to slot (cover/template/experience/signature/hotel) |
| PATCH | `/luxury-itineraries/bulk-state` | `BulkUpdateCMSLuxuryItineraryState` | Bulk state change (max 100 IDs) |

> **Note**: There is no DELETE endpoint. Itineraries cannot be deleted — they can only be disabled via state change.

---

## Backend Key Files

| File | Role |
|------|------|
| `internal/models/luxury_itinerary.go` | Data model, state enum, constants, send record |
| `internal/handlers/luxury_itinerary_handler.go` | Public handlers (list, get-by-id, enquiries, send email) |
| `internal/handlers/cms_luxury_handler.go` | CMS admin handlers (batch upload, state, rank, images) |
| `internal/services/luxury_cms_service.go` | Business logic (state management, rank validation, image ordering, batch upload orchestration, content updates, visibility filtering) |
| `internal/services/luxury_itinerary_service.go` | Public service layer (GetAll with filtering, GetByID with currency, email sending with idempotency) |
| `internal/repository/luxury_itinerary_repository.go` | DynamoDB operations + Redis caching |
| `internal/luxuryimport/` | Excel + ZIP import pipeline (parsing, validation, S3 upload, content merging) |
| `internal/routes/routes.go` | Route registration (lines ~103-228) |
| `internal/middleware/middleware.go` | `ValidateLuxuryAdminMiddleware` |
| `utils/utils.go` | `IsLuxuryCollectionEnabled` feature flag logic |

---

## Frontend Key Files

| File | Role |
|------|------|
| `src/services/luxury/types.ts` | TypeScript interfaces (LuxuryItinerary, LuxuryAccommodation, DayItinerary, etc.) |
| `src/services/luxury/api.ts` | API client (getAllLuxuryItineraries, getByID, getMyEnquiries, sendEmail) |
| `src/store/slices/luxurySlice.ts` | Redux state, async thunks, filter logic, visibility rules, memoized selectors |
| `src/routes/LuxuryCollection/index.tsx` | Collection listing page (grid, filters, ItineraryCard, skeletons) |
| `src/routes/LuxuryItinerary/index.tsx` | Detail page (tabbed: overview, experiences, day-by-day, accommodations, inclusions, pricing) |
| `src/routes/TemplateManager/LuxuryItinerariesTab.tsx` | CMS admin panel — Itinerary tab (batch upload, state toggles, rank editing, image management) |
| `src/routes/LandingPage/LuxuryCard/index.tsx` | Featured card on landing page |
| `src/routes/LandingPage/LuxuryNotificationPopup/index.tsx` | Promotional popup with "Explore Luxury Collection" CTA |
| `src/api/endpoints.ts` | Endpoint URL constants |
| `src/services/cms/api.ts` | CMS admin API client |
| `src/utils/luxuryCollectionScroll.ts` | Scroll position preservation between list and detail |
| `src/services/pdf/luxury.ts` | PDF export generation |
| `src/utils/exportToWord.ts` | Word document export |

---

## Feature Flag / Access Control

### Feature Visibility (`IsLuxuryCollectionEnabled`)
- Evaluated per user based on: agency ID, agency country, admin member ID
- Configuration loaded from etcd (`ApplicationFlags.LuxuryCollectionEnabledAgencies`)
- `bypass-flag: true` enables globally
- Returned to frontend as `luxury_collection_enabled` in application flags response
- Frontend uses `luxuryCollectionEnabled` in user state to show/hide nav button and luxury tab

### CMS Access
- CMS luxury routes require `luxury-member-id-list` membership (separate from template admin)
- Luxury admins bypass on-behalf validation for CMS paths
- `isTemplateAdmin` cookie + member ID check gates draft access on public by-ID endpoint

---

## Caching Strategy

- **Redis**: All luxury itineraries cached under key `voya_luxury_itineraries_all` with 15-minute TTL
- Invalidated after every write: upsert, state change, rank change, image upload, image reorder
- Read-through: on cache miss, full DynamoDB query is executed and result cached

---

## Image Storage (S3)

- Bucket: configured via `cfg.Storage.AssetsStore`
- Prefix: `luxury-itineraries/`
- Structure: `luxury-itineraries/<folder_name>/<slot subfolder>/<unique_filename>`
- Slot subfolders: `cover image/`, `template image/`, `the experience/`, `signature experience image/`, `hotel image/`
- Allowed extensions: jpg, jpeg, jfif, png, gif, webp, avif
- Max single image: 15 MB
- Frontend constructs URLs from S3 keys via `env.assetsURL` prefix

---

## Import/Upload Pipeline

### Batch Upload (new itineraries)
1. Admin uploads Excel + ZIP via multipart form
2. Admin selects worksheet names to process
3. Backend parses Excel rows, validates required fields
4. ZIP extracted, images matched to itineraries by folder hierarchy
5. Images uploaded to S3
6. Each row creates a `LuxuryItinerary` in `draft` state with new UUID
7. Redis cache invalidated

### Content Update (existing drafts)
1. Excel-only upload (no ZIP)
2. Rows matched to existing **draft**-state itineraries by `itinerary_code`
3. Textual content updated; images preserved
4. **Atomic**: all rows validated first; nothing written if any row fails

### Size Limits
- Excel: 10 MB
- ZIP: 150 MB compressed, 500 MB decompressed
- ZIP entries: 50,000 max
- Bulk state IDs: 100 max
- Import column limits: 50 days, 20 accommodations, 10 signature experiences

---

## Pricing Management (CMS)

Pricing in the CMS is updated **per week**, with separate rate tiers:
- **Low season** rates
- **High season** rates

There is **no "add date" option** in the CMS. Admins update pricing on a per-week basis across season tiers only. There is no date-specific pricing or date-picker functionality for pricing.

This applies to both **Luxury Itinerary CMS** and **Luxury Villa CMS** — both use the same Live / Draft / Disabled lifecycle (no delete option) and the same per-week pricing update model.

---

## Email/Enquiry System

- Agent sends itinerary to client via SendGrid
- Internal ops notification via SES
- Rate limiting middleware: `SendLuxuryItineraryEmailRateLimiter`
- Idempotency: 409 conflict if 10+ sends to same recipient in 24 hours
- Send records stored with dual-key pattern for query flexibility
- Request body includes: itinerary_id, recipient_email, traveler details (name, phone, travel preferences, dates, budget)

---

## Frontend Display Patterns

### Collection Listing Page
- Responsive CSS grid: 1-3 columns based on viewport width
- Sticky sidebar with filters (themes, destinations, countries, duration buckets)
- Filter logic: destinations OR within category; countries AND; themes OR; duration buckets OR
- Background: warm cream (#F5F0E8)
- Cards: white, rounded corners, cover image, city routing, pricing

### Detail Page
- Tabbed scroll-spy navigation: Overview, Experiences, Day-by-day, Accommodations, Inclusions, Pricing
- Cover image gallery, enquiry modal (multi-step form), Word export, PDF export
- Design tokens: CREAM (#F5EFE6), GOLD (#C4A55A), DARK (#2B211D)

### Price Display
- Agent-preferred currency (from agency profile) → USD fallback → original currency
- Rounded up to nearest 1000
- Displayed as "From $X,XXX per person"

---

## Conventions & Patterns

- Backend uses Go Fiber framework with handler → service → repository layering
- Frontend uses Redux Toolkit with createAsyncThunk and createSelector
- All luxury write operations invalidate the Redis cache
- State transitions validate rank conflicts before allowing live
- The `luxuryimport` package handles all Excel parsing and S3 upload orchestration
- Image reorder endpoints verify the same multiset of keys (no add/remove via reorder)
- Slug and itinerary_code are immutable after creation
- DynamoDB uses single-table design with pk/sk composite keys
- **No delete operation exists** — outdated content is disabled, never removed
- **Luxury Collections is entirely separate from Signature experiences** — they share no code, data, or workflows
