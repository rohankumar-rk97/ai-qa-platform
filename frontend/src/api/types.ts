export type WorkflowStatus =
  | "queued"
  | "running"
  | "waiting_approval"
  | "approved"
  | "rejected"
  | "blocked"
  | "failed"
  | "completed"
  | "cancelled";

export type ApprovalDecision = "approve" | "reject" | "request_changes";

export interface CreateWorkflowRequest {
  ticket_id: string;
  /** Optional override. When omitted, resolved from the work item's linked git commit/PR. */
  repository?: string;
  automation_profile?: string;
}

export interface WorkflowSummary {
  id: string;
  ticket_id: string;
  repository: string;
  automation_profile: string;
  status: WorkflowStatus;
  workflow_type: "generation" | "automation" | null;
  test_case_count: number;
  has_automation: boolean;
  pull_request_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowStatusResponse {
  id: string;
  status: WorkflowStatus;
  node: string | null;
  message: string | null;
  updated_at: string;
}

export interface TestStep {
  order: number;
  action: string;
  expected_result: string;
}

export interface TestCase {
  id: string;
  scenario_id: string;
  title: string;
  requirement_ids: string[];
  priority: string;
  test_type: string;
  preconditions: string[];
  test_data: Record<string, unknown>;
  steps: TestStep[];
  expected_result: string;
  automation_candidate: boolean;
  risk: string | null;
}

export interface TestCaseValidationResult {
  passed: boolean;
  coverage_score: number;
  quality_score: number;
  missing_scenarios: string[];
  duplicate_tests: string[];
  invalid_tests: string[];
  recommendations: string[];
}

export interface Requirement {
  id: string;
  ticket_id: string;
  summary: string;
  description: string;
  acceptance_criteria: Array<{ id: string; text: string; source: string; uncertainty?: string | null }>;
  functional_requirements: string[];
  business_rules: Array<{ id: string; text: string; source: string; uncertainty?: string | null }>;
  ambiguities: string[];
  unknowns: string[];
}

export interface AutomationPlan {
  test_case_id: string;
  framework: string;
  reusable_components: string[];
  files_to_modify: string[];
  files_to_create: string[];
  methods_to_reuse: string[];
  methods_to_create: string[];
  implementation_steps: string[];
}

export interface CodeChange {
  path: string;
  change_type: string;
  unified_diff: string;
  lines_added: number;
  lines_removed: number;
  rationale: string;
}

export interface CodeValidationResult {
  passed: boolean;
  compile_passed: boolean;
  lint_passed: boolean;
  tests_passed: boolean;
  errors: string[];
  attempt: number;
}

export interface ExecutionResult {
  command_type: string;
  exit_code: number;
  stdout: string;
  stderr: string;
  test_results: Record<string, number>;
  failed_tests: string[];
  duration_seconds: number;
  timed_out: boolean;
}

export interface PullRequest {
  id: string;
  url: string;
  title: string;
  source_branch: string;
  target_branch: string;
  status: string;
}

export type DiscrepancyKind =
  | "extra_change"
  | "scope_creep"
  | "contradicts_requirement"
  | "missing_implementation";

export type CriteriaStatus = "fully_met" | "partially_met" | "not_met" | "cannot_determine";

export interface CodeChangeDiscrepancy {
  kind: DiscrepancyKind;
  severity: string;
  file_path: string;
  description: string;
  related_requirement: string | null;
}

export interface AcceptanceCriteriaGap {
  criterion: string;
  status: CriteriaStatus;
  evidence: string;
  gap_description: string;
}

export interface RequirementValidationResult {
  aligned: boolean;
  summary: string;
  discrepancies: CodeChangeDiscrepancy[];
  criteria_assessment: AcceptanceCriteriaGap[];
  extra_changes_summary: string;
  coverage_ratio: number;
  recommendations: string[];
}

export interface WorkflowDetail {
  id: string;
  ticket_id: string;
  repository: string;
  automation_profile: string;
  status: WorkflowStatus;
  requirement: Requirement | null;
  requirement_validation: RequirementValidationResult | null;
  test_cases: TestCase[];
  test_validation: TestCaseValidationResult | null;
  approval_status: ApprovalDecision | null;
  approval_feedback: string | null;
  automation_plans: AutomationPlan[];
  code_changes: CodeChange[];
  code_validation: CodeValidationResult | null;
  execution_result: ExecutionResult | null;
  pull_request: PullRequest | null;
  errors: Array<{ code: string; message: string; node?: string | null; severity?: string }>;
}

export interface ApprovalRequest {
  decision: ApprovalDecision;
  feedback?: string;
  gate?: string;
}

/** Details the worker records alongside an event; absent for coarse lifecycle events. */
export interface WorkflowEventPayload {
  node?: string | null;
  status?: string;
  duration_ms?: number;
  agent?: string | null;
  model?: string | null;
  error?: { type?: string; message?: string };
  [key: string]: unknown;
}

export interface WorkflowEvent {
  id: string;
  workflow_id: string;
  event_type: string;
  payload: WorkflowEventPayload;
  actor_id: string | null;
  created_at: string;
}

export interface DiffResponse {
  workflow_id: string;
  branch: string | null;
  unified_diff: string;
  files_changed: string[];
  lines_added: number;
  lines_removed: number;
}

export interface AutomationResponse {
  workflow_id: string;
  plans: AutomationPlan[];
  code_changes: CodeChange[];
  code_validation: CodeValidationResult | null;
  execution_result: ExecutionResult | null;
}


// ─── Phase Split Types ───────────────────────────────────────────────────────

export type WorkflowType = "generation" | "automation";

export type DedupStatus = "new" | "duplicate" | "extend" | "supersede";
export type AutomationSurface = "ui" | "api" | "hybrid";
export type AutomationRecommendation =
  | "automate_ui"
  | "automate_api"
  | "automate_hybrid"
  | "extend_existing"
  | "manual_only"
  | "defer";

export interface DeduplicationResult {
  test_case_id: string;
  dedup_status: DedupStatus;
  confidence: number;
  matching_tests: string[];
  reasoning: string;
  recommendation: string;
}

export interface AutomationCandidacyResult {
  test_case_id: string;
  automation_score: number;
  factors_for: string[];
  factors_against: string[];
  confidence: number;
  candidate: boolean;
  surface: AutomationSurface;
  recommendation: AutomationRecommendation;
  reasoning: string;
  suggested_test_file: string | null;
  reusable_page_objects: string[];
  new_page_objects_needed: string[];
}

export interface DOMElement {
  role: string;
  name: string;
  selector_primary: string;
  selector_fallbacks: string[];
  confidence: number;
  visible: boolean;
  enabled: boolean;
}

export interface DOMSnapshot {
  url: string;
  page_title: string;
  timestamp: string;
  elements: DOMElement[];
  forms: Array<{ name: string | null; fields: string[] }>;
}

export interface TestGenerationProgress {
  workflow_id: string;
  status: WorkflowStatus;
  node: string | null;
  progress_pct: number;
  test_cases_count: number;
  scenarios_count: number;
  dedup_done: boolean;
  candidacy_done: boolean;
}

export interface CreateTestGenerationRequest {
  ticket_id: string;
  repository?: string;
  automation_profile?: string;
}

export interface TestGenerationDetail {
  id: string;
  ticket_id: string;
  repository: string;
  automation_profile: string;
  status: WorkflowStatus;
  requirement: Requirement | null;
  requirement_validation: RequirementValidationResult | null;
  test_cases: TestCase[];
  test_validation: TestCaseValidationResult | null;
  dedup_results: DeduplicationResult[];
  candidacy_results: AutomationCandidacyResult[];
  approval_status: ApprovalDecision | null;
  excel_path: string | null;
  errors: Array<{ code: string; message: string; node?: string | null }>;
}

export interface CreateAutomationExecutionRequest {
  repository: string;
  automation_profile: string;
  target_url?: string;
}

export interface AutomationExecutionDetail {
  id: string;
  repository: string;
  automation_profile: string;
  status: WorkflowStatus;
  test_cases: TestCase[];
  automation_candidates: TestCase[];
  automation_plans: AutomationPlan[];
  code_changes: CodeChange[];
  code_validation: CodeValidationResult | null;
  execution_result: ExecutionResult | null;
  dom_snapshots: DOMSnapshot[];
  pull_request: PullRequest | null;
  final_approval_status: ApprovalDecision | null;
  errors: Array<{ code: string; message: string; node?: string | null }>;
}

export interface RegistryDomain {
  domain: string;
  source_repo: string;
  test_count: number;
  page_object_count: number;
  stability_pct: number;
  last_synced: string;
}

export interface RegistryTestEntry {
  method: string;
  title: string;
  file_path: string;
  markers: string[];
  surface: string;
  stability: string;
  covers: string[];
}

export interface PageObjectEntry {
  class_name: string;
  module: string;
  elements_module: string | null;
  actions: string[];
  selectors_count: number;
  domain: string;
}

export interface FrameworkStructure {
  apps_dir: string;
  tests_dir: string;
  core_dir: string;
  config_dir: string;
  data_dir: string;
  app_module_pattern: string;
  test_file_pattern: string;
}

export interface FrameworkOverview {
  framework: string;
  profile: string;
  source_repo: string;
  page_objects: PageObjectEntry[];
  structure: FrameworkStructure;
  base_class: string;
  available_base_actions: string[];
  generation_rules: string[];
  dependencies: string[];
  markers: string[];
}

export interface WorkflowActivityItem {
  id: string;
  type: WorkflowType;
  ticket_id: string | null;
  status: WorkflowStatus;
  output_label: string | null;
  output_url: string | null;
  created_at: string;
}

// ─── API Logs Types ──────────────────────────────────────────────────────────

export interface LogEntry {
  id: string;
  workflow_id: string;
  ticket_id: string;
  event_type: string;
  node: string | null;
  status: string | null;
  error_type: string | null;
  error_message: string | null;
  duration_ms: number | null;
  agent: string | null;
  model: string | null;
  payload: Record<string, unknown>;
  actor_id: string | null;
  created_at: string;
}

export interface LogListResponse {
  items: LogEntry[];
  total: number;
  page: number;
  page_size: number;
}

export interface LogFilters {
  page?: number;
  page_size?: number;
  event_type?: string;
  status?: string;
  workflow_id?: string;
  node?: string;
  search?: string;
  from?: string;
  to?: string;
}

// ─── Debug Bundle Types ──────────────────────────────────────────────────────

export interface DebugEventEntry {
  id: string;
  event_type: string;
  node: string | null;
  status: string | null;
  duration_ms: number | null;
  agent: string | null;
  model: string | null;
  token_usage: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number } | null;
  error: { type?: string; message?: string } | null;
  created_at: string;
}

export interface DebugArtifactSummary {
  artifact_type: string;
  created_at: string;
  content: Record<string, unknown>;
}

export interface DebugWorkflowError {
  code: string;
  message: string;
  node: string | null;
  severity: string;
  retryable: boolean;
  occurred_at: string | null;
}

export interface DebugStateContext {
  current_node: string | null;
  status: string | null;
  pending_gate: string | null;
  code_fix_attempt: number | null;
  last_error: string | null;
  approval_status: string | null;
}

export interface WorkflowDebugBundle {
  workflow_id: string;
  ticket_id: string;
  repository: string;
  automation_profile: string;
  status: string;
  created_at: string;
  updated_at: string;
  events: DebugEventEntry[];
  execution_result: DebugArtifactSummary | null;
  code_validation: DebugArtifactSummary | null;
  errors_artifact: DebugArtifactSummary | null;
  workflow_errors: DebugWorkflowError[];
  state_context: DebugStateContext;
  total_events: number;
  total_duration_ms: number;
  total_tokens: number;
  error_count: number;
  llm_call_count: number;
}
