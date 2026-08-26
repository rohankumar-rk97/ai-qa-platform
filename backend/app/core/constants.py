from enum import StrEnum


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class WorkflowStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    BLOCKED = "blocked"
    FAILED = "failed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# Statuses that may still be interrupted by the operator.
CANCELLABLE_WORKFLOW_STATUSES = frozenset(
    {
        WorkflowStatus.QUEUED,
        WorkflowStatus.RUNNING,
        WorkflowStatus.WAITING_APPROVAL,
        WorkflowStatus.APPROVED,
    }
)


PROTECTED_BRANCHES = frozenset({"main", "master"})


class WorkflowType(StrEnum):
    """Discriminator stored in workflow state to select the correct graph."""

    QA = "qa"
    """Legacy monolithic workflow (Phase 1 + Phase 2 combined)."""

    GENERATION = "generation"
    """Phase 1: Test Case Generation only (ticket → Excel)."""

    AUTOMATION = "automation"
    """Phase 2: Automation Execution only (Excel → PR)."""
