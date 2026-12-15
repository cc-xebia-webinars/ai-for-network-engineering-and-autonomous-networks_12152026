"""The intent file as typed models, with checks that explain problems in plain English."""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ibn import fabric, paths

NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SERVICE_PATTERN = re.compile(r"^(tcp|udp)/(\d{1,5})$")


class IntentError(ValueError):
    """Carries one plain-English sentence per problem found in an intent file."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


class _Strict(BaseModel):
    # forbid catches typos such as "reachablity" instead of quietly ignoring a whole section.
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


def _check_name(value: str) -> str:
    if not NAME_PATTERN.match(value):
        raise ValueError(
            f"{value!r} isn't a usable name. Use lowercase letters, digits, and hyphens, "
            "such as web-to-app."
        )
    return value


class Reachability(_Strict):
    """Segment A may use one service on segment B."""

    name: str
    from_segment: str = Field(alias="from")
    to_segment: str = Field(alias="to")
    service: str

    _name = field_validator("name")(_check_name)

    @field_validator("service")
    @classmethod
    def _service(cls, value: str) -> str:
        match = SERVICE_PATTERN.match(value)
        if not match or not 1 <= int(match.group(2)) <= 65535:
            raise ValueError(
                f"{value!r} isn't a service. Write it like tcp/443 or udp/53, "
                "with a port from 1 to 65535."
            )
        return value

    @property
    def proto(self) -> str:
        return self.service.split("/")[0]

    @property
    def port(self) -> int:
        return int(self.service.split("/")[1])


class Isolation(_Strict):
    """Segment A must never reach segment B, whatever else is declared."""

    name: str
    from_segment: str = Field(alias="from")
    to_segment: str = Field(alias="to")

    _name = field_validator("name")(_check_name)


class Resilience(_Strict):
    min_uplinks_per_leaf: int = Field(ge=1, le=2)


class Capacity(_Strict):
    max_uplink_utilization_pct: int = Field(ge=1, le=100)


class Intent(_Strict):
    site: str
    reachability: list[Reachability] = []
    isolation: list[Isolation] = []
    resilience: Resilience | None = None
    capacity: Capacity | None = None

    @model_validator(mode="after")
    def _against_the_fabric(self) -> Intent:
        if self.site not in fabric.SITES:
            raise ValueError(f"Unknown site {self.site!r}. Sites: {', '.join(fabric.SITES)}.")
        known = [s.name for s in fabric.segments(self.site)]
        problems = []
        seen: dict[str, int] = {}
        for item in [*self.reachability, *self.isolation]:
            seen[item.name] = seen.get(item.name, 0) + 1
            for label, segment in (("from", item.from_segment), ("to", item.to_segment)):
                if segment not in known:
                    problems.append(
                        f"{item.name}: unknown segment {segment!r} in '{label}'. "
                        f"Segments in {self.site}: {', '.join(known)}."
                    )
            if item.from_segment == item.to_segment:
                problems.append(f"{item.name}: 'from' and 'to' are both {item.from_segment!r}.")
        problems += [
            f"The name {n!r} is used {c} times. Names must be unique."
            for n, c in seen.items()
            if c > 1
        ]
        if problems:
            raise ValueError("\n".join(problems))
        return self


def _describe(exc: ValidationError) -> list[str]:
    problems = []
    for err in exc.errors():
        where = ""
        for part in err["loc"]:
            where += f"[{part}]" if isinstance(part, int) else f".{part}" if where else str(part)
        message = err["msg"].removeprefix("Value error, ")
        if err["type"] == "missing":
            message = "this field is required."
        elif err["type"] == "extra_forbidden":
            message = "unknown field. Check the spelling, or remove it."
        elif err["type"].startswith(("greater_than", "less_than")):
            message = f"{message.rstrip('.')}."
        for line in message.splitlines():
            problems.append(f"{where}: {line}" if where else line)
    return problems


def conflicts(intent: Intent) -> list[str]:
    """Reachability that contradicts an isolation intent. Isolation always wins."""
    found = []
    for iso in intent.isolation:
        for reach in intent.reachability:
            if (reach.from_segment, reach.to_segment) == (iso.from_segment, iso.to_segment):
                found.append(
                    f"{reach.name} ({reach.service} from {reach.from_segment} to "
                    f"{reach.to_segment}) contradicts {iso.name}, which says "
                    f"{iso.from_segment} must never reach {iso.to_segment}."
                )
    return found


def parse_intent(text: str) -> Intent:
    """Parse YAML text into an Intent, raising IntentError with every problem found."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise IntentError([f"The file isn't valid YAML: {exc}"]) from exc
    if not isinstance(data, dict):
        raise IntentError(["The file should be a YAML mapping that starts with 'site:'."])
    try:
        return Intent.model_validate(data)
    except ValidationError as exc:
        raise IntentError(_describe(exc)) from exc


def load_intent(path: Path | None = None) -> Intent:
    path = path or paths.INTENT_FILE
    if not path.is_file():
        raise IntentError([f"There's no intent file at {path}."])
    return parse_intent(path.read_text(encoding="utf-8"))


def validate_text(text: str) -> Intent:
    """Full check used by the command and the hook: structure first, then contradictions."""
    intent = parse_intent(text)
    if found := conflicts(intent):
        raise IntentError(found)
    return intent


def schema() -> dict:
    return Intent.model_json_schema(by_alias=True)
