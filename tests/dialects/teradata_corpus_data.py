from __future__ import annotations

import re
from pathlib import Path

# Teradata parser/generator changes belong on branch `feature/teradata-validtime-ddl-8702`.
# This module and the corpus fixture are maintained on `feature/teradata-corpus-tests-8702`
# (merge validtime into corpus before expecting corpus rows to pass).

FIXTURE_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "teradata_corpus.sql"
_HEADER = re.compile(r"^-- (\d{4})\s*$", re.MULTILINE)
_NOT_TERADATA = re.compile(r"^#\s*@not_teradata:\s*(.+)\s*$", re.MULTILINE)

# Conflict-zone corpus IDs that use ANSI / non-Teradata SQL. Do not extend the parser for these.
DOCUMENTED_NON_TERADATA: dict[str, str] = {
    "0110": "GROUP BY ALL is not supported in Teradata",
    "0114": "NULLS FIRST / NULLS LAST is not supported in Teradata ORDER BY",
    "0126": "NATURAL JOIN is not supported in Teradata",
    "0127": "NATURAL LEFT OUTER JOIN is not supported in Teradata",
    "0128": "JOIN ... USING (...) is not supported in Teradata",
    "0147": "INTERSECT ALL is not supported in Teradata",
    "0149": "EXCEPT ALL is not supported in Teradata",
    "0151": "MINUS ALL is not supported in Teradata",
    "0168": "IS [NOT] DISTINCT FROM is not supported in Teradata",
    "0175": "SIMILAR TO is not supported in Teradata (use REGEXP_SIMILAR)",
    "0199": "IS UNKNOWN is not supported in Teradata",
    "0200": "BETWEEN SYMMETRIC is not supported in Teradata",
    "0213": "NTH_VALUE(...) FROM FIRST is not a Teradata built-in form",
    "0214": "NTH_VALUE(...) FROM LAST is not a Teradata built-in form",
    "0225": "RANGE window frames are not supported in Teradata OVER clauses",
    "0226": "NULLS FIRST / NULLS LAST is not supported in Teradata ORDER BY / OVER",
    "0231": "PERCENTILE_CONT ... OVER is not supported as a Teradata window function",
    "0232": "PERCENTILE_DISC ... OVER is not supported as a Teradata window function",
    "0257": "LISTAGG ... WITHIN GROUP is not supported in Teradata",
    "0258": "LISTAGG ... WITHIN GROUP is not supported in Teradata",
    "0259": "LISTAGG ... WITHIN GROUP is not supported in Teradata",
    "0362": "LOCALTIME / LOCALTIMESTAMP are not supported in Teradata",
    "0980": "IS NOT DISTINCT FROM is not supported in Teradata",
    "0984": "NULLS LAST is not supported in Teradata ORDER BY",
    "0997": "LISTAGG ... ON OVERFLOW ... WITHIN GROUP is not supported in Teradata",
}

CORPUS_NOT_TERADATA = DOCUMENTED_NON_TERADATA


def _strip_not_teradata_comments(block: str) -> tuple[str, str | None]:
    reason: str | None = None
    lines: list[str] = []
    for line in block.splitlines():
        match = _NOT_TERADATA.match(line.strip())
        if match:
            reason = match.group(1).strip()
            continue
        lines.append(line)
    return "\n".join(lines).strip(), reason


def load_corpus() -> list[tuple[str, str, str | None]]:
    text = FIXTURE_PATH.read_text(encoding="utf-8")
    matches = list(_HEADER.finditer(text))
    if not matches:
        raise ValueError("Corpus fixture contains no '-- NNNN' headers")

    entries: list[tuple[str, str, str | None]] = []
    for index, match in enumerate(matches):
        case_id = match.group(1)
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        block = text[start:end].strip()
        block, reason = _strip_not_teradata_comments(block)
        if reason is None and case_id in DOCUMENTED_NON_TERADATA:
            reason = DOCUMENTED_NON_TERADATA[case_id]
        if not block.endswith(";"):
            raise ValueError(f"Corpus entry {case_id} must end with ';'")
        entries.append((case_id, block, reason))

    return entries