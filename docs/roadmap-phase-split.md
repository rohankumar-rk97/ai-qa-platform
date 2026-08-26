# Roadmap: QA Workflow Phase Split

> **Status:** Draft for Review  
> **Date:** 2026-08-13  
> **Scope:** Split the monolithic QA workflow into two independent phases

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Current State Analysis](#2-current-state-analysis)
3. [Target Architecture](#3-target-architecture)
4. [Phase 1: Test Case Generation Workflow](#4-phase-1-test-case-generation-workflow)
5. [Phase 2: Automation Execution Workflow](#5-phase-2-automation-execution-workflow)
6. [Test Registry & Deduplication](#6-test-registry--deduplication)
7. [Intelligent Automation Candidacy](#7-intelligent-automation-candidacy)
8. [Excel Contract (Phase 1 Output / Phase 2 Input)](#8-excel-contract)
9. [Playwright MCP Integration (Phase 2)](#9-playwright-mcp-integration)
10. [Frontend UX Design](#10-frontend-ux-design)
11. [Implementation Milestones](#11-implementation-milestones)
12. [File & Module Plan](#12-file--module-plan)
13. [Migration Strategy](#13-migration-strategy)
14. [Open Questions](#14-open-questions)

---

## 1. Executive Summary

### Problem

The current `qa.py` workflow is a **24-node monolithic LangGraph** that runs from ticket ingestion through to PR creation in a single execution. This causes:

- **High LLM cost per run** (~8+ LLM calls, 250K+ tokens) even when only test cases are needed
- **Long feedback loops** — humans must wait for full automation pipeline before reviewing test cases
- **Coupling** — test case generation failures restart the entire pipeline including automation
- **No reusability** — generated test cases are locked in workflow state, not exportable
- **No deduplication** — LLM generates tests without knowing what already exists in the framework

### Solution

Split into **two independent, decoupled workflows** connected by a **structured Excel artifact**:

```
Phase 1 (Test Case Generation)          Phase 2 (Automation Execution)
─────────────────────────────           ─────────────────────────────
Ticket → Requirements → Scenarios       Excel Input → Filter Candidates
→ Test Cases → Dedup → Candidacy        → Plan → DOM Inspect (Playwright MCP)
→ Review → Approval → Excel Export      → Generate Code → Validate → PR
```

### Benefits

| Metric | Current | After Split |
|--------|---------|-------------|
| LLM calls per test-case review | 8+ | 4-5 (Phase 1 only) |
| Token usage per run | ~250K | Phase 1: ~80K, Phase 2: ~100K |
| Time to first human review | 15-25 min | 5-8 min |
| Cost of automation failure | Full restart | Phase 2 only reruns |
| Test case reusability | Locked in state | Excel artifact, editable |
| Duplicate test detection | None | Registry-based semantic check |
| Selector accuracy | LLM guesses from repo context | Real DOM via Playwright MCP |

---

## 2. Current State Analysis

### Current Workflow Nodes (qa.py)

```
fetch_ticket → retrieve_knowledge → analyze_requirement → generate_scenarios
→ generate_test_cases → review_test_cases → [loop max 3]
→ test_approval (interrupt) → automation_planning → repository_analysis
→ generate_automation → validate_automation → [loop max 3]
→ execute_tests → analyze_execution → create_git_branch → apply_changes
→ commit_changes → push_branch → final_approval (interrupt) → create_pull_request
```

### Current Agents

| Agent | Phase | Model Tier |
|-------|-------|-----------|
| RequirementAgent | Understanding | Strong |
| TestScenarioAgent | Design | Strong |
| TestCaseAgent | Design | Strong |
| IndependentReviewAgent | Validation | Strong |
| AutomationPlanningAgent | Automation | Strong |
| AutomationGenerationAgent | Automation | Strong |
| CodeValidationAgent | Automation | Strong |
| WorkspaceGenerationAgent | Automation | Strong |

### Current Knowledge

- Product knowledge packs: `config/knowledge/{product}.yaml`
- Framework knowledge: `config/knowledge/voya_playwright_framework.yaml`
- Catalog: `config/catalog/qa-catalog.yaml`
- **Missing:** Existing test inventory / registry

### Current Test Repos (from catalog)

| Repo | Surface | Profile |
|------|---------|---------|
| TTL-QA/tbo-playwright-automation | UI | python-pytest-playwright |
| TTL-QA/voya-playwright-automation | UI | python-pytest-playwright-voya |
| TTL-QA/tbo-api-automation | API | java-restassured |

---

## 3. Target Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        AI QA Platform                                     │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│  ┌──────────────────────┐         ┌──────────────────────────────┐      │
│  │  Phase 1 Workflow     │         │  Phase 2 Workflow             │      │
│  │  (test_generation.py) │         │  (automation_execution.py)    │      │
│  │                        │         │                               │      │
│  │  Ticket → Excel        │──.xlsx──│  Excel → Pull Request         │      │
│  │  (5-8 min)             │         │  (10-15 min)                  │      │
│  └────────────┬───────────┘         └───────────────┬───────────────┘      │
│               │                                     │                    │
│  ┌────────────▼───────────────────────────────────────▼───────────┐      │
│  │                    Shared Infrastructure                         │      │
│  │  ┌─────────┐ ┌───────────┐ ┌──────────┐ ┌───────────────────┐  │      │
│  │  │Knowledge│ │Test       │ │Excel I/O │ │Playwright MCP     │  │      │
│  │  │Packs    │ │Registry   │ │Service   │ │(Phase 2 only)     │  │      │
│  │  └─────────┘ └───────────┘ └──────────┘ └───────────────────┘  │      │
│  └────────────────────────────────────────────────────────────────┘      │
│                                                                          │
│  ┌────────────────────────────────────────────────────────────────┐      │
│  │                    Registry Sync (scheduled)                     │      │
│  │  Parses test repos → Updates config/knowledge/test_registry/    │      │
│  └────────────────────────────────────────────────────────────────┘      │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Decoupling Contract

The **Excel file** is the decoupling boundary between Phase 1 and Phase 2:
- Phase 1 produces it
- Humans can review, edit, add, remove, re-prioritize test cases
- Phase 2 consumes it (only rows where `automation_recommendation != manual_only`)
- This enables manual test case authoring to also feed into Phase 2

---

## 4. Phase 1: Test Case Generation Workflow

### Graph Definition

```python
# backend/app/workflows/test_generation.py

START → fetch_ticket → retrieve_knowledge → analyze_requirement
      → generate_scenarios → generate_test_cases → review_test_cases
      → [route: pass/retry/escalate]
      → dedup_check → automation_candidacy → approval_gate
      → [route: approve/revise/reject]
      → export_excel → END
```

### Nodes (10 total)

| # | Node | Agent/Tool | Model Tier | Description |
|---|------|-----------|-----------|-------------|
| 1 | `fetch_ticket` | ADO Tool | - | Fetch work item |
| 2 | `retrieve_knowledge` | Vector Store + Knowledge Packs | - | Load product knowledge + test registry |
| 3 | `analyze_requirement` | RequirementAgent | GPT-4o | Structured requirement extraction |
| 4 | `generate_scenarios` | TestScenarioAgent | GPT-4o | Test scenario generation |
| 5 | `generate_test_cases` | TestCaseAgent | GPT-4o | Detailed test cases with steps |
| 6 | `review_test_cases` | IndependentReviewAgent | GPT-4o | Quality/coverage validation |
| 7 | `dedup_check` | DeduplicationAgent (NEW) | GPT-4o-mini | Compare against registry |
| 8 | `automation_candidacy` | AutomationCandidacyAgent (NEW) | GPT-4o-mini | Score + recommend |
| 9 | `approval_gate` | Human Interrupt | - | Approve / Request Changes |
| 10 | `export_excel` | ExcelExportService (NEW) | - | Generate .xlsx |

### State Model

```python
# backend/app/models/test_generation.py

class TestGenerationState(StrictModel):
    workflow_id: str
    ticket_id: str
    repository: str
    automation_profile: str
    status: WorkflowStatus = WorkflowStatus.QUEUED
    
    # Accumulated artifacts
    work_item: WorkItem | None = None
    requirement: Requirement | None = None
    retrieved_context: list[KnowledgeItem] = Field(default_factory=list)
    test_registry: list[RegistryEntry] = Field(default_factory=list)
    scenarios: list[TestScenario] = Field(default_factory=list)
    test_cases: list[TestCase] = Field(default_factory=list)
    test_validation: TestCaseValidationResult | None = None
    
    # New fields for Phase 1
    dedup_results: list[DeduplicationResult] = Field(default_factory=list)
    candidacy_results: list[AutomationCandidacyResult] = Field(default_factory=list)
    
    # Approval
    approval_status: ApprovalDecision | None = None
    approval_feedback: str | None = None
    
    # Output
    excel_path: str | None = None
    
    # Loop control
    test_generation_attempt: int = Field(default=0, ge=0)
```

### Routing Logic

```
review_test_cases →
  IF passed                              → dedup_check
  IF failed AND attempts < 3             → generate_test_cases (retry)
  IF failed AND attempts >= 3 AND cases  → dedup_check (escalate with warning)
  IF failed AND no cases                 → blocked

approval_gate →
  IF approve                             → export_excel
  IF request_changes AND attempts < 3    → generate_test_cases
  IF request_changes AND exhausted       → blocked
  IF reject                              → rejected
```

---

## 5. Phase 2: Automation Execution Workflow

### Graph Definition

```python
# backend/app/workflows/automation_execution.py

START → parse_excel → filter_candidates → plan_automation
      → analyze_repository → inspect_dom (Playwright MCP)
      → generate_automation → validate_automation
      → [route: pass/retry/fail]
      → execute_tests → analyze_execution
      → [route: pass/fail]
      → create_git_branch → commit_changes → push_branch
      → final_approval → [route: approve/revise/reject]
      → create_pull_request → update_registry → END
```

### Nodes (15 total)

| # | Node | Agent/Tool | Model Tier | Description |
|---|------|-----------|-----------|-------------|
| 1 | `parse_excel` | ExcelImportService (NEW) | - | Read .xlsx into TestCase models |
| 2 | `filter_candidates` | Pure logic | - | Keep only automation candidates |
| 3 | `plan_automation` | AutomationPlanningAgent | GPT-4o | Plan per test case |
| 4 | `analyze_repository` | Git Tool | - | Clone + read repo structure |
| 5 | `inspect_dom` | Playwright MCP (NEW) | - | Navigate app, snapshot DOM, extract selectors |
| 6 | `generate_automation` | AutomationGenerationAgent | GPT-4o | Generate test code (informed by DOM) |
| 7 | `validate_automation` | CodeValidationAgent + Executor | GPT-4o | Compile + lint + review |
| 8 | `execute_tests` | Executor | - | Run generated tests |
| 9 | `analyze_execution` | Pure logic | - | Pass/fail determination |
| 10 | `create_git_branch` | Git Tool | - | Branch creation |
| 11 | `commit_changes` | Git Tool | - | Commit |
| 12 | `push_branch` | Git Tool | - | Push |
| 13 | `final_approval` | Human Interrupt | - | Review diff + results |
| 14 | `create_pull_request` | Azure Repos Tool | - | Create PR |
| 15 | `update_registry` | Registry Sync | - | Add new tests to registry |

### State Model

```python
# backend/app/models/automation_execution.py

class AutomationExecutionState(StrictModel):
    workflow_id: str
    repository: str
    automation_profile: str
    excel_path: str  # Input
    target_url: str | None = None  # For Playwright MCP DOM inspection
    status: WorkflowStatus = WorkflowStatus.QUEUED
    
    # Parsed from Excel
    test_cases: list[TestCase] = Field(default_factory=list)
    automation_candidates: list[TestCase] = Field(default_factory=list)
    
    # Automation artifacts
    automation_plans: list[AutomationPlan] = Field(default_factory=list)
    repository_context: str | None = None
    dom_snapshots: list[DOMSnapshot] = Field(default_factory=list)
    code_changes: list[CodeChange] = Field(default_factory=list)
    code_validation: CodeValidationResult | None = None
    
    # Execution
    execution_result: ExecutionResult | None = None
    execution_validated: bool | None = None
    
    # Git
    git_result: GitChange | None = None
    
    # Approval
    final_approval_status: ApprovalDecision | None = None
    final_approval_feedback: str | None = None
    pull_request: PullRequest | None = None
    
    # Loop control
    code_fix_attempt: int = Field(default=0, ge=0)
```

### Playwright MCP Integration Point

```
Node 5 (inspect_dom):
  FOR each unique page/URL referenced in automation_plans:
    1. playwright.navigate(url)
    2. playwright.snapshot() → full accessibility tree
    3. Map test case steps to DOM elements
    4. Extract stable selectors ([data-testid] > #id > [aria-label] > role)
    5. Store as DOMSnapshot { url, elements, selector_map, confidence_scores }
    
  This feeds into Node 6 (generate_automation) so LLM generates code
  against REAL selectors, not hallucinated ones.
```

---

## 6. Test Registry & Deduplication

### Registry Structure

```
config/knowledge/test_registry/
├── _schema.yaml          ← Registry format definition
├── login.yaml            ← Per-domain registry files
├── accounts.yaml
├── dashboard.yaml
├── investments.yaml
├── retirement.yaml
├── claims.yaml
├── trips.yaml
├── hotels.yaml
├── sightseeing.yaml
├── transfers.yaml
├── car_rental.yaml
└── travel_gpt.yaml
```

### Registry Entry Format

```yaml
# config/knowledge/test_registry/accounts.yaml

domain: accounts
source_repo: voya-playwright-automation
last_synced: "2026-08-13T10:30:00Z"
sync_commit: "abc123def"

test_files:
  - path: tests/voya/accounts/test_account_login.py
    class_name: TestAccountLogin
    page_objects_used: [LoginPage, DashboardPage]
    
    cases:
      - method: test_successful_login
        title: "Verify a user can log in with valid credentials"
        markers: [smoke, login]
        surface: ui
        stability: stable          # stable | flaky | disabled | new
        last_passed: "2026-08-12"
        covers:
          - "Valid credential authentication"
          - "Post-login dashboard redirect"
          - "Session establishment"
        keywords: [login, credentials, authentication, dashboard]

      - method: test_login_with_invalid_credentials
        title: "Verify appropriate error when invalid credentials are used"
        markers: [regression, login]
        surface: ui
        stability: stable
        last_passed: "2026-08-12"
        covers:
          - "Invalid credential error message display"
          - "Negative login validation"
          - "No session created on failure"
        keywords: [login, invalid, error, validation]

page_objects_available:
  - class_name: LoginPage
    module: apps/login/pages/login_page.py
    elements_module: apps/login/pages/login_elements.py
    actions:
      - navigate_to
      - verify_login_page_loaded
      - login
      - verify_login_error
    selectors_count: 5

  - class_name: DashboardPage
    module: apps/dashboard/pages/dashboard_page.py
    elements_module: apps/dashboard/pages/dashboard_elements.py
    actions:
      - verify_dashboard_loaded
    selectors_count: 3
```

### Registry Sync Script

```
scripts/sync_test_registry.py

Execution modes:
  1. Full sync:   python scripts/sync_test_registry.py --repo voya-playwright-automation --full
  2. Delta sync:  python scripts/sync_test_registry.py --repo voya-playwright-automation --since <commit>
  3. Pre-workflow: Called automatically before Phase 1 starts (lightweight delta)

Process:
  1. Clone/pull target test repo (or use local copy)
  2. Parse tests/**/*.py with AST:
     - Extract class names, method names, decorators, docstrings
     - Map markers, fixtures, page object imports
  3. Parse apps/**/*_page.py with AST:
     - Extract class names, methods, element file imports
  4. (Optional) LLM summarize "covers" intent per test (cheap, GPT-4o-mini):
     - Input: method name + docstring + body (first 500 chars)
     - Output: 2-3 bullet semantic coverage descriptions
  5. Write/update config/knowledge/test_registry/{domain}.yaml
  6. Record sync metadata (commit hash, timestamp)
```

### Deduplication Agent

```python
# backend/app/agents/deduplication.py

class DeduplicationAgent:
    """Compares generated test cases against the registry.
    
    Uses GPT-4o-mini for semantic similarity at intent level.
    Does NOT compare titles literally — compares what behavior is being verified.
    """
    
    Input:
      - generated_test_cases: list[TestCase]
      - registry_entries: list[RegistryEntry]  # From knowledge retrieval
    
    Output per test case:
      - dedup_status: "new" | "duplicate" | "extend" | "supersede"
      - confidence: float (0.0 - 1.0)
      - matching_tests: list[str]  # e.g., ["test_account_login.py::test_successful_login"]
      - reasoning: str
      - recommendation: str  # What to do about the overlap
```

### Dedup Status Definitions

| Status | Meaning | Action |
|--------|---------|--------|
| `new` | No existing test covers this behavior | Proceed to automation |
| `duplicate` | Existing test fully covers this intent | Skip automation, reference existing |
| `extend` | Existing test partially covers; new scenarios needed | Add scenarios to existing file |
| `supersede` | Existing test is weaker/outdated; replace it | Generate new, mark old for deprecation |

---

## 7. Intelligent Automation Candidacy

### Decision Framework

The `AutomationCandidacyAgent` evaluates each test case against a weighted scoring model:

```python
# backend/app/agents/automation_candidacy.py

class AutomationCandidacyAgent:
    """Decides whether and how to automate each test case.
    
    Uses GPT-4o-mini with a structured scoring rubric.
    Considers: priority, type, stability, complexity, existing coverage,
    surface suitability, and ROI signals.
    """
```

### Scoring Criteria (Weighted)

```yaml
# Embedded in the agent's prompt template

scoring_rubric:
  # ── Positive signals (add to score) ──
  positive_factors:
    - factor: regression_type
      weight: 20
      condition: "test_type is regression or smoke"
      
    - factor: high_priority
      weight: 15
      condition: "priority is critical or high"
      
    - factor: deterministic_steps
      weight: 15
      condition: "all steps have clear, measurable pass/fail criteria"
      
    - factor: repeated_execution
      weight: 15
      condition: "test runs every sprint or more frequently"
      
    - factor: stable_feature
      weight: 10
      condition: "feature is not actively being redesigned"
      
    - factor: existing_page_objects
      weight: 10
      condition: "page objects already exist for target pages"
      
    - factor: data_driven_potential
      weight: 5
      condition: "same flow, multiple data combinations"

  # ── Negative signals (subtract from score) ──
  negative_factors:
    - factor: exploratory_nature
      weight: -20
      condition: "requires human judgment for pass/fail"
      
    - factor: unstable_feature
      weight: -15
      condition: "feature UI is in active redesign"
      
    - factor: one_time_validation
      weight: -15
      condition: "only needed for this specific release"
      
    - factor: complex_external_state
      weight: -10
      condition: "requires external system state hard to reproduce"
      
    - factor: visual_only
      weight: -10
      condition: "purely visual/UX assessment without functional criteria"
      
    - factor: already_fully_covered
      weight: -25
      condition: "dedup_status is 'duplicate' with high confidence"

  # ── Thresholds ──
  thresholds:
    automate: 60        # Score >= 60: recommend automation
    maybe: 35           # 35-59: conditional / defer
    manual_only: 0      # < 35: keep manual
```

### Output Model

```python
class AutomationCandidacyResult(StrictModel):
    test_case_id: str
    
    # Scoring
    automation_score: int                    # 0-100
    factors_for: list[str]                  # Applied positive factors
    factors_against: list[str]              # Applied negative factors
    confidence: float                       # 0.0-1.0
    
    # Decision
    candidate: bool                         # Final Y/N
    surface: Literal["ui", "api", "hybrid"] # WHERE to automate
    
    # Recommendation
    recommendation: Literal[
        "automate_ui",          # Full UI automation via Playwright
        "automate_api",         # API-level test is sufficient
        "automate_hybrid",      # API setup + UI verification
        "extend_existing",      # Add to existing test file
        "manual_only",          # Keep as manual test case
        "defer",                # Automate later when feature stabilizes
    ]
    reasoning: str
    
    # Context for Phase 2
    suggested_test_file: str | None         # Where it should live
    reusable_page_objects: list[str]        # Existing POs to leverage
    new_page_objects_needed: list[str]      # POs that need creation
```

### Surface Decision Logic

```
IF test only validates data/API responses → "api"
IF test validates UI behavior on stable pages → "ui"
IF test needs API to set up state, then UI to verify → "hybrid"

For "hybrid":
  - API handles: auth, data creation, state setup
  - UI handles: navigation verification, visual confirmation, user flow
```

---

## 8. Excel Contract

### Multi-Sheet Structure

#### Sheet 1: "Summary"

| Column | Type | Description |
|--------|------|-------------|
| workflow_id | string | Workflow execution ID |
| ticket_id | string | ADO work item ID |
| ticket_title | string | Work item title |
| repository | string | Target repository |
| automation_profile | string | Framework profile used |
| generated_at | datetime | Timestamp |
| total_test_cases | int | Count |
| automation_candidates | int | Count recommended for automation |
| duplicates_found | int | Count of detected duplicates |

#### Sheet 2: "Requirements"

| Column | Type | Description |
|--------|------|-------------|
| requirement_id | string | Unique ID |
| summary | string | One-line summary |
| description | string | Full description |
| acceptance_criteria | string (JSON) | List of AC items |
| affected_components | string | Comma-separated |
| dependencies | string | External dependencies |
| ambiguities | string | Identified ambiguities |

#### Sheet 3: "Scenarios"

| Column | Type | Description |
|--------|------|-------------|
| scenario_id | string | Unique ID |
| title | string | Scenario title |
| description | string | Full description |
| test_type | enum | functional / regression / e2e / smoke |
| requirement_ids | string | Linked requirements |
| rationale | string | Why this scenario matters |

#### Sheet 4: "Test Cases" (Primary)

| Column | Type | Description |
|--------|------|-------------|
| test_case_id | string | TC-001, TC-002, ... |
| title | string | Test case title |
| scenario_id | string | Parent scenario |
| priority | enum | critical / high / medium / low |
| test_type | enum | functional / regression / e2e / smoke / negative |
| preconditions | string | Setup requirements |
| steps | string (JSON) | `[{"action": "...", "expected": "..."}]` |
| test_data | string | Required test data |
| risk | string | Risk if not tested |
| tags | string | Comma-separated markers |

#### Sheet 5: "Automation Recommendations"

| Column | Type | Description |
|--------|------|-------------|
| test_case_id | string | Reference to Sheet 4 |
| automation_score | int | 0-100 |
| candidate | bool | Y/N |
| surface | enum | ui / api / hybrid |
| recommendation | enum | automate_ui / automate_api / ... |
| reasoning | string | Why this recommendation |
| factors_for | string | Positive signals |
| factors_against | string | Negative signals |
| confidence | float | 0.0-1.0 |
| suggested_file | string | Target test file path |
| reusable_page_objects | string | Existing POs |
| new_page_objects_needed | string | POs to create |

#### Sheet 6: "Deduplication Report"

| Column | Type | Description |
|--------|------|-------------|
| test_case_id | string | Reference to Sheet 4 |
| dedup_status | enum | new / duplicate / extend / supersede |
| confidence | float | 0.0-1.0 |
| matching_tests | string | Existing test references |
| reasoning | string | Why this status |
| action_recommendation | string | What to do |

### Excel Read/Write

```python
# backend/app/services/excel_export.py — Phase 1 output
# backend/app/services/excel_import.py — Phase 2 input

# Uses openpyxl for .xlsx generation
# Validates schema on import (rejects malformed files)
# Supports round-trip: exported → human-edited → re-imported
```

---

## 9. Playwright MCP Integration

### Architecture

```
Phase 2 Workflow
    │
    ▼
┌─────────────────────────────────────────────────────────┐
│  Node: inspect_dom                                       │
│                                                          │
│  For each unique page URL in automation_plans:           │
│    1. Call Playwright MCP → navigate(url)                │
│    2. Call Playwright MCP → snapshot()                   │
│       → Returns accessibility tree + DOM structure       │
│    3. Map test case steps to visible elements            │
│    4. Score selectors by stability                       │
│    5. Store DOMSnapshot with selector confidence         │
│                                                          │
│  Output: list[DOMSnapshot] added to workflow state       │
└─────────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────────┐
│  Node: generate_automation                               │
│                                                          │
│  LLM receives:                                           │
│    - AutomationPlans (what to test)                      │
│    - DOMSnapshots (real selectors + structure)           │
│    - Framework conventions (voya_playwright_framework)    │
│    - Repository context (existing code patterns)         │
│                                                          │
│  LLM generates:                                          │
│    - Page Objects (*_page.py + *_elements.py)            │
│    - Test Files (test_*.py)                              │
│    - Test Data JSON (data/{env}/...)                     │
│                                                          │
│  Key: LLM uses REAL selectors from DOM, not guesses     │
└─────────────────────────────────────────────────────────┘
```

### DOM Snapshot Model

```python
class ElementInfo(StrictModel):
    """A single interactable element discovered via Playwright MCP."""
    role: str                              # button, textbox, link, etc.
    name: str                              # Accessible name
    selector_primary: str                  # Best selector (data-testid preferred)
    selector_fallbacks: list[str]          # Alternative selectors
    confidence: float                      # 0.0-1.0 stability confidence
    visible: bool
    enabled: bool
    bounding_box: dict | None = None

class DOMSnapshot(StrictModel):
    """DOM inspection result for a single page/state."""
    url: str
    page_title: str
    timestamp: datetime
    elements: list[ElementInfo]
    accessibility_tree_summary: str        # Condensed for LLM context
    forms: list[dict]                      # Form structures detected
    navigation_links: list[dict]           # Nav items for multi-page flows
```

### Selector Confidence Scoring

```yaml
selector_confidence:
  data_testid: 0.95      # [data-testid="..."] — purpose-built, very stable
  id: 0.80               # #element-id — stable but can change in refactors
  aria_label: 0.75       # [aria-label="..."] — accessibility, fairly stable
  role_name: 0.70        # role=button[name="Submit"] — semantic, may change text
  css_class: 0.30        # .btn-primary — utility classes change often
  xpath_structural: 0.10 # //div[3]/form/button — extremely fragile
```

### When Playwright MCP is NOT Available

Fallback for environments where MCP cannot run (CI, headless-only):
- Use repository context only (current behavior)
- Flag selectors as "unverified" in generated code
- Add `# TODO: verify selector` comments

### MCP Configuration

```json
// .kiro/settings/mcp.json (local development)
{
  "mcpServers": {
    "playwright": {
      "command": "npx",
      "args": ["@anthropic/playwright-mcp@latest"],
      "disabled": false
    }
  }
}
```

---

## 10. Frontend UX Design

### Current Frontend State

The existing frontend is a **lightweight React 19 app** with:
- No UI library (vanilla CSS with custom properties)
- Custom router (2 routes: Dashboard + Workflow Detail)
- Polling-based updates (5s interval)
- IBM Plex Sans/Mono typography, green accent design system
- Zero external runtime dependencies beyond React

The current UX is a **single monolithic view** — one "Create Workflow" form that triggers the entire 24-node pipeline, and one detail page that shows everything at once.

### Design Principles for New UX

| Principle | Description |
|-----------|-------------|
| **Progressive disclosure** | Show only what's relevant at each stage; don't overwhelm |
| **Phase separation** | Phase 1 and Phase 2 feel like distinct, simple tasks — not one complex pipeline |
| **Instant feedback** | Stream results as nodes complete; never show a blank loading state for 8 minutes |
| **Human-in-the-loop** | Approval gates feel natural, not like interruptions |
| **Excel as bridge** | Excel download/upload is the clear handoff point between phases |
| **Zero learning curve** | A QA engineer unfamiliar with the platform should complete Phase 1 in < 2 minutes |

---

### 10.1 Information Architecture (Routes)

```
/                                    → Dashboard (overview of all activity)
/generate                            → Phase 1: Generate Test Cases
/generate/:workflowId                → Phase 1: Live progress + results
/generate/:workflowId/review         → Phase 1: Review & approve test cases
/automate                            → Phase 2: Start automation (upload Excel)
/automate/:workflowId                → Phase 2: Live progress + results
/automate/:workflowId/review         → Phase 2: Review diff + approve PR
/registry                            → Test Registry browser (what's already automated)
```

---

### 10.2 Dashboard (Home Page)

```
┌─────────────────────────────────────────────────────────────────────┐
│  QA AI Platform                                              [user] │
├─────────────────────────────────────────────────────────────────────┤
│                                                                      │
│  ┌──────────────────────────┐  ┌──────────────────────────────┐    │
│  │  📝 Generate Test Cases   │  │  🤖 Automate from Excel       │    │
│  │                            │  │                               │    │
│  │  Enter a ticket ID and     │  │  Upload an Excel file with    │    │
│  │  get structured test cases │  │  test cases to generate code  │    │
│  │  in minutes.               │  │  and create a PR.             │    │
│  │                            │  │                               │    │
│  │  [Start Phase 1 →]         │  │  [Start Phase 2 →]            │    │
│  └──────────────────────────┘  └──────────────────────────────┘    │
│                                                                      │
│  ── Recent Activity ─────────────────────────────────────────────── │
│                                                                      │
│  │ Type   │ Ticket    │ Status        │ Output        │ Time      │ │
│  │ Gen    │ AB#166825 │ ✓ Completed   │ [⬇ Excel]     │ 2 min ago │ │
│  │ Auto   │ AB#163207 │ ● Running     │ —             │ 5 min ago │ │
│  │ Gen    │ AB#152708 │ ⏳ Awaiting   │ [Review →]    │ 12 min    │ │
│  │ Auto   │ AB#163228 │ ✓ PR Created  │ [View PR ↗]   │ 1 hr ago  │ │
│                                                                      │
│  ── Quick Stats ─────────────────────────────────────────────────── │
│  │ This week: 12 generated │ 8 automated │ 3 PRs merged │           │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**Key UX choices:**
- Two clear CTAs immediately visible — user knows exactly where to start
- Recent activity table shows BOTH phases in one view
- Quick output links: download Excel, view PR, go to review
- No cognitive load — not a "workflow management system," just two simple actions

---

### 10.3 Phase 1: Generate Test Cases

#### Step 1: Input Form (Simple, 1 screen)

```
┌─────────────────────────────────────────────────────────────────────┐
│  ← Back                                                              │
│                                                                      │
│  Generate Test Cases                                                 │
│  Enter a ticket and we'll generate structured test cases             │
│  with deduplication and automation recommendations.                  │
│                                                                      │
│  ┌────────────────────────────────────────────────────────────────┐ │
│  │                                                                 │ │
│  │  Ticket ID *              [AB#166825            ]               │ │
│  │                                                                 │ │
│  │  Repository               [Auto-detect from ticket ▾]           │ │
│  │  (auto-resolved from linked PRs/commits)                        │ │
│  │                                                                 │ │
│  │  Automation Profile       [python-pytest-playwright-voya ▾]     │ │
│  │  (determines which framework to check for duplicates)           │ │
│  │                                                                 │ │
│  │                                          [Generate Test Cases]  │ │
│  └────────────────────────────────────────────────────────────────┘ │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**UX details:**
- Only 1 required field (ticket ID) — minimal friction
- Repository auto-detected from ticket's linked commits (via catalog mapping)
- Profile defaults to the most common one for that repo
- Helper text explains each field in plain language
- Single prominent CTA button

#### Step 2: Live Progress (Streaming Results)

```
┌─────────────────────────────────────────────────────────────────────┐
│  ← Back                                                              │
│                                                                      │
│  Generating Test Cases for AB#166825                                 │
│  ─────────────────────────────────────────────────────────────────── │
│                                                                      │
│  Progress ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━░░░░░░░░░  70%           │
│                                                                      │
│  ✓ Fetched ticket             "TravelGPT: Add multi-language..."    │
│  ✓ Loaded knowledge           3 sources (product + framework + reg) │
│  ✓ Analyzed requirement       12 acceptance criteria found           │
│  ✓ Generated scenarios        8 test scenarios                       │
│  ● Generating test cases...   Working on scenario 5/8                │
│  ○ Review & validate                                                 │
│  ○ Check for duplicates                                              │
│  ○ Assess automation fit                                             │
│                                                                      │
│  ── Live Preview (what's ready so far) ────────────────────────────  │
│                                                                      │
│  Requirement: "Users should be able to switch TravelGPT language..." │
│                                                                      │
│  Scenarios generated:                                                │
│  1. Language switching from settings menu                            │
│  2. Persistent language preference across sessions                   │
│  3. RTL language layout handling                                     │
│  4. Default language detection from browser                          │
│  ...                                                                 │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**UX details:**
- **Progressive loading** — shows intermediate results as each node completes
- Real progress bar (node count / total nodes)
- Each step shows a human-readable 1-line summary of what it produced
- "Live Preview" panel shows emerging results without waiting for completion
- No spinner-only screens — always something to read

#### Step 3: Review & Approve (The Key Human Gate)

```
┌─────────────────────────────────────────────────────────────────────┐
│  ← Back                                                              │
│                                                                      │
│  Review Test Cases — AB#166825                          [⬇ Export]  │
│  ─────────────────────────────────────────────────────────────────── │
│                                                                      │
│  Summary:  14 test cases  │  10 for automation  │  2 duplicates     │
│                                                                      │
│  ┌─────┬─────┬─────┬──────────┐                                    │
│  │ All │ New │ Dup │ Deferred │  ← Tab filters                      │
│  └─────┴─────┴─────┴──────────┘                                    │
│                                                                      │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │ TC-001  Verify language switch from settings                  │   │
│  │ Priority: High  │  Type: Functional  │  Surface: UI           │   │
│  │                                                                │   │
│  │ ┌─ Automation Recommendation ─────────────────────────────┐   │   │
│  │ │ Score: 85/100  │  Recommend: automate_ui                 │   │   │
│  │ │ ✓ Regression test  ✓ Deterministic  ✓ Page objects exist │   │   │
│  │ │ Reuse: SettingsPage, DashboardPage                       │   │   │
│  │ └─────────────────────────────────────────────────────────┘   │   │
│  │                                                                │   │
│  │ ┌─ Steps ─────────────────────────────────────────────────┐   │   │
│  │ │ 1. Navigate to Settings > Language preferences           │   │   │
│  │ │    Expected: Language selector is visible                 │   │   │
│  │ │ 2. Select "Spanish" from dropdown                        │   │   │
│  │ │    Expected: UI text updates to Spanish                   │   │   │
│  │ │ 3. Refresh page                                          │   │   │
│  │ │    Expected: Spanish persists after reload                │   │   │
│  │ └─────────────────────────────────────────────────────────┘   │   │
│  │                                                    [Expand ▾]  │   │
│  └──────────────────────────────────────────────────────────────┘   │
│                                                                      │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │ TC-002  Verify login with existing session ⚠️ DUPLICATE       │   │
│  │ Priority: Medium  │  Type: Regression  │  Surface: UI         │   │
│  │                                                                │   │
│  │ ┌─ Deduplication ────────────────────────────────────────┐    │   │
│  │ │ Status: DUPLICATE (92% confidence)                      │    │   │
│  │ │ Matches: test_account_login.py::test_successful_login   │    │   │
│  │ │ Reason: Existing test already covers session persistence │    │   │
│  │ └────────────────────────────────────────────────────────┘    │   │
│  └──────────────────────────────────────────────────────────────┘   │
│                                                                      │
│  ... (more cards)                                                    │
│                                                                      │
│  ─────────────────────────────────────────────────────────────────── │
│                                                                      │
│  Feedback (optional):                                                │
│  [                                                                 ] │
│  [Add more edge cases for RTL language handling                    ] │
│  [                                                                 ] │
│                                                                      │
│  [Approve & Download Excel]  [Request Changes]  [Reject]            │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**UX details:**
- **Card-based layout** — each test case is a collapsible card with key info visible at glance
- **Visual indicators** — duplicates are flagged with warning badge, automation scores color-coded
- **Tab filtering** — quickly view only new/duplicate/deferred items
- **Inline dedup context** — user immediately sees WHY something is flagged, with link to existing test
- **Automation score visualization** — bar or badge showing 85/100 with factor breakdown
- **One-click approve** — downloads Excel automatically on approval
- **Request Changes** — feedback goes back to LLM for regeneration (loop)
- **Export available early** — even before approval, can download draft Excel

---

### 10.4 Phase 2: Automate from Excel

#### Step 1: Upload & Configure

```
┌─────────────────────────────────────────────────────────────────────┐
│  ← Back                                                              │
│                                                                      │
│  Automate Test Cases                                                 │
│  Upload an Excel file to generate Playwright test code               │
│  and create a pull request.                                          │
│                                                                      │
│  ┌────────────────────────────────────────────────────────────────┐ │
│  │                                                                 │ │
│  │  ┌──────────────────────────────────────────────────────────┐  │ │
│  │  │                                                           │  │ │
│  │  │        📄 Drop Excel file here or click to browse          │  │ │
│  │  │                                                           │  │ │
│  │  │        Supports .xlsx from Phase 1 or manual creation     │  │ │
│  │  │                                                           │  │ │
│  │  └──────────────────────────────────────────────────────────┘  │ │
│  │                                                                 │ │
│  │  File: AB#166825_test_cases_2026-08-13.xlsx  ✓ Valid (14 cases)│ │
│  │                                                                 │ │
│  │  ── Preview ────────────────────────────────────────────────── │ │
│  │  │ ID     │ Title                        │ Auto │ Surface │    │ │
│  │  │ TC-001 │ Language switch from settings │ ✓    │ UI      │    │ │
│  │  │ TC-003 │ RTL layout handling           │ ✓    │ UI      │    │ │
│  │  │ TC-005 │ API language fallback         │ ✓    │ API     │    │ │
│  │  │ ... 7 more candidates                                   │    │ │
│  │  Skipping: 4 manual-only, 2 duplicates                         │ │
│  │                                                                 │ │
│  │  ── Configuration ─────────────────────────────────────────── │ │
│  │                                                                 │ │
│  │  Repository       [TTL-QA/voya-playwright-automation ▾]        │ │
│  │  Profile          [python-pytest-playwright-voya ▾]             │ │
│  │  Target URL       [https://stage.voya.com          ] (for DOM) │ │
│  │  Environment      [stage ▾]                                     │ │
│  │                                                                 │ │
│  │                                        [Start Automation →]    │ │
│  └────────────────────────────────────────────────────────────────┘ │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**UX details:**
- **Drag & drop** Excel upload with instant validation
- **Preview table** — user immediately sees what will be automated (filtered by candidate=Y)
- **Skip summary** — clearly shows what's being excluded and why
- **Target URL** — for Playwright MCP DOM inspection (optional, falls back to repo-only generation)
- **Auto-populated fields** — if Excel came from Phase 1, repository/profile are pre-filled from Summary sheet

#### Step 2: Live Progress (with DOM Inspection Feedback)

```
┌─────────────────────────────────────────────────────────────────────┐
│  ← Back                                                              │
│                                                                      │
│  Automating 10 Test Cases                                [Stop]     │
│  ─────────────────────────────────────────────────────────────────── │
│                                                                      │
│  Progress ━━━━━━━━━━━━━━━━━━━━━━━━░░░░░░░░░░░░░░░░░░░░  40%       │
│                                                                      │
│  ✓ Parsed Excel              10 automation candidates                │
│  ✓ Planned automation        10 plans (Playwright + pytest)          │
│  ✓ Analyzed repository       Found 7 existing page objects           │
│  ● Inspecting DOM...         Page 3/5: /settings/language            │
│  ○ Generating test code                                              │
│  ○ Validating code                                                   │
│  ○ Running tests                                                     │
│  ○ Creating PR                                                       │
│                                                                      │
│  ── DOM Inspection Results ────────────────────────────────────────  │
│                                                                      │
│  Page: /settings/language                                            │
│  Elements found: 23 interactable                                     │
│  ┌───────────────────────────────────────────────────────────────┐  │
│  │ Element              │ Selector                    │ Conf.     │  │
│  │ Language dropdown    │ [data-testid="lang-select"] │ 95%  🟢  │  │
│  │ Save button          │ #settings-save-btn          │ 80%  🟢  │  │
│  │ Back navigation      │ [aria-label="Go back"]      │ 75%  🟡  │  │
│  │ Toast notification   │ .toast-message              │ 30%  🔴  │  │
│  └───────────────────────────────────────────────────────────────┘  │
│                                                                      │
│  ⚠️  1 low-confidence selector detected.                            │
│     Consider adding data-testid to the toast component.              │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**UX details:**
- **DOM inspection is transparent** — user sees what selectors were found and their confidence
- **Confidence color coding** — green (>70%), yellow (40-70%), red (<40%)
- **Actionable warnings** — suggests adding `data-testid` where selectors are fragile
- **Real-time progress** — updates as each page is inspected

#### Step 3: Review & Approve PR

```
┌─────────────────────────────────────────────────────────────────────┐
│  ← Back                                                              │
│                                                                      │
│  Review Automation — Ready for PR                                    │
│  ─────────────────────────────────────────────────────────────────── │
│                                                                      │
│  ┌─ Summary ──────────────────────────────────────────────────────┐ │
│  │ Files created: 8  │  Lines added: 342  │  Tests: 10            │ │
│  │ New page objects: 2 (LanguagePage, LanguageElements)            │ │
│  │ Reused page objects: 3 (LoginPage, DashboardPage, SettingsPage)│ │
│  │ Validation: ✓ Compile  ✓ Lint  ✓ Tests pass (10/10)            │ │
│  │ Execution: ✓ All tests passed in 45.2s                         │ │
│  └────────────────────────────────────────────────────────────────┘ │
│                                                                      │
│  ┌─ Generated Files ─────────────────────────────────────────────┐ │
│  │                                                                 │ │
│  │  📁 apps/travelgpt/pages/                                      │ │
│  │     📄 language_elements.py        [View diff]                  │ │
│  │     📄 language_page.py            [View diff]                  │ │
│  │  📁 tests/voya/travelgpt/                                      │ │
│  │     📄 test_language_switch.py     [View diff]                  │ │
│  │  📁 data/stage/voya/travelgpt/                                 │ │
│  │     📄 test_language_switch.json   [View diff]                  │ │
│  │                                                                 │ │
│  └────────────────────────────────────────────────────────────────┘ │
│                                                                      │
│  ┌─ Diff Preview ────────────────────────────────────────────────┐ │
│  │  apps/travelgpt/pages/language_page.py                         │ │
│  │  ┌──────────────────────────────────────────────────────────┐  │ │
│  │  │  class LanguagePage(BasePage):                            │  │ │
│  │  │      """Language settings page object."""                  │  │ │
│  │  │                                                           │  │ │
│  │  │      @allure.step("Select language: {language}")          │  │ │
│  │  │      def select_language(self, language: str):            │  │ │
│  │  │          self.click(El.LANGUAGE_DROPDOWN, "Open langs")   │  │ │
│  │  │          self.click(f"[data-lang='{language}']", ...)     │  │ │
│  │  │          ...                                              │  │ │
│  │  └──────────────────────────────────────────────────────────┘  │ │
│  └────────────────────────────────────────────────────────────────┘ │
│                                                                      │
│  Feedback (optional):                                                │
│  [                                                                 ] │
│                                                                      │
│  [Approve & Create PR]  [Request Changes]  [Reject]                 │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**UX details:**
- **Summary card** at top — immediate pass/fail visibility
- **File tree** — familiar structure for developers, each file expandable
- **Inline diff viewer** — syntax-highlighted code diff (like GitHub)
- **Validation badges** — compile/lint/test results prominently displayed
- **One click to PR** — no separate "push" step; approve = create PR

---

### 10.5 Test Registry Browser

```
┌─────────────────────────────────────────────────────────────────────┐
│  ← Back                                                              │
│                                                                      │
│  Test Registry — Existing Automation Coverage                        │
│  ─────────────────────────────────────────────────────────────────── │
│                                                                      │
│  Repo: [voya-playwright-automation ▾]    Last synced: 2 hours ago   │
│                                                                      │
│  ┌─────────────────────────────────────────────────────────────────┐│
│  │  Domain         │ Tests │ Page Objects │ Stability │ Coverage   ││
│  │  Login          │ 2     │ 2            │ 100% 🟢   │ ████░ 80% ││
│  │  Dashboard      │ 5     │ 3            │ 80%  🟢   │ ███░░ 60% ││
│  │  Accounts       │ 1     │ 1            │ 100% 🟢   │ ██░░░ 40% ││
│  │  Investments    │ 8     │ 4            │ 75%  🟡   │ ████░ 80% ││
│  │  Retirement     │ 12    │ 6            │ 90%  🟢   │ █████ 95% ││
│  │  Claims         │ 4     │ 2            │ 50%  🔴   │ ███░░ 55% ││
│  │  TravelGPT      │ 3     │ 2            │ 100% 🟢   │ ██░░░ 35% ││
│  └─────────────────────────────────────────────────────────────────┘│
│                                                                      │
│  Click a domain to see individual tests and page objects.            │
│                                                                      │
│  [↻ Sync Now]                                                        │
│                                                                      │
└─────────────────────────────────────────────────────────────────────┘
```

**Purpose:**
- Gives QA team visibility into what's already automated
- Helps decide whether Phase 1 output needs automation or not
- Shows stability metrics (flaky tests highlighted)
- "Sync Now" button triggers registry update from live repo

---

### 10.6 Component Architecture (New)

```
frontend/src/
├── components/
│   ├── common/
│   │   ├── ProgressBar.tsx          ← Animated progress indicator
│   │   ├── StatusBadge.tsx          ← Existing (keep)
│   │   ├── FileUpload.tsx           ← Drag-drop Excel upload
│   │   ├── DiffViewer.tsx           ← Syntax-highlighted diff
│   │   ├── Tabs.tsx                 ← Tab filter component
│   │   ├── Card.tsx                 ← Collapsible card container
│   │   └── ConfidenceBadge.tsx      ← Score/confidence indicator
│   │
│   ├── phase1/
│   │   ├── GenerateForm.tsx         ← Ticket input form
│   │   ├── GenerateProgress.tsx     ← Live progress with preview
│   │   ├── TestCaseCard.tsx         ← Individual test case card
│   │   ├── TestCaseList.tsx         ← Filtered list of cards
│   │   ├── DedupIndicator.tsx       ← Dedup status badge + detail
│   │   ├── CandidacyScore.tsx       ← Automation score visualization
│   │   └── ApprovalPanel.tsx        ← Approve/reject/request changes
│   │
│   ├── phase2/
│   │   ├── AutomateForm.tsx         ← Excel upload + config form
│   │   ├── ExcelPreview.tsx         ← Preview table after upload
│   │   ├── AutomateProgress.tsx     ← Progress with DOM inspection results
│   │   ├── DOMInspectionPanel.tsx   ← Selector table with confidence
│   │   ├── GeneratedFilesTree.tsx   ← File tree with diff expand
│   │   ├── ValidationSummary.tsx    ← Compile/lint/test badges
│   │   └── PRApprovalPanel.tsx      ← Final approval with diff
│   │
│   ├── registry/
│   │   ├── RegistryTable.tsx        ← Domain-level overview table
│   │   ├── DomainDetail.tsx         ← Individual test/PO list
│   │   └── SyncButton.tsx           ← Trigger manual sync
│   │
│   └── legacy/
│       ├── WorkflowPipeline.tsx     ← Keep for backward compat
│       ├── WorkflowTable.tsx        ← Keep for activity history
│       ├── SessionLog.tsx           ← Keep for both phases
│       └── CreateWorkflowForm.tsx   ← Deprecate (replace with GenerateForm)
│
├── pages/
│   ├── DashboardPage.tsx            ← Redesigned with dual CTA
│   ├── GeneratePage.tsx             ← Phase 1 (form → progress → review)
│   ├── AutomatePage.tsx             ← Phase 2 (upload → progress → review)
│   └── RegistryPage.tsx             ← Test registry browser
│
├── hooks/
│   ├── useWorkflowPolling.ts        ← Shared polling logic (extracted)
│   ├── useFileUpload.ts             ← File upload + validation hook
│   └── useProgressStream.ts         ← SSE/polling for live progress
│
├── api/
│   ├── client.ts                    ← Extend with Phase 1/2 endpoints
│   └── types.ts                     ← Add new type definitions
```

---

### 10.7 UX Interaction Flows

#### Flow A: QA Engineer generates test cases (Phase 1)

```
1. Land on Dashboard
2. Click "Generate Test Cases"
3. Enter ticket ID (e.g., AB#166825) → tab out
   - Repository auto-resolves (shows "voya-frontend → voya-playwright-automation")
   - Profile auto-selects based on repo
4. Click "Generate Test Cases"
5. See live progress (requirement → scenarios → test cases stream in)
6. Workflow pauses at review gate
7. Browse test cases in card view:
   - See 2 flagged as DUPLICATE (yellow badge)
   - See automation scores (10/14 recommended)
   - Expand a card to see full steps
8. Optionally type feedback: "Add edge case for Arabic RTL"
9. Click "Approve & Download Excel"
10. Excel downloads automatically. Done.

Total time: ~5-8 minutes
User actions: 4 clicks + 1 field entry
```

#### Flow B: QA Lead approves and sends to automation (Phase 2)

```
1. Receives Excel from teammate (email/Slack/shared drive)
   OR downloads from Phase 1 completion
2. Opens Dashboard → clicks "Automate from Excel"
3. Drags Excel file into upload zone
   - Preview shows 10 candidates, 4 skipped
   - Config pre-filled from Excel's Summary sheet
4. Enters target URL for DOM inspection: https://stage.voya.com
5. Clicks "Start Automation"
6. Watches progress:
   - Sees DOM inspection results (selectors + confidence)
   - Sees 1 warning about low-confidence selector
   - Notes for dev team: "Add data-testid to toast component"
7. Code generation completes → validation passes → tests pass
8. Reviews generated code in diff viewer
9. Clicks "Approve & Create PR"
10. Gets PR link → shares with team

Total time: ~10-15 minutes
User actions: 5 clicks + 1 file drop + 1 URL entry
```

#### Flow C: Quick check — "Is this already automated?"

```
1. Dashboard → "Registry" (nav link or card)
2. Select repo: voya-playwright-automation
3. See domain coverage table
4. Click "TravelGPT" domain → sees 3 existing tests
5. Knows current coverage before creating a ticket

Total time: ~30 seconds
```

---

### 10.8 Real-Time Updates Strategy

Current approach (5s polling) works but can be improved for the new UX:

| Approach | Phase 1 | Phase 2 | Rationale |
|----------|---------|---------|-----------|
| **Polling (current)** | 3s during progress, 10s at review | 3s during progress | Simple, already works |
| **SSE (Server-Sent Events)** | Preferred for progress streaming | Preferred | True real-time, lower overhead |
| **Optimistic UI** | Show "Approving..." immediately | Show "Creating PR..." immediately | Reduces perceived latency |

**Recommendation:** Start with polling (already works), migrate to SSE for progress nodes in a later iteration. The key UX improvement is not the transport — it's showing **partial results** immediately instead of waiting for all nodes to complete.

---

### 10.9 Mobile / Responsive Considerations

The app is primarily a desktop tool (QA engineers work on laptops), but responsive basics:

```css
/* Breakpoints */
@media (max-width: 900px) {
  .phase-cards { flex-direction: column; }  /* Stack CTAs on dashboard */
  .test-case-card { padding: 0.75rem; }     /* Tighter cards */
  .dom-table { overflow-x: auto; }          /* Horizontal scroll for tables */
}

@media (max-width: 600px) {
  .diff-viewer { font-size: 0.75rem; }      /* Smaller code font */
  .progress-steps { font-size: 0.85rem; }   /* Compact progress */
}
```

---

### 10.10 Accessibility

| Requirement | Implementation |
|-------------|---------------|
| Keyboard navigation | All interactive elements focusable, tab order logical |
| Screen reader | ARIA labels on progress, live regions for status updates |
| Color contrast | All text meets WCAG AA (4.5:1 ratio) — current palette is compliant |
| Status announcements | `aria-live="polite"` on progress panel, `aria-live="assertive"` on errors |
| Focus management | Auto-focus form fields, focus trap in approval modals |

---

### 10.11 Empty States & Error Handling

```
No workflows yet:
┌────────────────────────────────────────────┐
│  No test cases generated yet.              │
│                                             │
│  Get started by entering a ticket ID       │
│  and generating your first test cases.     │
│                                             │
│  [Generate Test Cases →]                   │
└────────────────────────────────────────────┘

Upload validation error:
┌────────────────────────────────────────────┐
│  ⚠️  Invalid Excel format                   │
│                                             │
│  Missing required sheet: "Test Cases"      │
│  Expected columns: test_case_id, title,    │
│  priority, steps                           │
│                                             │
│  [Download template .xlsx]                 │
└────────────────────────────────────────────┘

Workflow failed:
┌────────────────────────────────────────────┐
│  ❌ Generation failed at "generate_test_cases" │
│                                             │
│  Error: LLM response did not match schema  │
│                                             │
│  [↻ Retry]  [View logs]  [Report issue]    │
└────────────────────────────────────────────┘
```

---

## 11. Implementation Milestones

### Milestone 1: Foundation (Week 1-2)

**Goal:** Registry sync + new models + Excel export service

| Task | Files | Effort |
|------|-------|--------|
| Define TestGenerationState model | `backend/app/models/test_generation.py` | S |
| Define AutomationExecutionState model | `backend/app/models/automation_execution.py` | S |
| Define DeduplicationResult model | `backend/app/models/deduplication.py` | S |
| Define AutomationCandidacyResult model | `backend/app/models/candidacy.py` | S |
| Define DOMSnapshot model | `backend/app/models/dom.py` | S |
| Create registry sync script | `scripts/sync_test_registry.py` | M |
| Create initial registry files | `config/knowledge/test_registry/*.yaml` | M |
| Create ExcelExportService | `backend/app/services/excel_export.py` | M |
| Create ExcelImportService | `backend/app/services/excel_import.py` | M |
| Add openpyxl dependency | `pyproject.toml` | S |

### Milestone 2: Phase 1 Agents (Week 2-3)

**Goal:** New agents for dedup + candidacy

| Task | Files | Effort |
|------|-------|--------|
| Create DeduplicationAgent | `backend/app/agents/deduplication.py` | M |
| Create dedup prompt template | `backend/app/prompts/deduplication.md` | M |
| Create AutomationCandidacyAgent | `backend/app/agents/automation_candidacy.py` | M |
| Create candidacy prompt template | `backend/app/prompts/automation_candidacy.md` | M |
| Unit tests for new agents | `tests/unit/agents/` | M |

### Milestone 3: Phase 1 Workflow (Week 3-4)

**Goal:** Working Phase 1 LangGraph workflow

| Task | Files | Effort |
|------|-------|--------|
| Implement test_generation workflow graph | `backend/app/workflows/test_generation.py` | L |
| Create TestGenerationServices protocol | `backend/app/services/test_generation.py` | M |
| Wire up API endpoint for Phase 1 | `backend/app/api/routes/workflows.py` | S |
| Integration tests | `tests/backend_owned/workflows/` | M |
| Connect registry knowledge to retrieve_knowledge node | Update services | S |

### Milestone 4: Phase 2 Foundation (Week 4-5)

**Goal:** Excel-driven automation workflow (without Playwright MCP)

| Task | Files | Effort |
|------|-------|--------|
| Implement automation_execution workflow graph | `backend/app/workflows/automation_execution.py` | L |
| Create AutomationExecutionServices protocol | `backend/app/services/automation_execution.py` | M |
| Excel parsing + validation in workflow | Wire import service | S |
| API endpoint for Phase 2 (accepts Excel upload) | `backend/app/api/routes/workflows.py` | M |
| Integration tests | `tests/backend_owned/workflows/` | M |

### Milestone 5: Playwright MCP Integration (Week 5-7)

**Goal:** DOM inspection feeding into code generation

| Task | Files | Effort |
|------|-------|--------|
| Playwright MCP tool wrapper | `backend/app/tools/playwright_mcp.py` | L |
| DOM snapshot extraction logic | Within tool wrapper | M |
| Selector confidence scoring | Within tool wrapper | S |
| Update AutomationGenerationAgent prompt with DOM context | `backend/app/prompts/automation_generation.md` | M |
| Template-based code generation (reduce LLM work) | `backend/app/services/code_templates.py` | M |
| E2E test with real page inspection | `tests/backend_owned/` | L |

### Milestone 6: Frontend — Phase 1 UX (Week 7-8)

**Goal:** Seamless Phase 1 experience (generate → review → download)

| Task | Files | Effort |
|------|-------|--------|
| New Dashboard with dual CTA cards | `frontend/src/pages/DashboardPage.tsx` | M |
| Router update (add /generate, /automate, /registry routes) | `frontend/src/router.ts`, `App.tsx` | S |
| GenerateForm component (ticket input, auto-resolve repo) | `frontend/src/components/phase1/GenerateForm.tsx` | M |
| GenerateProgress component (live streaming with preview) | `frontend/src/components/phase1/GenerateProgress.tsx` | L |
| TestCaseCard + TestCaseList (card-based review UI) | `frontend/src/components/phase1/TestCaseCard.tsx` | L |
| DedupIndicator component (status badge + detail tooltip) | `frontend/src/components/phase1/DedupIndicator.tsx` | S |
| CandidacyScore component (score bar + factor breakdown) | `frontend/src/components/phase1/CandidacyScore.tsx` | M |
| ApprovalPanel (approve/reject + feedback + Excel download) | `frontend/src/components/phase1/ApprovalPanel.tsx` | M |
| Tabs filter component (All / New / Duplicate / Deferred) | `frontend/src/components/common/Tabs.tsx` | S |
| useWorkflowPolling hook (extract from existing page) | `frontend/src/hooks/useWorkflowPolling.ts` | S |
| API client updates (Phase 1 endpoints) | `frontend/src/api/client.ts` | S |
| New TypeScript types for Phase 1 models | `frontend/src/api/types.ts` | S |

### Milestone 7: Frontend — Phase 2 UX (Week 8-9)

**Goal:** Excel upload → automation → PR review experience

| Task | Files | Effort |
|------|-------|--------|
| FileUpload component (drag-drop with validation) | `frontend/src/components/common/FileUpload.tsx` | M |
| AutomateForm (Excel upload + config + preview) | `frontend/src/components/phase2/AutomateForm.tsx` | L |
| ExcelPreview table (parsed candidates + skip summary) | `frontend/src/components/phase2/ExcelPreview.tsx` | M |
| AutomateProgress (with DOM inspection results panel) | `frontend/src/components/phase2/AutomateProgress.tsx` | L |
| DOMInspectionPanel (selector table + confidence badges) | `frontend/src/components/phase2/DOMInspectionPanel.tsx` | M |
| ConfidenceBadge component (color-coded score pill) | `frontend/src/components/common/ConfidenceBadge.tsx` | S |
| GeneratedFilesTree (file tree + expandable diff) | `frontend/src/components/phase2/GeneratedFilesTree.tsx` | L |
| DiffViewer (syntax-highlighted unified diff) | `frontend/src/components/common/DiffViewer.tsx` | M |
| ValidationSummary (compile/lint/test pass badges) | `frontend/src/components/phase2/ValidationSummary.tsx` | S |
| PRApprovalPanel (approve → create PR + link) | `frontend/src/components/phase2/PRApprovalPanel.tsx` | M |
| API client updates (Phase 2 endpoints + file upload) | `frontend/src/api/client.ts` | M |

### Milestone 8: Frontend — Registry + Polish (Week 9-10)

**Goal:** Test registry browser + UX refinements

| Task | Files | Effort |
|------|-------|--------|
| RegistryPage (domain coverage table) | `frontend/src/pages/RegistryPage.tsx` | M |
| RegistryTable (domain overview with coverage bars) | `frontend/src/components/registry/RegistryTable.tsx` | M |
| DomainDetail (expandable test + PO list) | `frontend/src/components/registry/DomainDetail.tsx` | M |
| SyncButton (trigger manual registry sync) | `frontend/src/components/registry/SyncButton.tsx` | S |
| ProgressBar component (animated, reusable) | `frontend/src/components/common/ProgressBar.tsx` | S |
| Empty states (no workflows, invalid Excel, failures) | Various | M |
| Error boundaries + toast notifications | `frontend/src/components/common/` | M |
| Responsive adjustments (tablet/smaller screens) | `frontend/src/styles/` | S |
| Accessibility audit (ARIA labels, focus management) | Various | M |

### Milestone 9: Feedback Loop & Optimization (Week 10-11)

**Goal:** Registry auto-update + cost tracking + refinement

| Task | Files | Effort |
|------|-------|--------|
| Phase 2 → registry sync (post-PR merge) | Hook/scheduled job | M |
| Token usage tracking per workflow | Observability layer | S |
| Model tier configuration (4o vs 4o-mini per node) | Config | S |
| Flaky test detection in registry | Registry sync update | M |
| Progressive Excel output (stream sheets as nodes complete) | Service update | M |
| SSE integration for real-time progress (optional upgrade) | Backend + Frontend | L |

---

## 12. File & Module Plan

### New Files

```
backend/app/
├── models/
│   ├── test_generation.py          ← Phase 1 workflow state
│   ├── automation_execution.py     ← Phase 2 workflow state
│   ├── deduplication.py            ← Dedup result models
│   ├── candidacy.py                ← Automation candidacy models
│   └── dom.py                      ← DOM snapshot models
├── agents/
│   ├── deduplication.py            ← DeduplicationAgent
│   └── automation_candidacy.py     ← AutomationCandidacyAgent
├── prompts/
│   ├── deduplication.md            ← Dedup prompt template
│   └── automation_candidacy.md     ← Candidacy scoring prompt
├── workflows/
│   ├── test_generation.py          ← Phase 1 LangGraph workflow
│   └── automation_execution.py     ← Phase 2 LangGraph workflow
├── services/
│   ├── excel_export.py             ← TestCase → .xlsx
│   ├── excel_import.py             ← .xlsx → TestCase
│   ├── test_generation.py          ← Phase 1 service protocol
│   ├── automation_execution.py     ← Phase 2 service protocol
│   └── code_templates.py           ← Template-based code gen
└── tools/
    └── playwright_mcp.py           ← Playwright MCP wrapper

config/knowledge/
└── test_registry/
    ├── _schema.yaml
    ├── login.yaml
    ├── accounts.yaml
    ├── dashboard.yaml
    ├── investments.yaml
    ├── retirement.yaml
    ├── claims.yaml
    └── ...

scripts/
└── sync_test_registry.py           ← Registry sync script
```

### Modified Files

```
backend/app/
├── api/routes/workflows.py         ← New endpoints for Phase 1 & 2
├── core/constants.py               ← New WorkflowType enum values
├── services/live.py                ← Factor out Phase 1 vs Phase 2 services
└── workflows/qa.py                 ← Deprecate (keep for backward compat, wrap Phase 1+2)

pyproject.toml                       ← Add openpyxl dependency
```

### New Frontend Files

```
frontend/src/
├── pages/
│   ├── DashboardPage.tsx            ← Redesigned (dual CTA + activity table)
│   ├── GeneratePage.tsx             ← NEW: Phase 1 (form → progress → review)
│   ├── AutomatePage.tsx             ← NEW: Phase 2 (upload → progress → review)
│   └── RegistryPage.tsx             ← NEW: Test registry browser
│
├── components/
│   ├── common/
│   │   ├── ProgressBar.tsx          ← NEW: Animated progress indicator
│   │   ├── FileUpload.tsx           ← NEW: Drag-drop file upload
│   │   ├── DiffViewer.tsx           ← NEW: Syntax-highlighted diff
│   │   ├── Tabs.tsx                 ← NEW: Tab filter component
│   │   ├── Card.tsx                 ← NEW: Collapsible card container
│   │   └── ConfidenceBadge.tsx      ← NEW: Score/confidence pill
│   │
│   ├── phase1/
│   │   ├── GenerateForm.tsx         ← NEW: Ticket input form
│   │   ├── GenerateProgress.tsx     ← NEW: Live progress with preview
│   │   ├── TestCaseCard.tsx         ← NEW: Individual test case card
│   │   ├── TestCaseList.tsx         ← NEW: Filtered list of cards
│   │   ├── DedupIndicator.tsx       ← NEW: Dedup status badge + detail
│   │   ├── CandidacyScore.tsx       ← NEW: Automation score visualization
│   │   └── ApprovalPanel.tsx        ← NEW: Approve/reject + download
│   │
│   ├── phase2/
│   │   ├── AutomateForm.tsx         ← NEW: Excel upload + config
│   │   ├── ExcelPreview.tsx         ← NEW: Preview table after upload
│   │   ├── AutomateProgress.tsx     ← NEW: Progress + DOM inspection
│   │   ├── DOMInspectionPanel.tsx   ← NEW: Selector confidence table
│   │   ├── GeneratedFilesTree.tsx   ← NEW: File tree + diff expand
│   │   ├── ValidationSummary.tsx    ← NEW: Compile/lint/test badges
│   │   └── PRApprovalPanel.tsx      ← NEW: Final approval + PR link
│   │
│   └── registry/
│       ├── RegistryTable.tsx        ← NEW: Domain coverage overview
│       ├── DomainDetail.tsx         ← NEW: Test/PO detail list
│       └── SyncButton.tsx           ← NEW: Manual sync trigger
│
├── hooks/
│   ├── useWorkflowPolling.ts        ← NEW: Extracted polling logic
│   ├── useFileUpload.ts             ← NEW: File upload + validation
│   └── useProgressStream.ts         ← NEW: SSE/polling for live updates
│
└── styles/
    └── app.css                      ← MODIFY: Add new component styles
```

### Modified Frontend Files

```
frontend/src/
├── App.tsx                          ← Update route matching for new pages
├── router.ts                        ← Add new route definitions
├── api/client.ts                    ← Add Phase 1/2 API methods + file upload
└── api/types.ts                     ← Add new type definitions
```

---

## 13. Migration Strategy

### Backward Compatibility

The existing `qa.py` workflow is **not deleted** — it's preserved as a "full pipeline" option:

```python
# backend/app/workflows/qa.py (updated)

async def run_full_pipeline(ticket_id: str, repository: str, profile: str):
    """Legacy: runs Phase 1 + Phase 2 in sequence (original behavior)."""
    # 1. Run Phase 1
    phase1_result = await run_test_generation(ticket_id, repository, profile)
    # 2. Auto-feed into Phase 2 (skip human editing)
    await run_automation_execution(phase1_result.excel_path, repository, profile)
```

### Rollout Plan

```
Week 1-4:  Phase 1 workflow available alongside existing qa.py
           Users can choose: "Generate test cases only" vs "Full pipeline"
           
Week 4-7:  Phase 2 workflow available
           Users can choose: "Upload Excel → automate" independently
           
Week 7-9:  Full pipeline mode refactored to call Phase 1 → Phase 2 internally
           Original qa.py becomes a thin orchestrator
           
Week 9+:   Deprecate direct qa.py usage in favor of explicit Phase 1/Phase 2
```

### API Endpoints (New)

```
POST /api/workflows/test-generation
  Body: { ticket_id, repository, automation_profile }
  Returns: { workflow_id, status }

GET /api/workflows/{workflow_id}/excel
  Returns: .xlsx file download

POST /api/workflows/automation-execution
  Body: multipart/form-data { excel_file, repository, automation_profile, target_url? }
  Returns: { workflow_id, status }

GET /api/workflows/{workflow_id}/status
  Returns: { phase, node, status, progress }
```

---

## 14. Open Questions

| # | Question | Impact | Suggested Default |
|---|----------|--------|-------------------|
| 1 | Should Phase 2 support batch (multiple test cases per run) or single test case at a time? | Execution time vs. granularity | Batch with configurable batch_size |
| 2 | Where to store generated Excel files? (local filesystem vs. blob storage vs. DB) | Scalability, multi-user | Blob storage (Azure Blob) with URL in DB |
| 3 | Should Playwright MCP run headless or headed during DOM inspection? | CI compatibility vs. debugging | Headless default, headed via config flag |
| 4 | How often should registry sync run? (per-workflow, nightly, on-demand) | Freshness vs. cost | Delta sync pre-workflow + full nightly |
| 5 | Should the Excel allow adding completely NEW test cases (not from Phase 1)? | Flexibility | Yes — Phase 2 accepts any conforming Excel |
| 6 | What happens when target app requires authentication for DOM inspection? | Playwright MCP limitations | Use stored session/cookies or pre-auth step |
| 7 | Should we version the Excel schema for future evolution? | Forward compat | Yes — include schema_version in Summary sheet |
| 8 | Keep current WorkspaceGenerationAgent (Cursor-based) as alternative to Playwright MCP? | Dual path support | Yes — Playwright MCP for UI, Workspace for non-UI |
| 9 | Should dedup agent also check the API automation repo (tbo-api-automation)? | Cross-surface dedup | Yes — registry covers both UI and API repos |
| 10 | How to handle multi-page flows in Playwright MCP (login → navigate → target page)? | Complex test setup | Auth fixture + sequential DOM snapshots per page |

---

## Summary

```
┌──────────────────────────────────────────────────────────────────────┐
│                                                                       │
│   BEFORE: Ticket ──────────────── 24 nodes ──────────────── PR       │
│           (single monolithic workflow, 15-25 min, 250K tokens)        │
│                                                                       │
│   AFTER:                                                              │
│                                                                       │
│   Phase 1: Ticket ── 10 nodes ── Excel    (5-8 min, ~80K tokens)     │
│                                    │                                  │
│                          [Human reviews/edits]                        │
│                                    │                                  │
│   Phase 2: Excel ── 15 nodes ── PR        (10-15 min, ~100K tokens)  │
│                                                                       │
│   KEY WINS:                                                           │
│   - 60% faster to first human review                                 │
│   - 30% cheaper per run (tiered models + less rework)                │
│   - Human editable artifact between phases                           │
│   - Real DOM selectors via Playwright MCP                            │
│   - No duplicate automation (registry-backed dedup)                  │
│   - Intelligent automation decisions (scoring model)                 │
│                                                                       │
└──────────────────────────────────────────────────────────────────────┘
```

---

*Document location: `docs/roadmap-phase-split.md`*  
*Next step: Review this roadmap and discuss open questions before implementation.*
