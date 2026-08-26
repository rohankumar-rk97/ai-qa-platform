from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from string import Formatter
from types import MappingProxyType
from typing import Any

import yaml


class PromptError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PromptTemplate:
    name: str
    version: str
    system: str
    user: str

    def render(self, **values: object) -> tuple[str, str]:
        required = {
            field
            for text in (self.system, self.user)
            for _, field, _, _ in Formatter().parse(text)
            if field
        }
        if missing := required - values.keys():
            raise PromptError(f"Missing prompt values: {', '.join(sorted(missing))}")
        rendered = MappingProxyType({key: _stringify(value) for key, value in values.items()})
        return self.system.format_map(rendered), self.user.format_map(rendered)


class PromptLoader:
    def __init__(self, root: Path | None = None) -> None:
        self._root = root or Path(__file__).parent / "templates"
        self._cache: dict[tuple[str, str], PromptTemplate] = {}

    def load(self, name: str, version: str = "v1") -> PromptTemplate:
        key = (name, version)
        if key not in self._cache:
            self._cache[key] = self._read(name, version)
        return self._cache[key]

    def _read(self, name: str, version: str) -> PromptTemplate:
        if not name.replace("_", "").isalnum() or not version.replace(".", "").isalnum():
            raise PromptError("Unsupported prompt name or version")
        path = self._root / name / f"{version}.yaml"
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise PromptError(f"Unable to load prompt {name}@{version}") from exc
        if not isinstance(raw, dict):
            raise PromptError("Prompt file must contain a mapping")
        data: dict[str, Any] = raw
        system, user = data.get("system"), data.get("user")
        if (
            data.get("name") != name
            or str(data.get("version")) != version
            or not isinstance(system, str)
            or not isinstance(user, str)
        ):
            raise PromptError(f"Invalid prompt definition {name}@{version}")
        return PromptTemplate(name, version, system, user)


def _stringify(value: object) -> str:
    dump_json = getattr(value, "model_dump_json", None)
    if callable(dump_json):
        text = str(dump_json(indent=2))
        return truncate_for_prompt(text)
    if isinstance(value, (dict, list, tuple)):
        text = yaml.safe_dump(_jsonable(value), sort_keys=True)
        return truncate_for_prompt(text)
    if isinstance(value, StrEnum):
        return value.value
    return str(value)


# Default cap per prompt field. Large enough for normal usage; prevents
# multi-hundred-KB fields from blowing out the context window.
_DEFAULT_MAX_PROMPT_FIELD_CHARS = 50_000


def truncate_for_prompt(text: str, *, max_chars: int = _DEFAULT_MAX_PROMPT_FIELD_CHARS) -> str:
    """Truncate a serialized prompt field to stay within a character budget.

    Preserves the head and appends a truncation marker so the LLM knows content
    was omitted. This is a safety net — agents should ideally summarize inputs
    proactively rather than relying on hard truncation.
    """
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    marker = f"\n\n... [TRUNCATED: {omitted:,} chars omitted for context window]"
    return text[: max_chars - len(marker)] + marker


def _jsonable(value: object) -> object:
    """Convert prompt values into YAML-safe JSON primitives."""
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value
