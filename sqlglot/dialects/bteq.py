from __future__ import annotations

import re
import typing as t
from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path

from sqlglot import exp
from sqlglot import parse_one as sqlglot_parse_one
from sqlglot.dialects.dialect import DialectType
from sqlglot.dialects.teradata import Teradata
from sqlglot.errors import ParseError, SqlglotError

if t.TYPE_CHECKING:
    from collections.abc import Iterator

    T = t.TypeVar("T", bound="BteqNode")

__all__ = [
    "SourceSpan",
    "BteqParseError",
    "BteqNode",
    "BteqScript",
    "SqlStatement",
    "BteqElseIf",
    "BteqIf",
    "BteqLabel",
    "BteqGoto",
    "BteqQuit",
    "BteqAbort",
    "BteqRepeat",
    "BteqRun",
    "BteqIo",
    "BteqImport",
    "BteqExport",
    "BteqSet",
    "BteqErrorLevel",
    "BteqLogon",
    "BteqLogoff",
    "BteqOs",
    "BteqRemark",
    "BteqCommand",
    "parse",
    "parse_file",
]


# ---------------------------------------------------------------------------
# Errors & source spans
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceSpan:
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    start_offset: int
    end_offset: int


class BteqParseError(SqlglotError):
    def __init__(self, message: str, span: SourceSpan | None = None) -> None:
        super().__init__(message)
        self.span = span


def _span_from_offsets(
    source: str, start: int, end: int, start_line: int, start_col: int
) -> SourceSpan:
    line = start_line
    col = start_col
    for i in range(start, min(end, len(source))):
        if source[i] == "\n":
            line += 1
            col = 1
        else:
            col += 1
    end_line = line
    end_col = col
    if end > start and end <= len(source) and source[end - 1] == "\n":
        end_line = line - 1 if col == 1 else line
    return SourceSpan(start_line, start_col, end_line, end_col, start, end)


# ---------------------------------------------------------------------------
# AST nodes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BteqNode:
    span: SourceSpan

    def children(self) -> Iterator[BteqNode]:
        yield from ()

    def walk(self) -> Iterator[BteqNode]:
        yield self
        for child in self.children():
            yield from child.walk()

    def find_all(self, node_type: type[T]) -> Iterator[T]:
        for node in self.walk():
            if isinstance(node, node_type):
                yield node

    def iter_sql(self) -> Iterator[exp.Expr]:
        yield from ()


@dataclass(frozen=True)
class BteqScript(BteqNode):
    statements: tuple[BteqNode, ...]

    def children(self) -> Iterator[BteqNode]:
        yield from self.statements

    def iter_sql(self) -> Iterator[exp.Expr]:
        for stmt in self.statements:
            yield from stmt.iter_sql()


@dataclass(frozen=True)
class SqlStatement(BteqNode):
    expr: exp.Expr | None
    raw_sql: str
    msr_group: int | None = None
    parse_error: str | None = None

    def iter_sql(self) -> Iterator[exp.Expr]:
        if self.expr is not None:
            yield self.expr


@dataclass(frozen=True)
class BteqElseIf(BteqNode):
    condition: exp.Expr
    condition_raw: str
    body: tuple[BteqNode, ...]

    def children(self) -> Iterator[BteqNode]:
        yield from self.body

    def iter_sql(self) -> Iterator[exp.Expr]:
        yield self.condition
        for node in self.body:
            yield from node.iter_sql()


@dataclass(frozen=True)
class BteqIf(BteqNode):
    condition: exp.Expr
    condition_raw: str
    then_body: tuple[BteqNode, ...]
    elifs: tuple[BteqElseIf, ...] = ()
    else_body: tuple[BteqNode, ...] = ()
    is_block: bool = False

    def children(self) -> Iterator[BteqNode]:
        yield from self.then_body
        yield from self.elifs
        yield from self.else_body

    def iter_sql(self) -> Iterator[exp.Expr]:
        yield self.condition
        for node in self.then_body:
            yield from node.iter_sql()
        for elif_node in self.elifs:
            yield from elif_node.iter_sql()
        for node in self.else_body:
            yield from node.iter_sql()


@dataclass(frozen=True)
class BteqLabel(BteqNode):
    name: str


@dataclass(frozen=True)
class BteqGoto(BteqNode):
    target: str


@dataclass(frozen=True)
class BteqQuit(BteqNode):
    return_code: exp.Expr | None = None
    kind: t.Literal["QUIT", "EXIT"] = "QUIT"


@dataclass(frozen=True)
class BteqAbort(BteqNode):
    message: str | None = None


@dataclass(frozen=True)
class BteqRepeat(BteqNode):
    count: int | t.Literal["*"] | None = None
    pack: int | None = None
    shorthand: bool = False


@dataclass(frozen=True)
class BteqRun(BteqNode):
    kind: t.Literal["RUN", "COMPILE"]
    file: str | None = None
    ddname: str | None = None
    skip: int | None = None


@dataclass(frozen=True)
class BteqIo(BteqNode):
    mode: str | None = None
    delimiter: str | None = None
    file: str | None = None
    ddname: str | None = None
    reset: bool = False
    options: tuple[tuple[str, str | None], ...] = ()


@dataclass(frozen=True)
class BteqImport(BteqIo):
    pass


@dataclass(frozen=True)
class BteqExport(BteqIo):
    pass


@dataclass(frozen=True)
class BteqSet(BteqNode):
    name: str
    args: tuple[str, ...] = ()
    explicit_set: bool = False


@dataclass(frozen=True)
class BteqErrorLevel(BteqNode):
    mode: t.Literal["SEVERITY", "ON", "OFF"]
    codes: tuple[int, ...] = ()
    unknown: bool = False
    severity: int | None = None
    explicit_set: bool = False


@dataclass(frozen=True)
class BteqLogon(BteqNode):
    tdpid: str | None = None
    username: str | None = None
    password: str | None = None
    account: str | None = None
    raw_target: str = ""

    def redacted(self) -> BteqLogon:
        raw = self.raw_target
        if self.password is not None and self.password in raw:
            raw = raw.replace(self.password, "***", 1)
        return replace(self, password="***" if self.password else None, raw_target=raw)


@dataclass(frozen=True)
class BteqLogoff(BteqNode):
    pass


@dataclass(frozen=True)
class BteqOs(BteqNode):
    command: str


@dataclass(frozen=True)
class BteqRemark(BteqNode):
    text: str


@dataclass(frozen=True)
class BteqCommand(BteqNode):
    name: str
    raw_args: str


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

_RAW_LINE_COMMANDS = frozenset({"OS", "REMARK", "LOGON", "LOGOFF"})

_SET_SETTING_NAMES = frozenset(
    {
        "WIDTH",
        "FORMAT",
        "SEPARATOR",
        "PACK",
        "MAXERROR",
        "RETRY",
        "SESSION",
        "DEFAULTS",
        "TITLEDASHES",
        "FOLDLINE",
        "ECHOREQ",
        "RECORDMODE",
        "QUIET",
        "TIMING",
        "SIDETITLES",
        "UNDERLINE",
        "SKIPDOUBLE",
        "PAGEBREAK",
        "HEADING",
        "FOOTING",
        "RTITLE",
        "TITLE",
        "NULL",
        "TRUNCATE",
        "TRIMTRAILINGSPACES",
    }
)


class _ChunkKind(Enum):
    SQL = auto()
    DIRECTIVE = auto()


@dataclass(frozen=True)
class _Chunk:
    kind: _ChunkKind
    text: str
    span: SourceSpan
    msr_continues: bool = False


class _BteqLexer:
    def __init__(self, source: str) -> None:
        self._source = source
        self._length = len(source)
        self._pos = 0

    def chunks(self) -> Iterator[_Chunk]:
        while self._pos < self._length:
            self._skip_blank_lines()
            if self._pos >= self._length:
                break
            if self._at_bteq_directive_start():
                yield from self._read_directive_chunks()
            else:
                yield self._read_sql_chunk()

    def _line_col_at(self, offset: int) -> tuple[int, int]:
        line = 1
        col = 1
        for i in range(offset):
            if self._source[i] == "\n":
                line += 1
                col = 1
            else:
                col += 1
        return line, col

    def _span(self, start: int, end: int) -> SourceSpan:
        sl, sc = self._line_col_at(start)
        return _span_from_offsets(self._source, start, end, sl, sc)

    def _skip_blank_lines(self) -> None:
        while self._pos < self._length:
            line_start = self._pos
            while self._pos < self._length and self._source[self._pos] != "\n":
                if not self._source[self._pos].isspace():
                    return
                self._pos += 1
            if self._pos < self._length and self._source[self._pos] == "\n":
                self._pos += 1
            if line_start == self._pos:
                continue

    def _at_bteq_directive_start(self) -> bool:
        pos = self._pos
        while pos < self._length and self._source[pos] in " \t":
            pos += 1
        if pos >= self._length:
            return False
        if self._source[pos] == ".":
            return True
        if self._source[pos] == "=":
            j = pos + 1
            while j < self._length and self._source[j].isdigit():
                j += 1
            return j > pos + 1
        return False

    def _peek_next_line_msr(self) -> bool:
        pos = self._pos
        while pos < self._length and self._source[pos] in " \t":
            pos += 1
        return pos < self._length and self._source[pos] == ";"

    def _read_sql_chunk(self) -> _Chunk:
        start = self._pos
        msr_continues = False
        while self._pos < self._length:
            ch = self._source[self._pos]
            if ch == "'":
                self._pos += 1
                while self._pos < self._length:
                    if self._source[self._pos] == "'":
                        self._pos += 1
                        if self._pos < self._length and self._source[self._pos] == "'":
                            self._pos += 1
                            continue
                        break
                    self._pos += 1
                continue
            if ch == '"':
                self._pos += 1
                while self._pos < self._length:
                    if self._source[self._pos] == '"':
                        self._pos += 1
                        if self._pos < self._length and self._source[self._pos] == '"':
                            self._pos += 1
                            continue
                        break
                    self._pos += 1
                continue
            if ch == "-" and self._pos + 1 < self._length and self._source[self._pos + 1] == "-":
                while self._pos < self._length and self._source[self._pos] != "\n":
                    self._pos += 1
                continue
            if ch == "/" and self._pos + 1 < self._length and self._source[self._pos + 1] == "*":
                self._pos += 2
                while self._pos + 1 < self._length:
                    if self._source[self._pos : self._pos + 2] == "*/":
                        self._pos += 2
                        break
                    self._pos += 1
                continue
            if ch == ";":
                content_before = self._source[start : self._pos].strip()
                self._pos += 1
                if content_before:
                    saved = self._pos
                    while self._pos < self._length and self._source[self._pos] in " \t":
                        self._pos += 1
                    if self._pos < self._length and self._source[self._pos] == "\n":
                        self._pos += 1
                        if self._peek_next_line_msr():
                            msr_continues = True
                            break
                    self._pos = saved
                    break
                continue
            if ch == "\n":
                probe = self._pos + 1
                while probe < self._length and self._source[probe] in " \t":
                    probe += 1
                if probe < self._length:
                    if self._source[probe] == "." or (
                        self._source[probe] == "="
                        and probe + 1 < self._length
                        and self._source[probe + 1].isdigit()
                    ):
                        self._pos += 1
                        break
                    if self._source[probe] == ";":
                        self._pos += 1
                        msr_continues = True
                        break
                self._pos += 1
                continue
            self._pos += 1

        end = self._pos
        while end > start and self._source[end - 1] in " \t\r\n":
            end -= 1
        text = self._source[start:end].strip()
        if end < self._pos:
            self._pos = end
        return _Chunk(_ChunkKind.SQL, text, self._span(start, end), msr_continues=msr_continues)

    def _read_directive_line(self) -> tuple[str, SourceSpan]:
        start = self._pos
        parts: list[str] = []
        while True:
            line_start = self._pos
            while self._pos < self._length and self._source[self._pos] != "\n":
                self._pos += 1
            line_end = self._pos
            line_text = self._source[line_start:line_end]
            stripped = line_text.rstrip()
            continued = stripped.endswith("-") and not stripped.endswith("\\-")
            if continued:
                parts.append(stripped[:-1].rstrip())
            else:
                parts.append(stripped)
            if self._pos < self._length:
                self._pos += 1
            if not continued:
                break
        full = " ".join(p for p in parts if p).strip()
        end = self._pos
        return full, self._span(start, end)

    def _split_directive_commands(self, line: str, cmd_name: str) -> list[str]:
        if cmd_name in _RAW_LINE_COMMANDS:
            return [line]
        return _split_semicolon_commands(line)

    def _read_directive_chunks(self) -> Iterator[_Chunk]:
        line, span = self._read_directive_line()
        if not line:
            return
        if line.startswith("=") and line[1:].split()[0].isdigit() if len(line) > 1 else False:
            segments = [line]
        else:
            head = line.lstrip()
            if head.startswith("."):
                name_match = re.match(r"\.([A-Za-z_][A-Za-z0-9_]*)\b", head, re.IGNORECASE)
                name = name_match.group(1).upper() if name_match else ""
            else:
                name = ""
            segments = self._split_directive_commands(line, name)
        if len(segments) == 1:
            yield _Chunk(_ChunkKind.DIRECTIVE, segments[0], span)
            return
        offset = 0
        for seg in segments:
            seg = seg.strip()
            if not seg:
                continue
            idx = line.find(seg, offset)
            if idx < 0:
                idx = offset
            seg_start = span.start_offset + idx
            seg_end = seg_start + len(seg)
            yield _Chunk(_ChunkKind.DIRECTIVE, seg, self._span(seg_start, seg_end))
            offset = idx + len(seg)


def _split_semicolon_commands(line: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "'":
            current.append(ch)
            i += 1
            while i < len(line):
                current.append(line[i])
                if line[i] == "'":
                    if i + 1 < len(line) and line[i + 1] == "'":
                        current.append(line[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == '"':
            current.append(ch)
            i += 1
            while i < len(line):
                current.append(line[i])
                if line[i] == '"':
                    if i + 1 < len(line) and line[i + 1] == '"':
                        current.append(line[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == ";":
            piece = "".join(current).strip()
            if piece:
                parts.append(piece)
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    piece = "".join(current).strip()
    if piece:
        parts.append(piece)
    return parts if parts else [line]


# ---------------------------------------------------------------------------
# Parser helpers
# ---------------------------------------------------------------------------


def _directive_name(line: str) -> str:
    stripped = line.lstrip()
    if stripped.startswith("="):
        return "REPEAT"
    m = re.match(r"\.([A-Za-z_][A-Za-z0-9_]*)\b", stripped, re.IGNORECASE)
    return m.group(1).upper() if m else ""


def _is_endif(line: str) -> bool:
    rest = _strip_dot_prefix(line).upper().strip()
    return rest == "ENDIF" or rest == "END IF"


def _strip_dot_prefix(text: str) -> str:
    stripped = text.lstrip()
    if stripped.startswith("."):
        return stripped[1:].lstrip()
    return stripped


def _parse_io_options(args: str) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    i = 0
    while i < len(args):
        while i < len(args) and args[i].isspace():
            i += 1
        if i >= len(args):
            break
        key_start = i
        while i < len(args) and (args[i].isalnum() or args[i] == "_"):
            i += 1
        key = args[key_start:i].upper()
        if i < len(args) and args[i] == "=":
            i += 1
            while i < len(args) and args[i].isspace():
                i += 1
            if i < len(args) and args[i] in "'\"":
                quote = args[i]
                i += 1
                val_start = i
                while i < len(args):
                    if args[i] == quote:
                        if i + 1 < len(args) and args[i + 1] == quote:
                            i += 2
                            continue
                        break
                    i += 1
                result[key] = args[val_start:i]
                i += 1
            else:
                val_start = i
                while i < len(args) and not args[i].isspace():
                    i += 1
                result[key] = args[val_start:i]
        else:
            result[key] = None
            i = key_start + len(key)
    return result


def _parse_delimited_token(args: str, pos: int) -> tuple[str | None, int]:
    while pos < len(args) and args[pos].isspace():
        pos += 1
    if pos >= len(args):
        return None, pos
    if args[pos] in "'\"":
        quote = args[pos]
        pos += 1
        start = pos
        buf: list[str] = []
        while pos < len(args):
            if args[pos] == quote:
                if pos + 1 < len(args) and args[pos + 1] == quote:
                    buf.append(args[start:pos])
                    buf.append(quote)
                    pos += 2
                    start = pos
                    continue
                buf.append(args[start:pos])
                return "".join(buf), pos + 1
            pos += 1
        return "".join(buf), pos
    start = pos
    while pos < len(args) and not args[pos].isspace():
        pos += 1
    return args[start:pos], pos


def _parse_logon(raw: str) -> tuple[str | None, str | None, str | None, str | None, str]:
    target = _strip_dot_prefix(raw)
    if target.upper().startswith("LOGON"):
        target = target[5:].strip()
    raw_target = target
    if not target:
        return None, None, None, None, ""
    if "/" in target:
        tdpid, rest = target.split("/", 1)
    else:
        tdpid, rest = None, target
    parts = rest.split(",")
    username = parts[0].strip() if parts else None
    password = parts[1].strip() if len(parts) > 1 and parts[1] else None
    account = parts[2].strip() if len(parts) > 2 else None
    return tdpid, username, password, account, raw_target


def _map_sql_error(exc: ParseError, sql_span: SourceSpan, raw_sql: str) -> BteqParseError:
    if exc.errors:
        err = exc.errors[0]
        eline = err.get("line") or 1
        ecol = err.get("col") or 1
        if eline == 1:
            abs_col = sql_span.start_col + ecol - 1
        else:
            abs_col = ecol
        abs_line = sql_span.start_line + eline - 1
        span = SourceSpan(
            abs_line,
            abs_col,
            abs_line,
            abs_col,
            sql_span.start_offset,
            sql_span.end_offset,
        )
        return BteqParseError(str(exc), span=span)
    return BteqParseError(str(exc), span=sql_span)


def _parse_condition(condition_raw: str, dialect: DialectType) -> exp.Expr:
    wrapped = f"SELECT 1 WHERE {condition_raw}"
    tree = sqlglot_parse_one(wrapped, read=dialect)
    where = tree.find(exp.Where)
    if where and where.this:
        return where.this
    return tree


def _parse_return_code(code_raw: str, dialect: DialectType) -> exp.Expr:
    code_raw = code_raw.strip()
    if not code_raw:
        return sqlglot_parse_one("SELECT NULL", read=dialect).expressions[0]
    try:
        return sqlglot_parse_one(f"SELECT {code_raw}", read=dialect).expressions[0]
    except ParseError:
        return exp.to_identifier(code_raw, quoted=False)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


class _BteqParser:
    def __init__(
        self,
        source: str,
        dialect: DialectType,
        on_sql_error: t.Literal["raise", "fallback"],
    ) -> None:
        self._source = source
        self._dialect = dialect
        self._on_sql_error = on_sql_error
        self._chunks = list(_BteqLexer(source).chunks())
        self._index = 0
        self._msr_group = 0
        self._next_msr: int | None = None

    def parse(self) -> BteqScript:
        stmts = self._parse_statement_list(stop_at_if_boundaries=False)
        end = len(self._source)
        if self._chunks:
            span = SourceSpan(
                1,
                1,
                self._chunks[-1].span.end_line,
                self._chunks[-1].span.end_col,
                0,
                end,
            )
        else:
            span = SourceSpan(1, 1, 1, 1, 0, end)
        return BteqScript(span=span, statements=tuple(stmts))

    def _current(self) -> _Chunk | None:
        if self._index >= len(self._chunks):
            return None
        return self._chunks[self._index]

    def _advance(self) -> _Chunk | None:
        chunk = self._current()
        if chunk is not None:
            self._index += 1
        return chunk

    def _error(self, message: str, span: SourceSpan | None = None) -> t.NoReturn:
        raise BteqParseError(message, span=span)

    def _parse_sql(self, chunk: _Chunk) -> SqlStatement:
        raw = chunk.text
        if not raw.strip():
            return SqlStatement(span=chunk.span, expr=None, raw_sql=raw)

        msr_group: int | None = None
        if self._next_msr is not None:
            msr_group = self._next_msr
        else:
            self._msr_group += 1
            msr_group = self._msr_group

        if chunk.msr_continues:
            self._next_msr = msr_group
        else:
            self._next_msr = None

        parse_sql = raw.lstrip()
        if parse_sql.startswith(";"):
            parse_sql = parse_sql[1:].lstrip()
        try:
            expr = sqlglot_parse_one(parse_sql, read=self._dialect)
            return SqlStatement(span=chunk.span, expr=expr, raw_sql=raw, msr_group=msr_group)
        except ParseError as exc:
            if self._on_sql_error == "raise":
                raise _map_sql_error(exc, chunk.span, raw) from exc
            return SqlStatement(
                span=chunk.span,
                expr=None,
                raw_sql=raw,
                msr_group=msr_group,
                parse_error=str(exc),
            )

    def _parse_statement_list(self, stop_at_if_boundaries: bool) -> list[BteqNode]:
        nodes: list[BteqNode] = []
        while True:
            chunk = self._current()
            if chunk is None:
                break
            if stop_at_if_boundaries and chunk.kind == _ChunkKind.DIRECTIVE:
                name = _directive_name(chunk.text)
                if name in ("ELSEIF", "ELSE") or _is_endif(chunk.text):
                    break
            if chunk.kind == _ChunkKind.SQL:
                sql_chunk = self._advance()
                assert sql_chunk is not None
                if not sql_chunk.text.strip():
                    continue
                nodes.append(self._parse_sql(sql_chunk))
                continue
            nodes.append(self._parse_directive(self._advance()))  # type: ignore[arg-type]
        return nodes

    def _parse_directive(self, chunk: _Chunk) -> BteqNode:
        line = chunk.text.strip()
        name = _directive_name(line)
        span = chunk.span

        if line.startswith("="):
            m = re.match(r"=(\d+)", line.strip())
            if m:
                return BteqRepeat(
                    span=span,
                    count=int(m.group(1)),
                    shorthand=True,
                )
            return BteqCommand(span=span, name="REPEAT", raw_args=line.lstrip("="))

        rest = _strip_dot_prefix(line)
        upper_rest = rest.upper()

        if name == "IF":
            return self._parse_if(line, span)
        if _is_endif(line):
            self._error("Stray .ENDIF without matching .IF", span=span)
        if name == "ELSEIF":
            self._error("Stray .ELSEIF without matching .IF", span=span)
        if name == "ELSE":
            self._error("Stray .ELSE without matching .IF", span=span)

        if name == "LABEL":
            target = rest[5:].strip() if upper_rest.startswith("LABEL") else rest
            return BteqLabel(span=span, name=target.split()[0] if target else "")
        if name == "GOTO":
            target = rest[4:].strip() if upper_rest.startswith("GOTO") else rest
            return BteqGoto(span=span, target=target.split()[0] if target else "")
        if name in ("QUIT", "EXIT"):
            code_raw = rest.split(None, 1)[1] if len(rest.split(None, 1)) > 1 else ""
            rc = _parse_return_code(code_raw, self._dialect) if code_raw else None
            return BteqQuit(span=span, return_code=rc, kind=t.cast(t.Literal["QUIT", "EXIT"], name))
        if name == "ABORT":
            msg = rest[5:].strip() if upper_rest.startswith("ABORT") else None
            return BteqAbort(span=span, message=msg or None)
        if name == "REPEAT":
            return self._parse_repeat(rest, span, shorthand=False)
        if name in ("RUN", "COMPILE"):
            return self._parse_run(name, rest, span)
        if name == "IMPORT":
            return self._parse_io(BteqImport, rest, span)
        if name == "EXPORT":
            return self._parse_io(BteqExport, rest, span)
        if name == "LOGON":
            payload = line
            tdpid, user, pw, acct, raw_tgt = _parse_logon(payload)
            return BteqLogon(
                span=span,
                tdpid=tdpid,
                username=user,
                password=pw,
                account=acct,
                raw_target=raw_tgt,
            )
        if name == "LOGOFF":
            return BteqLogoff(span=span)
        if name == "OS":
            payload = rest[2:].strip() if upper_rest.startswith("OS") else rest
            return BteqOs(span=span, command=payload)
        if name == "REMARK":
            payload = rest[6:].strip() if upper_rest.startswith("REMARK") else rest
            return BteqRemark(span=span, text=payload)

        explicit_set = False
        if name == "SET":
            explicit_set = True
            rest = rest[3:].strip()
            name = rest.split()[0].upper() if rest else "SET"
            rest = rest[len(name) :].strip() if rest else ""

        if name == "ERRORLEVEL":
            args = (
                rest[len("ERRORLEVEL") :].strip() if upper_rest.startswith("ERRORLEVEL") else rest
            )
            return self._parse_errorlevel(args, span, explicit_set=explicit_set)

        if name in _SET_SETTING_NAMES or (explicit_set and name):
            if explicit_set:
                arg_tokens = tuple(rest.split()) if rest else ()
                setting_name = name
            else:
                parts = rest.split()
                setting_name = parts[0].upper() if parts else name
                if setting_name == "SESSION" and len(parts) >= 2:
                    setting_name = f"SESSION {parts[1].upper()}"
                    arg_tokens = tuple(parts[2:])
                else:
                    arg_tokens = tuple(parts[1:])
            return BteqSet(
                span=span,
                name=setting_name,
                args=arg_tokens,
                explicit_set=explicit_set,
            )

        raw_args = rest
        if upper_rest.startswith(name):
            raw_args = rest[len(name) :].strip()
        return BteqCommand(span=span, name=name, raw_args=raw_args)

    def _parse_repeat(self, rest: str, span: SourceSpan, shorthand: bool) -> BteqRepeat:
        text = rest.upper()
        if text.startswith("REPEAT"):
            text = rest[6:].strip()
        else:
            text = rest
        count: int | t.Literal["*"] | None = None
        pack: int | None = None
        tokens = text.split()
        i = 0
        while i < len(tokens):
            tok = tokens[i].upper()
            if tok == "*":
                count = "*"
                i += 1
            elif tok == "PACK" and i + 1 < len(tokens):
                pack = int(tokens[i + 1])
                i += 2
            else:
                try:
                    count = int(tokens[i])
                except ValueError:
                    pass
                i += 1
        return BteqRepeat(span=span, count=count, pack=pack, shorthand=shorthand)

    def _parse_run(self, kind: str, rest: str, span: SourceSpan) -> BteqRun:
        args = rest.split(None, 1)[1] if len(rest.split(None, 1)) > 1 else ""
        opts = _parse_io_options(args)
        return BteqRun(
            span=span,
            kind=t.cast(t.Literal["RUN", "COMPILE"], kind),
            file=opts.get("FILE"),
            ddname=opts.get("DDNAME"),
            skip=int(skip) if (skip := opts.get("SKIP")) is not None else None,
        )

    def _parse_io(
        self, cls: type[BteqImport] | type[BteqExport], rest: str, span: SourceSpan
    ) -> BteqIo:
        cmd = "IMPORT" if cls is BteqImport else "EXPORT"
        text = rest
        if text.upper().startswith(cmd):
            text = text[len(cmd) :].strip()
        upper = text.upper()
        reset = upper == "RESET" or upper.startswith("RESET ")
        mode: str | None = None
        delimiter: str | None = None
        pos = 0
        if not reset:
            modes = ("INDICDATA", "VARTEXT", "REPORT", "DIF", "DATA")
            for m in modes:
                if upper.startswith(m):
                    mode = m
                    pos = len(m)
                    break
            if mode == "VARTEXT":
                delim, pos = _parse_delimited_token(text, pos)
                delimiter = delim
        opts_start = pos
        opts = _parse_io_options(text[opts_start:])
        known = {
            "FILE",
            "DDNAME",
            "SKIP",
            "LIMIT",
            "OPEN",
            "CLOSE",
            "AXSMOD",
            "RECORDMODE",
            "INDICATORS",
        }
        option_pairs = tuple((k, opts[k]) for k in sorted(opts) if k in known)
        return cls(
            span=span,
            mode=mode,
            delimiter=delimiter,
            file=opts.get("FILE"),
            ddname=opts.get("DDNAME"),
            reset=reset,
            options=option_pairs,
        )

    def _parse_errorlevel(self, args: str, span: SourceSpan, explicit_set: bool) -> BteqErrorLevel:
        text = args.strip()
        unknown = text.upper().startswith("UNKNOWN")
        if unknown:
            text = text[7:].strip()
        codes: list[int] = []
        mode: t.Literal["SEVERITY", "ON", "OFF"] = "ON"
        severity: int | None = None
        m = re.match(r"\(([^)]+)\)", text)
        if m:
            codes = [int(x.strip()) for x in m.group(1).split(",")]
            text = text[m.end() :].strip()
        elif text.split()[0].isdigit():
            codes = [int(text.split()[0])]
            text = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        upper = text.upper()
        if upper.startswith("SEVERITY"):
            mode = "SEVERITY"
            sev = re.search(r"SEVERITY\s+(\d+)", upper)
            if sev:
                severity = int(sev.group(1))
        elif upper.startswith("OFF"):
            mode = "OFF"
        else:
            mode = "ON"
        return BteqErrorLevel(
            span=span,
            mode=mode,
            codes=tuple(codes),
            unknown=unknown,
            severity=severity,
            explicit_set=explicit_set,
        )

    def _parse_if(self, line: str, span: SourceSpan) -> BteqIf:
        rest = _strip_dot_prefix(line)
        if not rest.upper().startswith("IF"):
            self._error("Malformed .IF directive", span=span)
        body = rest[2:].strip()
        upper_body = body.upper()
        then_idx = upper_body.rfind(" THEN")
        if then_idx < 0:
            self._error("Missing THEN in .IF directive", span=span)
        cond_raw = body[:then_idx].strip()
        after_then = body[then_idx + 5 :].strip()
        condition = _parse_condition(cond_raw, self._dialect)

        if after_then:
            inline_nodes = self._parse_inline_then(after_then, span)
            return BteqIf(
                span=span,
                condition=condition,
                condition_raw=cond_raw,
                then_body=tuple(inline_nodes),
                is_block=False,
            )

        then_body = self._parse_statement_list(stop_at_if_boundaries=True)
        elifs: list[BteqElseIf] = []
        else_body: tuple[BteqNode, ...] = ()
        while True:
            chunk = self._current()
            if chunk is None:
                self._error("Unclosed .IF block", span=span)
            if _is_endif(chunk.text):
                self._advance()
                break
            name = _directive_name(chunk.text)
            if name == "ELSEIF":
                elif_chunk = self._advance()
                assert elif_chunk is not None
                elifs.append(self._parse_elseif(elif_chunk))
                continue
            if name == "ELSE":
                self._advance()
                else_nodes = self._parse_statement_list(stop_at_if_boundaries=True)
                end_chunk = self._current()
                if end_chunk is None or not _is_endif(end_chunk.text):
                    self._error("Unclosed .IF block after .ELSE", span=span)
                self._advance()
                return BteqIf(
                    span=span,
                    condition=condition,
                    condition_raw=cond_raw,
                    then_body=tuple(then_body),
                    elifs=tuple(elifs),
                    else_body=tuple(else_nodes),
                    is_block=True,
                )
            self._error(f"Unexpected directive in .IF block: {chunk.text}", span=chunk.span)

        return BteqIf(
            span=span,
            condition=condition,
            condition_raw=cond_raw,
            then_body=tuple(then_body),
            elifs=tuple(elifs),
            else_body=else_body,
            is_block=True,
        )

    def _parse_elseif(self, chunk: _Chunk) -> BteqElseIf:
        rest = _strip_dot_prefix(chunk.text)
        body_text = rest.upper()
        if body_text.startswith("ELSEIF"):
            rest = rest[6:].strip()
        elif body_text.startswith("ELSE IF"):
            rest = rest[7:].strip()
        upper = rest.upper()
        then_idx = upper.rfind(" THEN")
        if then_idx < 0:
            self._error("Missing THEN in .ELSEIF directive", span=chunk.span)
        cond_raw = rest[:then_idx].strip()
        after = rest[then_idx + 5 :].strip()
        if after:
            self._error(".ELSEIF with inline command is not supported", span=chunk.span)
        condition = _parse_condition(cond_raw, self._dialect)
        elif_body = self._parse_statement_list(stop_at_if_boundaries=True)
        return BteqElseIf(
            span=chunk.span,
            condition=condition,
            condition_raw=cond_raw,
            body=tuple(elif_body),
        )

    def _parse_inline_then(self, text: str, span: SourceSpan) -> list[BteqNode]:
        stripped = text.strip()
        if stripped.upper().startswith("GOTO") or stripped.upper().startswith(".GOTO"):
            target = _strip_dot_prefix(stripped)
            target = target[4:].strip() if target.upper().startswith("GOTO") else target
            return [BteqGoto(span=span, target=target.split()[0] if target else "")]
        if stripped.upper().startswith("QUIT") or stripped.upper().startswith(".QUIT"):
            target = _strip_dot_prefix(stripped)
            code_raw = target.split(None, 1)[1] if len(target.split(None, 1)) > 1 else ""
            rc = _parse_return_code(code_raw, self._dialect) if code_raw else None
            return [BteqQuit(span=span, return_code=rc, kind="QUIT")]
        if stripped.upper().startswith("EXIT") or stripped.upper().startswith(".EXIT"):
            target = _strip_dot_prefix(stripped)
            code_raw = target.split(None, 1)[1] if len(target.split(None, 1)) > 1 else ""
            rc = _parse_return_code(code_raw, self._dialect) if code_raw else None
            return [BteqQuit(span=span, return_code=rc, kind="EXIT")]
        if stripped.startswith("."):
            return [self._parse_directive(_Chunk(_ChunkKind.DIRECTIVE, stripped, span))]
        return [self._parse_directive(_Chunk(_ChunkKind.DIRECTIVE, f".{stripped}", span))]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse(
    source: str,
    *,
    dialect: DialectType = Teradata,
    on_sql_error: t.Literal["raise", "fallback"] = "raise",
) -> BteqScript:
    """Parse a Teradata BTEQ script into a typed BteqScript AST."""
    return _BteqParser(source, dialect, on_sql_error).parse()


def parse_file(
    path: str | Path,
    *,
    encoding: str = "utf-8",
    dialect: DialectType = Teradata,
    on_sql_error: t.Literal["raise", "fallback"] = "raise",
) -> BteqScript:
    text = Path(path).read_text(encoding=encoding)
    return parse(text, dialect=dialect, on_sql_error=on_sql_error)
