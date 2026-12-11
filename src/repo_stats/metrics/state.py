"""State embedded in the SVG: schema v2, read support for schema v1 (contract: identity and state schema)."""

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from xml.parsers import expat

from repo_stats.metrics.common import (
    Frequency,
    MetricsError,
    check_number,
    check_repository,
    has_forbidden_char,
    normalize_package,
)
from repo_stats.metrics.periods import is_period

STATE_ELEMENT_ID = "weekly-metrics-state"
#: Reader cap of a v2 file, above the largest file the bounds can produce (history, adoption and drawing included).
MAX_V2_BYTES = 4_000_000
#: Reader cap of a v1 file (the source generator's own cap).
MAX_V1_BYTES = 1_000_000
#: Opening tag of the state element, byte for byte as the writer writes it.
_STATE_TAG = f'<metadata id="{STATE_ELEMENT_ID}">'.encode()
_BAD_REFERENCE = re.compile(r"&(?!(?:amp|lt|gt);)")
_REFERENCE = re.compile(r"&(amp|lt|gt);")
_UNESCAPE = {"amp": "&", "lt": "<", "gt": ">"}
_V2_RECORD_KEYS = {"start", "end", "stars", "new_stars", "downloads", "used_by"}
_V1_REQUIRED_KEYS = {"week_start", "week_end", "stars_total", "new_stars", "downloads"}


@dataclass(frozen=True)
class Record:
    """Metrics of one completed period; ``None`` marks a value that was not read."""

    start: date
    end: date
    stars: int
    new_stars: int | None
    downloads: int | None
    used_by: int | None


@dataclass(frozen=True)
class State:
    """Validated state of one series.

    ``schema`` 1 is an adopted file written by the source generator (weekly, repository name only, a package
    always, downloads never ``None``); ``schema`` 2 is the format this package writes.
    """

    schema: int
    frequency: Frequency
    repository_id: int | None
    repository: str
    package: str | None
    package_since: date | None
    history: tuple[Record, ...]


def max_state_bytes(schema: int) -> int:
    """Return the size cap of a file in the given schema, shared by the reader and the writer.

    Examples:
        >>> max_state_bytes(1) < max_state_bytes(2)
        True
    """
    return MAX_V1_BYTES if schema == 1 else MAX_V2_BYTES


class UnreadablePriorFileError(MetricsError):
    """The file at ``output`` is not a state this package can read (remove it or use a new ``output``)."""

    def __init__(self, cause: str) -> None:
        """Build the message from the cause and the remedy."""
        super().__init__(f"{cause}; remove the file or write to a new `output` (`reset` does not act on it)")


def validate_state(state: State) -> None:
    """Check every invariant of a state; the writer and the reader both call it.

    Raises:
        MetricsError: If a field, a period, an ordering or a delta is invalid.
    """
    check_repository(state.repository)
    if state.package is not None and normalize_package(state.package) != state.package:
        msg = "package must be stored in normalized form"
        raise MetricsError(msg)
    if state.package is None and state.package_since is not None:
        msg = "package_since requires a package"
        raise MetricsError(msg)
    if state.schema == 1:
        _validate_v1_shape(state)
    elif state.schema == 2:
        _validate_v2_shape(state)
    else:
        msg = f"unknown schema_version {state.schema!r}"
        raise MetricsError(msg)
    previous: Record | None = None
    for record in state.history:
        _validate_record(record, state.frequency, previous)
        previous = record


def _validate_v2_shape(state: State) -> None:
    """Check what a schema v2 state must hold beyond the rules shared with v1."""
    check_number(state.repository_id, "repository id")
    if not state.repository_id:
        msg = "repository id must be positive"
        raise MetricsError(msg)
    since = state.package_since
    if any(r.downloads is not None and (since is None or r.start < since) for r in state.history):
        msg = "only periods from package_since on may have downloads"
        raise MetricsError(msg)
    if since is not None and state.history and since > state.history[-1].start:
        msg = "package_since must not be after the newest period"  # it is the start of a period a run recorded
        raise MetricsError(msg)


def _validate_v1_shape(state: State) -> None:
    """Check what only a schema v1 state may look like."""
    if state.frequency is not Frequency.WEEK or state.repository_id is not None or state.package is None:
        msg = "schema v1 state must be weekly, have no repository id and name a package"
        raise MetricsError(msg)
    if state.package_since is not None or any(record.downloads is None for record in state.history):
        msg = "schema v1 state has no package_since and no missing downloads"
        raise MetricsError(msg)


def _validate_record(record: Record, frequency: Frequency, previous: Record | None) -> None:
    """Check one period and its link to the previous one."""
    if not is_period(record.start, record.end, frequency):
        msg = f"each history item must cover exactly one {frequency.value}"
        raise MetricsError(msg)
    check_number(record.stars, "stars")
    for name in ("downloads", "used_by"):
        if getattr(record, name) is not None:
            check_number(getattr(record, name), name)
    if record.new_stars is not None:
        check_number(record.new_stars, "new_stars", signed=True)
    if previous is None:
        return
    _validate_link(record, previous)


def _validate_link(record: Record, previous: Record) -> None:
    """Check the order of two stored periods and the delta between them."""
    if record.start <= previous.end:
        msg = "history must be strictly chronological"
        raise MetricsError(msg)
    contiguous = record.start == previous.end + timedelta(days=1)
    if record.new_stars != (record.stars - previous.stars if contiguous else None):
        msg = "new_stars does not match its checkpoint interval"
        raise MetricsError(msg)


def serialize_state(state: State) -> str:
    """Serialize a validated state as deterministic ASCII JSON in its own schema layout.

    Examples:
        >>> state = State(2, Frequency.WEEK, 7, "o/r", None, None, ())
        >>> serialize_state(state).startswith('{"frequency":"week","history":[]')
        True
    """
    validate_state(state)
    if state.schema == 1:
        payload: dict[str, object] = {
            "schema_version": 1,
            "repository": state.repository,
            "package": state.package,
            "history": [
                {
                    "week_start": r.start.isoformat(),
                    "week_end": r.end.isoformat(),
                    "stars_total": r.stars,
                    "new_stars": r.new_stars,
                    "downloads": r.downloads,
                    **({} if r.used_by is None else {"used_by": r.used_by}),
                }
                for r in state.history
            ],
        }
    else:
        payload = {
            "schema_version": 2,
            "frequency": state.frequency.value,
            "repository": {"id": state.repository_id, "name": state.repository},
            "package": state.package,
            "package_since": state.package_since.isoformat() if state.package_since else None,
            "history": [
                {
                    "start": r.start.isoformat(),
                    "end": r.end.isoformat(),
                    "stars": r.stars,
                    "new_stars": r.new_stars,
                    "downloads": r.downloads,
                    "used_by": r.used_by,
                }
                for r in state.history
            ],
        }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def state_element(state: State) -> str:
    """Return the complete metadata element that carries the state."""
    return f'<metadata id="{STATE_ELEMENT_ID}">{serialize_state(state)}</metadata>'


def _date(value: object) -> date:
    """Parse a canonical ``YYYY-MM-DD`` string."""
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError(value)
    return date.fromisoformat(value)


def _optional_count(value: object, name: str) -> int | None:
    """Validate a nullable count."""
    return None if value is None else check_number(value, name)


def _parse_v2(payload: dict[str, object]) -> State:
    """Decode a schema v2 payload."""
    if set(payload) != {"schema_version", "frequency", "repository", "package", "package_since", "history"}:
        raise ValueError("keys")
    repository = payload["repository"]
    if not isinstance(repository, dict) or set(repository) != {"id", "name"}:
        raise ValueError("repository")
    package = payload["package"]
    since = payload["package_since"]
    history = payload["history"]
    if not isinstance(history, list):
        raise ValueError("history")
    records = []
    for raw in history:
        if not isinstance(raw, dict) or set(raw) != _V2_RECORD_KEYS:
            raise ValueError("record")
        records.append(
            Record(
                _date(raw["start"]),
                _date(raw["end"]),
                raw["stars"],
                raw["new_stars"],
                _optional_count(raw["downloads"], "downloads"),
                _optional_count(raw["used_by"], "used_by"),
            )
        )
    return State(
        2,
        Frequency(payload["frequency"]),
        repository["id"],
        repository["name"],
        package,  # `validate_state` refuses a form the writer never stores
        None if since is None else _date(since),
        tuple(records),
    )


def _parse_v1(payload: dict[str, object]) -> State:
    """Decode a schema v1 payload written by the source generator (weekly; a package is always named)."""
    if set(payload) != {"schema_version", "repository", "package", "history"}:
        raise ValueError("keys")
    history = payload["history"]
    if not isinstance(history, list):
        raise ValueError("history")
    records = []
    for raw in history:
        if not isinstance(raw, dict) or not _V1_REQUIRED_KEYS <= set(raw) <= _V1_REQUIRED_KEYS | {"used_by"}:
            raise ValueError("record")
        records.append(
            Record(
                _date(raw["week_start"]),
                _date(raw["week_end"]),
                raw["stars_total"],
                raw["new_stars"],
                _optional_count(raw["downloads"], "downloads"),
                _optional_count(raw.get("used_by"), "used_by"),
            )
        )
    package = normalize_package(payload["package"])
    return State(1, Frequency.WEEK, None, payload["repository"], package, None, tuple(records))


def _state_payloads(svg: str) -> list[str]:
    """Return the text of every plain state element of a well-formed XML document.

    The XML parser decides what is an element, so text inside a comment, CDATA section or processing instruction is
    never taken for one. A plain element opens with exactly ``_STATE_TAG`` and holds no markup. When a second element
    carries the state id, in any spelling, nothing is returned: choosing one would drop the other's history.

    Raises:
        UnreadablePriorFileError: If the document is not well-formed XML or has a DOCTYPE.
    """
    document = svg.encode()
    opened: list[int] = []
    found: list[str] = []
    marked: list[str] = []
    parser = expat.ParserCreate("utf-8")

    def refuse_doctype(*_: object) -> None:
        # a DOCTYPE could define content of its own, and the writer never writes one
        raise UnreadablePriorFileError("the file holds a DOCTYPE declaration")

    def start(name: str, attributes: dict[str, str]) -> None:
        opened.append(parser.CurrentByteIndex)
        if attributes.get("id") == STATE_ELEMENT_ID:
            marked.append(name)

    def end(_: str) -> None:
        begin = opened.pop()
        if document.startswith(_STATE_TAG, begin):
            content = document[begin + len(_STATE_TAG) : parser.CurrentByteIndex]
            if b"<" not in content:
                found.append(content.decode())

    parser.StartDoctypeDeclHandler = refuse_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(document, True)
    except expat.ExpatError as error:
        raise UnreadablePriorFileError(f"the file is not well-formed XML ({error})") from error
    return found if len(marked) == 1 else []


def _unique_keys(members: list[tuple[str, object]]) -> dict[str, object]:
    """Build a JSON object, refusing a repeated key: keeping only one of the values would drop data silently."""
    result = dict(members)
    if len(result) != len(members):
        raise ValueError("repeated key")
    return result


def parse_state(svg: str, size: int | None = None) -> State:
    """Extract and validate the state of an SVG document.

    The document must be well-formed XML. Only the literal wrapper ``<metadata id="weekly-metrics-state">`` is read,
    and only the references ``&amp;``, ``&lt;`` and ``&gt;`` are decoded, so a hand-edited payload cannot smuggle
    markup into a rewritten file. A schema v2 payload must read exactly as ``serialize_state`` writes it.

    Args:
        svg: Document text.
        size: Size of the file in bytes, for the per-schema reader cap; the text length when omitted.

    Returns:
        The validated state.

    Raises:
        UnreadablePriorFileError: If the file holds no readable state of a known schema.
    """
    size = len(svg.encode()) if size is None else size
    if size > MAX_V2_BYTES:
        raise UnreadablePriorFileError(f"the file is larger than {MAX_V2_BYTES:,} bytes")
    found = _state_payloads(svg)
    if len(found) != 1:
        raise UnreadablePriorFileError("expected exactly one plain weekly-metrics-state metadata element")
    raw = found[0]
    if _BAD_REFERENCE.search(raw) or has_forbidden_char(raw):
        raise UnreadablePriorFileError("the state payload holds an unsupported reference or a bad character")
    try:
        text = _REFERENCE.sub(lambda m: _UNESCAPE[m.group(1)], raw)
        payload = json.loads(text, object_pairs_hook=_unique_keys)
        if not isinstance(payload, dict):
            raise ValueError("payload")
        version = payload.get("schema_version")
        if type(version) is not int or version not in {1, 2}:
            raise UnreadablePriorFileError(f"unknown schema_version {version!r}")
        if size > max_state_bytes(version):
            raise UnreadablePriorFileError(
                f"a schema v{version} file is larger than {max_state_bytes(version):,} bytes"
            )
        state = _parse_v2(payload) if version == 2 else _parse_v1(payload)
        validate_state(state)
        if version == 2 and serialize_state(state) != text:
            raise ValueError("not in the written form")  # other date spellings, added spaces
    except UnreadablePriorFileError:
        raise
    except Exception as error:  # whatever a hand-edited payload breaks, the file is unreadable
        raise UnreadablePriorFileError(f"the state payload is invalid ({type(error).__name__})") from error
    return state


def read_prior_state(path: Path) -> State | None:
    """Read the state of the SVG at ``path``, or return ``None`` when the file does not exist.

    Raises:
        UnreadablePriorFileError: If the file exists and is not a readable state.
    """
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return None
    except OSError as error:
        raise UnreadablePriorFileError(f"the file cannot be read ({type(error).__name__})") from error
    if size > MAX_V2_BYTES:
        raise UnreadablePriorFileError(f"the file is larger than {MAX_V2_BYTES:,} bytes")
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError) as error:
        raise UnreadablePriorFileError(f"the file cannot be read ({type(error).__name__})") from error
    return parse_state(text, size)


__all__ = [
    "MAX_V1_BYTES",
    "MAX_V2_BYTES",
    "Record",
    "State",
    "UnreadablePriorFileError",
    "max_state_bytes",
    "parse_state",
    "read_prior_state",
    "serialize_state",
    "state_element",
    "validate_state",
]
