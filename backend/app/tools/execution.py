import asyncio
import os
import re
import shlex
import signal
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from time import monotonic

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.exceptions import UnsafeOperationError

_MAX_REPORT_BYTES = 5_000_000
_MAX_REPORTS = 100
_MAX_TOTAL_REPORT_BYTES = 20_000_000
_REPORT_NAME = re.compile(
    r"^(?:TEST-.+|pytest(?:-.+)?|junit(?:-.+)?|testng-results)\.xml$", re.IGNORECASE
)


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timed_out: bool = False


@dataclass(frozen=True)
class ResolvedCommand:
    executable: str
    args: tuple[str, ...]


class CommandType(StrEnum):
    COMPILE = "compile"
    LINT = "lint"
    UNIT_TEST = "unit_test"
    TARGETED_TEST = "targeted_test"


class ExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    automation_profile: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    command_type: CommandType
    target: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_target(self) -> "ExecutionRequest":
        if self.command_type == CommandType.TARGETED_TEST and not self.target:
            raise ValueError("target is required for targeted tests")
        if self.target:
            path = Path(self.target)
            if (
                self.target.startswith("-")
                or path.is_absolute()
                or ".." in path.parts
                or "\x00" in self.target
            ):
                raise ValueError("target must be repository-relative")
            if not re.fullmatch(r"[A-Za-z0-9_./:@-]+", self.target):
                raise ValueError("target contains unsupported characters")
        return self


class _ValidationProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    compile_command: str
    lint_command: str
    unit_test_command: str
    targeted_test_command: str


class _SetupProfile(BaseModel):
    """Post-install setup commands (e.g. browser installation for Playwright)."""

    model_config = ConfigDict(extra="ignore")
    commands: list[str] = Field(default_factory=list, max_length=10)


class _SafetyProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    allowed_command_types: set[CommandType]


class _Profile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    validation: _ValidationProfile
    setup: _SetupProfile = Field(default_factory=_SetupProfile)
    safety: _SafetyProfile


class CommandValidator:
    _command_field = {
        CommandType.COMPILE: "compile_command",
        CommandType.LINT: "lint_command",
        CommandType.UNIT_TEST: "unit_test_command",
        CommandType.TARGETED_TEST: "targeted_test_command",
    }

    def __init__(
        self,
        profile_root: Path,
        allowed_executables: frozenset[str] = frozenset(
            {"python", "pytest", "ruff", "mypy", "npm", "npx", "dotnet", "mvn", "gradle", "./mvnw"}
        ),
    ) -> None:
        self.profile_root = profile_root.resolve()
        self.allowed_executables = allowed_executables

    def _load_profile(self, automation_profile: str) -> _Profile:
        path = (self.profile_root / f"{automation_profile}.yaml").resolve()
        if not path.is_relative_to(self.profile_root) or not path.is_file() or path.is_symlink():
            raise UnsafeOperationError("Automation profile does not exist")
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        profile = _Profile.model_validate(raw)
        if profile.name != automation_profile:
            raise UnsafeOperationError("Automation profile name does not match filename")
        return profile

    def resolve(self, request: ExecutionRequest) -> ResolvedCommand:
        profile = self._load_profile(request.automation_profile)
        if request.command_type not in profile.safety.allowed_command_types:
            raise UnsafeOperationError("Command type is not allowed by the automation profile")
        template = getattr(profile.validation, self._command_field[request.command_type])
        if "{target}" in template and not request.target:
            raise UnsafeOperationError("This command requires a target")
        rendered = template.replace("{target}", request.target or "")
        command = shlex.split(rendered)
        if not command or command[0] not in self.allowed_executables:
            raise UnsafeOperationError("Profile resolves to a non-allowlisted executable")
        if command[0] == "python" and "-c" in command[1:]:
            raise UnsafeOperationError("Inline interpreter execution is forbidden")
        return ResolvedCommand(command[0], tuple(command[1:]))

    def resolve_setup_commands(self, automation_profile: str) -> list[ResolvedCommand]:
        """Return validated setup commands from the profile (e.g. browser install).

        Each command is validated against the allowlisted executables. Commands
        that fail validation are silently skipped to avoid blocking test execution
        due to a misconfigured profile entry.
        """
        profile = self._load_profile(automation_profile)
        resolved: list[ResolvedCommand] = []
        for template in profile.setup.commands:
            parts = shlex.split(template)
            if not parts or parts[0] not in self.allowed_executables:
                continue  # Skip non-allowlisted commands silently.
            if parts[0] == "python" and "-c" in parts[1:]:
                continue  # No inline interpreter execution.
            resolved.append(ResolvedCommand(parts[0], tuple(parts[1:])))
        return resolved


class AllowlistedExecutor:
    """Executes fixed binaries with argv only; shell strings are intentionally unsupported."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        allowed_executables: frozenset[str] = frozenset(
            {
                "git",
                "python",
                "pytest",
                "ruff",
                "mypy",
                "npm",
                "npx",
                "dotnet",
                "mvn",
                "gradle",
                "./mvnw",
            }
        ),
        timeout_seconds: float = 600,
        max_output_bytes: int = 1_000_000,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.root = workspace_root.resolve()
        self.allowed = allowed_executables
        self.timeout = timeout_seconds
        self.max_output_bytes = max_output_bytes

    def resolve_workspace(self, relative: str | Path) -> Path:
        requested = Path(relative)
        if requested.is_absolute() or ".." in requested.parts:
            raise UnsafeOperationError("Workspace path must be relative")
        resolved = (self.root / requested).resolve()
        if not resolved.is_relative_to(self.root):
            raise UnsafeOperationError("Workspace path escapes configured root")
        return resolved

    async def execute_profile(
        self,
        command: ResolvedCommand,
        *,
        cwd: str | Path,
    ) -> CommandResult:
        return await self._execute(
            command.executable, list(command.args), cwd=cwd, env={"CI": "true"}
        )

    async def execute_git(
        self, args: list[str], *, cwd: str | Path, input_bytes: bytes | None = None
    ) -> CommandResult:
        return await self._execute("git", args, cwd=cwd, input_bytes=input_bytes)

    async def _execute(
        self,
        executable: str,
        args: list[str],
        *,
        cwd: str | Path,
        env: dict[str, str] | None = None,
        input_bytes: bytes | None = None,
    ) -> CommandResult:
        safe_executable = Path(executable).name == executable or (
            executable.startswith("./")
            and "/" not in executable[2:]
            and executable not in {"./", "./.."}
        )
        if executable not in self.allowed or not safe_executable:
            raise UnsafeOperationError(f"Executable is not allowlisted: {executable}")
        if len(args) > 200 or any(
            len(argument) > 10_000 or "\x00" in argument or "\n" in argument for argument in args
        ):
            raise UnsafeOperationError("Command arguments contain invalid characters")
        directory = self.resolve_workspace(cwd)
        if not directory.is_dir():
            raise UnsafeOperationError("Working directory does not exist")
        provided_env = env or {}
        allowed_env_keys = {"CI", "LANG", "LC_ALL", "NODE_ENV", "PYTHONPATH"}
        if not provided_env.keys() <= allowed_env_keys:
            raise UnsafeOperationError("Environment contains non-allowlisted variables")
        base_path = os.environ.get("PATH", "")
        # Ensure the user-local bin (pip install --user target) is on PATH so that
        # executables like pytest, ruff, etc. are discoverable at runtime.
        user_bin = str(Path.home() / ".local" / "bin")
        if user_bin not in base_path:
            base_path = f"{user_bin}:{base_path}"
        # Prepend workspace virtualenv bin directory to PATH when present so that
        # cloned repositories with their own .venv or venv can use executables
        # (pytest, ruff, etc.) installed in that environment.
        for venv_dir_name in (".venv", "venv"):
            venv_bin = directory / venv_dir_name / "bin"
            if venv_bin.is_dir() and not venv_bin.is_symlink():
                base_path = f"{venv_bin}:{base_path}"
                break
        safe_env = {
            "PATH": base_path,
            "HOME": os.environ.get("HOME", ""),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            **provided_env,
        }
        started = monotonic()
        if os.name == "nt":
            process = await asyncio.create_subprocess_exec(
                executable,
                *args,
                cwd=directory,
                env=safe_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.PIPE if input_bytes is not None else None,
                creationflags=0x00000200,
            )
        else:
            process = await asyncio.create_subprocess_exec(
                executable,
                *args,
                cwd=directory,
                env=safe_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.PIPE if input_bytes is not None else None,
                start_new_session=True,
            )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(input=input_bytes), timeout=self.timeout
            )
        except TimeoutError:
            await self._kill_process_tree(process)
            stdout, stderr = await process.communicate()
            stdout_text, stderr_text = self._bounded_output(stdout, stderr)
            return CommandResult(
                -1,
                stdout_text,
                stderr_text,
                monotonic() - started,
                True,
            )
        if process.returncode is None:
            raise RuntimeError("Command completed without an exit code")
        stdout_text, stderr_text = self._bounded_output(stdout, stderr)
        return CommandResult(
            process.returncode,
            stdout_text,
            stderr_text,
            monotonic() - started,
        )

    async def _kill_process_tree(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            return
        if os.name == "nt":
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
            if process.returncode is None:
                process.kill()
            return
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            return

    def _bounded_output(self, stdout: bytes, stderr: bytes) -> tuple[str, str]:
        stdout_bytes = stdout[: self.max_output_bytes]
        remaining = self.max_output_bytes - len(stdout_bytes)
        stderr_bytes = stderr[:remaining]
        return (
            stdout_bytes.decode(errors="replace"),
            stderr_bytes.decode(errors="replace"),
        )

    def parse_test_reports(self, workspace: str | Path) -> tuple[dict[str, int], list[str]]:
        root = self.resolve_workspace(workspace)
        totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
        failed: list[str] = []
        report_count = 0
        total_bytes = 0
        for directory, directory_names, filenames in os.walk(root, followlinks=False):
            directory_names[:] = [
                name
                for name in directory_names
                if name not in {".git", "node_modules", "venv", ".venv"}
                and not (Path(directory) / name).is_symlink()
            ]
            for filename in filenames:
                if not _REPORT_NAME.fullmatch(filename):
                    continue
                report_count += 1
                if report_count > _MAX_REPORTS:
                    raise UnsafeOperationError("Test report count exceeds the safety limit")
                path = Path(directory) / filename
                if path.is_symlink():
                    raise UnsafeOperationError("Symlinked test reports are forbidden")
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    raise UnsafeOperationError("Test report path escapes the workspace")
                size = resolved.stat().st_size
                total_bytes += size
                if size > _MAX_REPORT_BYTES or total_bytes > _MAX_TOTAL_REPORT_BYTES:
                    raise UnsafeOperationError("Test report size exceeds the safety limit")
                try:
                    payload = resolved.read_bytes()
                    upper_payload = payload.upper()
                    if b"<!DOCTYPE" in upper_payload or b"<!ENTITY" in upper_payload:
                        raise ElementTree.ParseError("DTD and entity declarations are forbidden")
                    xml_root = ElementTree.fromstring(payload)  # noqa: S314
                    self._collect_test_report(xml_root, totals, failed)
                except (ElementTree.ParseError, OSError):
                    totals["errors"] += 1
                    failed.append(f"malformed-report:{resolved.relative_to(root).as_posix()}")
        return totals, failed

    @staticmethod
    def _collect_test_report(
        root: ElementTree.Element, totals: dict[str, int], failed: list[str]
    ) -> None:
        suites = (
            [root]
            if root.tag.rsplit("}", 1)[-1] == "testsuite"
            else list(root.findall(".//testsuite"))
        )
        for suite in suites:
            for key in totals:
                raw = suite.attrib.get(key)
                if raw and raw.isdecimal():
                    totals[key] += int(raw)
            for case in suite.findall(".//testcase"):
                if case.find("./failure") is None and case.find("./error") is None:
                    continue
                class_name = case.attrib.get("classname", "").strip()
                test_name = case.attrib.get("name", "unknown").strip()
                failed.append(f"{class_name}::{test_name}" if class_name else test_name)


class ProfiledExecutionService:
    def __init__(self, validator: CommandValidator, executor: AllowlistedExecutor) -> None:
        self.validator = validator
        self.executor = executor

    async def execute(self, request: ExecutionRequest, workspace: str | Path) -> CommandResult:
        command = self.validator.resolve(request)
        return await self.executor.execute_profile(command, cwd=workspace)
