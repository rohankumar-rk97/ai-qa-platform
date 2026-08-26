class PlatformError(Exception):
    code = "platform_error"


class ConfigurationError(PlatformError):
    code = "configuration_error"


class IntegrationError(PlatformError):
    code = "integration_error"

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class WorkflowConflictError(PlatformError):
    code = "workflow_conflict"


class UnsafeOperationError(PlatformError):
    code = "unsafe_operation"


class WorkflowCancelledError(PlatformError):
    """Raised when a workflow was stopped by an operator mid-execution."""

    code = "workflow_cancelled"
