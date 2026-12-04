from __future__ import annotations

import re
import typing as t

from sqlglot import exp, generator, transforms
from sqlglot.dialects.dialect import (
    max_or_greatest,
    min_or_least,
    rename_func,
    strposition_sql,
    to_number_with_nls_param,
)
from sqlglot.helper import csv
from collections import defaultdict


def _date_add_sql(
    kind: t.Literal["+", "-"],
) -> t.Callable[[TeradataGenerator, exp.DateAdd | exp.DateSub], str]:
    def func(self: TeradataGenerator, expression: exp.DateAdd | exp.DateSub) -> str:
        this = self.sql(expression, "this")
        unit = expression.args.get("unit")
        value = self._simplify_unless_literal(expression.expression)

        if not isinstance(value, exp.Literal):
            self.unsupported("Cannot add non literal")

        if isinstance(value, exp.Neg):
            kind_to_op = {"+": "-", "-": "+"}
            value = exp.Literal.string(value.this.to_py())
        else:
            kind_to_op = {"+": "+", "-": "-"}
            value.set("is_string", True)

        return f"{this} {kind_to_op[kind]} {self.sql(exp.Interval(this=value, unit=unit))}"

    return func


class TeradataGenerator(generator.Generator):
    SELECT_KINDS: tuple[str, ...] = ()
    CREATE_FUNCTION_RETURN_AS = False
    TRY_SUPPORTED = False
    # Teradata ALTER TABLE ADD does not take the COLUMN keyword.
    ALTER_TABLE_INCLUDE_COLUMN_KEYWORD = False
    SUPPORTS_UESCAPE = True
    SUPPORTS_DECODE_CASE = False
    TERADATA_ORDERED_FUNCS = frozenset(
        {"CSUM", "MAVG", "MSUM", "MDIFF", "QUANTILE", "RANK", "PERCENT_RANK", "CUME_DIST"}
    )

    AFTER_HAVING_MODIFIER_TRANSFORMS = generator.AFTER_HAVING_MODIFIER_TRANSFORMS

    LIMIT_IS_TOP = True
    JOIN_HINTS = False
    TABLE_HINTS = False
    QUERY_HINTS = False
    TABLESAMPLE_KEYWORDS = "SAMPLE"
    LAST_DAY_SUPPORTS_DATE_PART = False
    CAN_IMPLEMENT_ARRAY_ANY = True
    TZ_TO_WITH_TIME_ZONE = True
    ARRAY_SIZE_NAME = "CARDINALITY"

    TYPE_MAPPING = {
        **generator.Generator.TYPE_MAPPING,
        exp.DType.GEOMETRY: "ST_GEOMETRY",
        exp.DType.DOUBLE: "DOUBLE PRECISION",
        exp.DType.TIMESTAMPTZ: "TIMESTAMP",
        exp.DType.TIMETZ: "TIME",
        exp.DType.BLOB: "BLOB",
    }

    PROPERTIES_LOCATION = {
        **generator.Generator.PROPERTIES_LOCATION,
        exp.QueueProperty: exp.Properties.Location.POST_NAME,
        exp.DeterministicProperty: exp.Properties.Location.POST_SCHEMA,
        exp.PostSchemaFallbackProperty: exp.Properties.Location.POST_SCHEMA,
        exp.TeradataResultSetsProperty: exp.Properties.Location.POST_SCHEMA,
        exp.OnCommitProperty: exp.Properties.Location.POST_INDEX,
        exp.PartitionedByProperty: exp.Properties.Location.POST_EXPRESSION,
        exp.StabilityProperty: exp.Properties.Location.POST_CREATE,
    }
    RENAME_REQUIRES_COLUMN_KEYWORD = False

    TRANSFORMS = {
        **generator.Generator.TRANSFORMS,
        exp.TriggerExecute: lambda self, e: self.triggerexecute_sql(e),
        exp.ArgMax: rename_func("MAX_BY"),
        exp.ArgMin: rename_func("MIN_BY"),
        exp.Max: max_or_greatest,
        exp.Min: min_or_least,
        exp.Pow: lambda self, e: self.binary(e, "**"),
        exp.Rand: lambda self, e: self.func("RANDOM", e.args.get("lower"), e.args.get("upper")),
        exp.Select: transforms.preprocess(
            [transforms.eliminate_distinct_on, transforms.eliminate_semi_and_anti_joins]
        ),
        exp.StrPosition: lambda self, e: strposition_sql(
            self, e, func_name="INSTR", supports_position=True, supports_occurrence=True
        ),
        exp.StrToDate: lambda self, e: (
            f"CAST({self.sql(e, 'this')} AS DATE FORMAT {self.format_time(e)})"
        ),
        exp.ToChar: lambda self, e: self.function_fallback_sql(e),
        exp.ToNumber: to_number_with_nls_param,
        exp.Use: lambda self, e: f"DATABASE {self.sql(e, 'this')}",
        exp.DateAdd: _date_add_sql("+"),
        exp.DateSub: _date_add_sql("-"),
        exp.Quarter: lambda self, e: self.sql(exp.Extract(this="QUARTER", expression=e.this)),
    }

    def bitwiseand_sql(self, expression: exp.BitwiseAnd) -> str:
        return self.func("BITAND", expression.this, expression.expression)

    def currenttimestamp_sql(self, expression: exp.CurrentTimestamp) -> str:
        prefix, suffix = ("(", ")") if expression.this else ("", "")
        return self.func("CURRENT_TIMESTAMP", expression.this, prefix=prefix, suffix=suffix)

    def _teradata_cast_type_parts(self, to: exp.Expr) -> list[str]:
        if isinstance(to, exp.AtTimeZone):
            return [self.sql(to)]
        if isinstance(to, exp.Tuple) and len(to.expressions) == 2:
            first, second = to.expressions
            if isinstance(second, exp.AtTimeZone) and self.sql(first) == self.sql(second.this):
                return [self.sql(second)]
        if isinstance(to, exp.Tuple):
            parts: list[str] = []
            for part in to.expressions:
                parts.extend(self._teradata_cast_type_parts(part))
            return parts
        if isinstance(to, exp.DataType):
            return [self.sql(to)]
        if isinstance(to, exp.Var):
            return [to.name]
        return [self.sql(to)]

    def _teradata_cast_type_sql(self, to: exp.Expr) -> str:
        return " ".join(self._teradata_cast_type_parts(to))

    def cast_sql(self, expression: exp.Cast, safe_prefix: str | None = None) -> str:
        if expression.to.this == exp.DType.UNKNOWN and expression.args.get("format"):
            expression.to.pop()

        format_sql = self.sql(expression, "format")
        format_sql = f" FORMAT {format_sql}" if format_sql else ""
        to = expression.args.get("to")
        to_sql = self._teradata_cast_type_sql(to) if to else ""
        to_sql = f" {to_sql}" if to_sql else ""
        action = self.sql(expression, "action")
        action = f" {action}" if action else ""
        default = self.sql(expression, "default")
        default = f" DEFAULT {default} ON CONVERSION ERROR" if default else ""
        return f"{safe_prefix or ''}CAST({self.sql(expression, 'this')} AS{to_sql}{default}{format_sql}{action})"

    def unicodestring_sql(self, expression: exp.UnicodeString) -> str:
        this = expression.this
        escape = expression.args.get("escape")
        escape_sql = f" UESCAPE {self.sql(escape)}" if escape else ""
        return f"U&'{this}'{escape_sql}"

    def trycast_sql(self, expression: exp.TryCast) -> str:
        return self.cast_sql(expression, safe_prefix="TRY")

    def blockcompressionproperty_sql(self, expression: exp.BlockCompressionProperty) -> str:
        autotemp = expression.args.get("autotemp")
        if autotemp is True:
            return "BLOCKCOMPRESSION=AUTOTEMP"
        if autotemp is not None:
            return f"BLOCKCOMPRESSION=AUTOTEMP({self.expressions(autotemp)})"
        return super().blockcompressionproperty_sql(expression)

    def lockingproperty_sql(self, expression: exp.LockingProperty) -> str:
        kind = expression.args.get("kind")
        this = f" {self.sql(expression, 'this')}" if expression.this else ""
        for_or_in = expression.args.get("for_or_in")
        for_or_in = f" {for_or_in}" if for_or_in else ""
        lock_type = expression.args.get("lock_type")
        lock_type_sql = f" {lock_type}" if lock_type else ""
        override = " OVERRIDE" if expression.args.get("override") else ""
        nowait = " NOWAIT" if expression.args.get("nowait") else ""
        return f"LOCKING {kind}{this}{for_or_in}{lock_type_sql}{override}{nowait}"

    def any_sql(self, expression: exp.Any) -> str:
        this_expr = expression.this
        if isinstance(this_expr, exp.Paren):
            this_expr = this_expr.this
        if isinstance(this_expr, exp.Subquery):
            return f"ANY {self.sql(this_expr)}"
        if isinstance(this_expr, exp.UNWRAPPED_QUERIES):
            return f"ANY {self.wrap(self.sql(this_expr))}"
        return f"ANY ({self.sql(this_expr)})"

    def ordered_sql(self, expression: exp.Ordered) -> str:
        this_sql = self.sql(expression, "this")
        desc = expression.args.get("desc")
        sort_order = " DESC" if desc else (" ASC" if desc is False else "")

        parent = expression.find_ancestor(exp.Anonymous, exp.AggFunc)
        if isinstance(parent, exp.Anonymous):
            parent_name = parent.this.upper()
        elif parent:
            parent_name = parent.sql_name().upper()
        else:
            parent_name = ""
        if parent_name in self.TERADATA_ORDERED_FUNCS:
            return f"{this_sql}{sort_order}"

        window = expression.find_ancestor(exp.Window)
        if window and not expression.find_ancestor(exp.Select):
            parent = expression.parent
            if (
                isinstance(parent, exp.Order)
                and window.args.get("reset")
                and not expression.args.get("desc")
            ):
                return f"{this_sql}{sort_order}"

        return super().ordered_sql(expression)

    def partitionedbyproperty_sql(self, expression: exp.PartitionedByProperty) -> str:
        return f"PARTITION BY {self.sql(expression, 'this')}"

    # FROM before SET in Teradata UPDATE syntax
    # https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/Teradata-VantageTM-SQL-Data-Manipulation-Language-17.20/Statement-Syntax/UPDATE/UPDATE-Syntax-Basic-Form-FROM-Clause
    def update_sql(self, expression: exp.Update) -> str:
        this = self.sql(expression, "this")
        from_sql = self.sql(expression, "from_")
        set_sql = self.expressions(expression, flat=True)
        where_sql = self.sql(expression, "where")
        sql = f"UPDATE {this}{from_sql} SET {set_sql}{where_sql}"
        return self.prepend_ctes(expression, sql)

    def mod_sql(self, expression: exp.Mod) -> str:
        return self.binary(expression, "MOD")

    def rangen_sql(self, expression: exp.RangeN) -> str:
        this = self.sql(expression, "this")
        expressions_sql = self.expressions(expression)
        each_sql = self.sql(expression, "each")
        each_sql = f" EACH {each_sql}" if each_sql else ""

        return f"RANGE_N({this} BETWEEN {expressions_sql}{each_sql})"

    def lockingstatement_sql(self, expression: exp.LockingStatement) -> str:
        """Generate SQL for LOCKING statement"""
        locking_clause = self.sql(expression, "this")
        query_sql = self.sql(expression, "expression")

        return f"{locking_clause} {query_sql}"

    def createable_sql(self, expression: exp.Create, locations: defaultdict) -> str:
        kind = self.sql(expression, "kind").upper()
        if kind == "TABLE" and locations.get(exp.Properties.Location.POST_NAME):
            if locations.get(exp.Properties.Location.POST_WITH):
                return super().createable_sql(expression, locations)
            this_name = self.sql(expression.this, "this")
            this_properties = self.properties(
                exp.Properties(expressions=locations[exp.Properties.Location.POST_NAME]),
                wrapped=False,
                prefix=",",
            )
            this_schema = self.schema_columns_sql(expression.this)
            return f"{this_name}{this_properties}{self.sep()}{this_schema}"

        return super().createable_sql(expression, locations)

    def extract_sql(self, expression: exp.Extract) -> str:
        this = self.sql(expression, "this")
        if this.upper() != "QUARTER":
            return super().extract_sql(expression)

        to_char = exp.func("to_char", expression.expression, exp.Literal.string("Q"))
        return self.sql(exp.cast(to_char, exp.DType.INT))

    def interval_sql(self, expression: exp.Interval) -> str:
        unit = expression.args.get("unit")
        if isinstance(unit, exp.Var) and " TO " in unit.name.upper():
            this_expr = expression.this
            this = self.sql(this_expr)
            if this and not isinstance(this_expr, exp.Paren):
                this = f"({this})"
            return f"{this} {unit.name}" if this else unit.name
        return super().interval_sql(expression)

    def datatype_sql(self, expression: exp.DataType) -> str:
        if expression.this == exp.DType.INTERVAL:
            exprs = expression.expressions
            if len(exprs) == 2:
                return f"INTERVAL {self.sql(exprs[0])} TO {self.sql(exprs[1])}"
        if (
            expression.this == exp.DType.ARRAY
            and expression.args.get("values")
            and expression.expressions
        ):
            inner = self.sql(expression.expressions[0])
            values = self.expressions(expression, key="values", flat=True)
            return f"{inner} ARRAY[{values}]"
        if expression.this == exp.DType.USERDEFINED and expression.args.get("kind") == "DATASET":
            storage = self.expressions(expression, flat=True)
            storage = f" STORAGE FORMAT {storage}" if storage else ""
            return f"DATASET{storage}"
        return super().datatype_sql(expression)

    def currenttime_sql(self, expression: exp.CurrentTime) -> str:
        precision = self.sql(expression, "this")
        return f"CURRENT_TIME({precision})" if precision else "CURRENT_TIME"

    def create_sql(self, expression: exp.Create) -> str:
        sql = super().create_sql(expression)
        kind = str(expression.args.get("kind") or "").upper()
        if expression.args.get("recursive") and kind == "VIEW":
            sql = sql.replace("CREATE VIEW", "CREATE RECURSIVE VIEW", 1).replace(
                "CREATE OR REPLACE VIEW",
                "CREATE OR REPLACE RECURSIVE VIEW",
                1,
            )
        if kind in ("PROCEDURE", "FUNCTION"):
            sql = sql.replace(" AS BEGIN", " BEGIN", 1).replace(" AS RETURN", " RETURN", 1)
            sql = re.sub(r"\s+AS\s+(\w+):\s+BEGIN", r" \1: BEGIN", sql, count=1)
            if (
                kind == "PROCEDURE"
                and isinstance(expression.expression, exp.SplBody)
                and not expression.expression.expressions
                and "BEGIN" not in sql
            ):
                sql = f"{sql} BEGIN END"
            elif (
                kind == "PROCEDURE"
                and expression.args.get("begin")
                and not sql.rstrip().upper().endswith(" END")
            ):
                sql = f"{sql} END"
        return sql

    def select_sql(self, expression: exp.Select) -> str:
        sql = super().select_sql(expression)
        reports = expression.args.get("report_with") or []
        if reports:
            sql = f"{sql} {' '.join(self.sql(r) for r in reports)}"
        extra = []
        if expression.args.get("consume"):
            extra.append("AND CONSUME")
        normalize = expression.args.get("normalize")
        if normalize:
            extra.append(self.sql(normalize))
        if not extra and not reports:
            return sql
        if not extra:
            return sql
        marker = "SELECT"
        index = sql.rfind(marker) if expression.args.get("with_") else sql.find(marker)
        if index < 0:
            return sql
        at = index + len(marker)
        return f"{sql[:at]} {' '.join(extra)}{sql[at:]}"

    def delete_sql(self, expression: exp.Delete) -> str:
        kind = expression.args.get("target_kind")
        if kind:
            return f"DELETE {kind} {self.sql(expression, 'this')}"
        if expression.args.get("all"):
            this = self.sql(expression, "this") or self.expressions(
                expression, key="tables", flat=True
            )
            where = self.sql(expression, "where")
            using = expression.args.get("using")
            if isinstance(using, list):
                from_ = ", ".join(self.sql(item) for item in using)
            else:
                from_ = self.sql(expression, "using")
            from_sql = f" FROM {from_}" if from_ else ""
            return f"DELETE {this} ALL{from_sql}{where}"
        return super().delete_sql(expression)

    def group_sql(self, expression: exp.Group) -> str:
        sql = super().group_sql(expression)
        time = self.sql(expression, "time")
        report = self.sql(expression, "with_")
        if time:
            sql = f" GROUP BY {time}"
        if report:
            sql = f"{sql} {report}"
        return sql

    def windowspec_sql(self, expression: exp.WindowSpec) -> str:
        kind = self.sql(expression, "kind")
        start = csv(self.sql(expression, "start"), self.sql(expression, "start_side"), sep=" ")
        end = expression.args.get("end")
        end_side = expression.args.get("end_side")
        if not end and start:
            return f"{kind} {start}".strip()
        return super().windowspec_sql(expression)

    def window_sql(self, expression: exp.Window) -> str:
        this = self.sql(expression, "this")
        partition = self.partition_by_sql(expression)
        order = expression.args.get("order")
        order_sql = self.order_sql(order, flat=True) if order else ""
        reset = self.sql(expression, "reset")
        if reset:
            order_sql = f"{order_sql} RESET WHEN {reset}" if order_sql else f"RESET WHEN {reset}"
        spec = self.sql(expression, "spec")
        alias = self.sql(expression, "alias")
        over = self.sql(expression, "over") or "OVER"

        this = f"{this} {'AS' if expression.arg_key == 'windows' else over}"
        first = expression.args.get("first")
        first = "" if first is None else ("FIRST" if first else "LAST")

        if not partition and not order_sql and not spec and alias:
            return f"{this} {alias}"

        args = self.format_args(
            *[arg for arg in (alias, first, partition, order_sql, spec) if arg], sep=" "
        )
        return f"{this} ({args})"

    def index_sql(self, expression: exp.Index) -> str:
        if not expression.args.get("table"):
            sql = super().index_sql(expression)
        else:
            unique = "UNIQUE " if expression.args.get("unique") else ""
            primary = "PRIMARY " if expression.args.get("primary") else ""
            name = self.sql(expression, "this")
            name = f"{name} " if name else ""
            params = self.sql(expression, "params")
            params = f"{params} " if params else ""
            table = self.sql(expression, "table")
            sql = f"{unique}{primary}INDEX {name}{params}ON {table}"
        order = self.sql(expression, "order")
        return f"{sql} {order}" if order else sql

    def tablesample_sql(
        self,
        expression: exp.TableSample,
        tablesample_keyword: str | None = None,
    ) -> str:
        method = expression.text("method")
        exprs = expression.expressions or []
        if method == "WHEN":
            parts: list[str] = []
            idx = 0
            while idx < len(exprs):
                if not isinstance(exprs[idx], exp.Predicate):
                    break
                condition = self.sql(exprs[idx])
                idx += 1
                values: list[str] = []
                while idx < len(exprs) and not isinstance(exprs[idx], exp.Predicate):
                    values.append(self.sql(exprs[idx]))
                    idx += 1
                if values:
                    parts.append(f"WHEN {condition} THEN {', '.join(values)}")
                else:
                    parts.append(f"WHEN {condition}")
            if idx < len(exprs):
                parts.append(f"ELSE {self.sql(exprs[idx])}")
            if not parts:
                return f"{self.sql(expression, 'this')} SAMPLE WHEN {self.expressions(expression)}"
            suffix = " END" if any("THEN" in part for part in parts) else ""
            return f"{self.sql(expression, 'this')} SAMPLE {' '.join(parts)}{suffix}"
        values = self.expressions(expression)
        if method:
            return f"{self.sql(expression, 'this')} SAMPLE {method} {values}"
        return f"{self.sql(expression, 'this')} SAMPLE {values}"

    def periodbound_sql(self, expression: exp.PeriodBound) -> str:
        return self.func(expression.text("this"), expression.expression)

    def normalizeclause_sql(self, expression: exp.NormalizeClause) -> str:
        on = expression.text("this")
        return f"NORMALIZE ON {on}" if on else "NORMALIZE"

    def temporalquery_sql(self, expression: exp.TemporalQuery) -> str:
        qualifiers = self.expressions(expression, flat=True, sep=" AND ")
        as_of = self.sql(expression, "as_of")
        as_of = f" AS OF {as_of}" if as_of else ""
        period = self.sql(expression, "expression")
        period = f" PERIOD {period}" if period else ""
        return f"{qualifiers}{as_of}{period} {self.sql(expression, 'this')}"

    def temporaltable_sql(self, expression: exp.TemporalTable) -> str:
        return f"{self.sql(expression, 'this')} {expression.text('kind')} AS OF {self.sql(expression, 'expression')}"

    def expand_sql(self, expression: exp.Expand) -> str:
        alias = self.sql(expression, "alias")
        alias = f" AS {alias}" if alias else ""
        anchor = expression.args.get("anchor")
        by = self.sql(expression, "by")
        if anchor and by:
            anchor_sql = f" BY ANCHOR PERIOD {by}"
        else:
            anchor_sql = " ANCHOR" if anchor else ""
            anchor_sql = f"{anchor_sql} BY {by}" if by and not anchor else anchor_sql
        return (
            f"{self.sql(expression, 'this')} EXPAND ON {self.sql(expression, 'expression')}"
            f"{alias}{anchor_sql}"
        )

    def periodpredicate_sql(self, expression: exp.PeriodPredicate) -> str:
        return f"{self.sql(expression, 'this')} {expression.text('kind')} {self.sql(expression, 'expression')}"

    def casen_sql(self, expression: exp.CaseN) -> str:
        args = self.expressions(expression, flat=True)
        if expression.args.get("no_case"):
            args = f"{args}, NO CASE" if args else "NO CASE"
        if expression.args.get("unknown"):
            args = f"{args}, UNKNOWN" if args else "UNKNOWN"
        return f"CASE_N({args})"

    def columnphrase_sql(self, expression: exp.ColumnPhrase) -> str:
        inner = f"{expression.text('kind')} {self.sql(expression, 'expression')}"
        this = self.sql(expression, "this")
        if this:
            return f"{this} ({inner})"
        return inner

    def _teradata_output_modifier_part_sql(self, part: exp.Expression) -> str:
        if isinstance(part, exp.ColumnPhrase):
            return self.columnphrase_sql(part)
        if isinstance(part, exp.FormatPhrase):
            return f"FORMAT {self.sql(part, 'format')}"
        if isinstance(part, exp.DataType):
            return self.sql(part)
        if isinstance(part, exp.Tuple):
            return self.expressions(part, flat=True)
        return self.sql(part)

    def teradataoutputmodifier_sql(self, expression: exp.TeradataOutputModifier) -> str:
        parts = ", ".join(
            self._teradata_output_modifier_part_sql(part) for part in expression.expressions
        )
        return f"{self.sql(expression, 'this')} ({parts})"

    def teradataliteralsuffix_sql(self, expression: exp.TeradataLiteralSuffix) -> str:
        return f"{self.sql(expression, 'this')}{expression.text('kind')}"

    def groupbytime_sql(self, expression: exp.GroupByTime) -> str:
        this = expression.this
        if isinstance(this, exp.Tuple):
            parts: list[str] = [self.sql(this.expressions[0])]
            for extra in this.expressions[1:]:
                if isinstance(extra, exp.Anonymous) and extra.this == "TIMECODE":
                    args = self.expressions(extra, flat=True)
                    parts.append(f"USING TIMECODE({args})")
                elif isinstance(extra, exp.Anonymous) and extra.this == "FILL":
                    args = self.expressions(extra, flat=True)
                    parts.append(f"FILL({args})")
                else:
                    parts.append(self.sql(extra))
            body = " AND ".join(parts[1:]) if len(parts) > 1 else parts[0]
            if len(parts) > 1:
                return f"TIME ({parts[0]} AND {body})" if "USING" in body or "FILL" in body else f"TIME ({' AND '.join(parts)})"
            return f"TIME ({body})"
        return f"TIME ({self.sql(this)})"

    def reportwith_sql(self, expression: exp.ReportWith) -> str:
        by = self.expressions(expression, flat=True)
        by = f" BY {by}" if by else ""
        return f"WITH {self.sql(expression, 'this')}{by}"

    def abortstatement_sql(self, expression: exp.AbortStatement) -> str:
        message = self.sql(expression, "this")
        message = f" {message}" if message else ""
        source = self.sql(expression, "expression")
        source = f" FROM {source}" if source else ""
        where = self.sql(expression, "where")
        return f"ABORT{message}{source}{where}"

    def usingmodifier_sql(self, expression: exp.UsingModifier) -> str:
        params = self.expressions(expression, flat=True)
        return f"USING ({params}) {self.sql(expression, 'this')}"

    def givestatement_sql(self, expression: exp.GiveStatement) -> str:
        return f"GIVE {self.sql(expression, 'this')} TO {self.sql(expression, 'expression')}"

    def table_sql(self, expression: exp.Table) -> str:
        if expression.args.get("table_keyword"):
            return f"TABLE ({self.sql(expression.this)})"
        return super().table_sql(expression)

    def modifystatement_sql(self, expression: exp.ModifyStatement) -> str:
        prefix = expression.text("prefix")
        options = self.expressions(expression, flat=True)
        tail = " ".join(part for part in (prefix, options) if part)
        tail = f" {tail}" if tail else ""
        return f"MODIFY {expression.text('kind')} {self.sql(expression, 'this')}{tail}"

    def collectstatistics_sql(self, expression: exp.CollectStatistics) -> str:
        kind = expression.text("kind") or "STATISTICS"
        using_options = self.expressions(expression, key="expression", flat=True)
        sample = ""
        if using_options:
            sample = f" USING {using_options}"
        elif expression.args.get("sample"):
            sample = " USING SAMPLE"
        on_expr = expression.args.get("on")
        if isinstance(on_expr, exp.Var):
            on = on_expr.name
        elif on_expr:
            on = on_expr.sql(dialect=self.dialect, identify=False)
        else:
            on = ""
        on = f" ON {on}" if on else ""
        columns_expr = expression.args.get("this")
        columns = self.sql(expression, "this")
        if columns and on and isinstance(columns_expr, exp.Tuple):
            columns = f" {columns}" if columns.startswith("(") else f" ({columns})"
        elif columns:
            columns = f" {columns}"
        body = f"{columns}{on}" if expression.args.get("leading") else f"{on}{columns}"
        return f"COLLECT {kind}{sample}{body}"

    def helpstatement_sql(self, expression: exp.HelpStatement) -> str:
        target = self.sql(expression, "expression")
        target = f" {target}" if target else ""
        source = self.sql(expression, "from_")
        source = f" FROM {source}" if source else ""
        return f"HELP {expression.text('this')}{target}{source}"

    def explainstatement_sql(self, expression: exp.ExplainStatement) -> str:
        fmt = expression.text("format")
        fmt = f" {fmt}" if fmt else ""
        using = self.expressions(expression, flat=True)
        using = f" USING ({using})" if using else ""
        return f"EXPLAIN{fmt}{using} {self.sql(expression, 'this')}"

    def renamestatement_sql(self, expression: exp.RenameStatement) -> str:
        kind = expression.text("kind")
        kind = f"{kind} " if kind else ""
        return (
            f"RENAME {kind}{self.sql(expression, 'this')} TO {self.sql(expression, 'expression')}"
        )

    def callstatement_sql(self, expression: exp.CallStatement) -> str:
        args = self.expressions(expression, flat=True)
        return f"CALL {self.sql(expression, 'this')}({args})"

    def executestatement_sql(self, expression: exp.ExecuteStatement) -> str:
        this = expression.this
        if isinstance(this, exp.Tuple):
            parts: list[str] = []
            for part in this.expressions:
                if isinstance(part, exp.TableOperator):
                    parts.append(self.sql(part))
                elif isinstance(part, exp.Tuple):
                    parts.append(f"({self.expressions(part, flat=True)})")
                elif isinstance(part, exp.Var):
                    parts.append(part.name)
                else:
                    parts.append(self.sql(part))
            return f"{expression.text('kind')} {' '.join(parts)}"
        args = self.expressions(expression, flat=True)
        args = f"({args})" if args else ""
        return f"{expression.text('kind')} {self.sql(expression, 'this')}{args}"

    def checkpointstatement_sql(self, expression: exp.CheckpointStatement) -> str:
        name = self.sql(expression, "expression")
        name = f" {name}" if name else ""
        return f"CHECKPOINT {self.sql(expression, 'this')}{name}"

    def teradatatransaction_sql(self, expression: exp.TeradataTransaction) -> str:
        return expression.text("this")

    def bteq_sql(self, expression: exp.Bteq) -> str:
        name = expression.text("this")
        if name == "IF":
            action = self.expressions(expression, flat=True)
            return f".IF {self.sql(expression, 'expression')} THEN {action}"
        if name == "=":
            return f"= {self.expressions(expression, flat=True)}"
        args = self.expressions(expression, flat=True, sep=" ")
        args = f" {args}" if args else ""
        return f".{name}{args}"

    def _teradata_operator_clause_sql(self, clause: exp.Expr) -> str:
        if isinstance(clause, exp.Tuple) and clause.expressions:
            head = clause.expressions[0]
            if isinstance(head, exp.Var):
                key = head.name
                rest = clause.expressions[1:]
                if key == "ORDER BY":
                    return f"ORDER BY {self.expressions(clause, flat=True, skip_first=True)}"
                if key in {"PARTITION BY", "HASH BY", "WHERE"}:
                    tail = self.expressions(clause, flat=True, skip_first=True)
                    return f"{key} {tail}"
                if key in {"MODE", "PATTERN", "FILL"}:
                    return f"{key}({self._teradata_operator_clause_sql(rest[0])})"
                if key in {"SYMBOLS", "RESULT", "SERIES_SPEC", "FUNC_PARAMS"}:
                    return f"{key}({self.expressions(clause, flat=True, skip_first=True)})"
                if len(rest) == 1:
                    return f"{key}({self.sql(rest[0])})"
            return self.expressions(clause, flat=True)
        if isinstance(clause, list):
            return ", ".join(self.sql(part) for part in clause)
        return self.sql(clause)

    def tableoperator_sql(self, expression: exp.TableOperator) -> str:
        name = expression.text("this")
        body = expression.args.get("expression")
        if isinstance(body, exp.Literal) and body.is_string and not expression.expressions:
            return f"{name}({body.this})"
        if name in ("STRTOK_SPLIT_TO_TABLE", "REGEXP_SPLIT_TO_TABLE") and not (
            expression.args.get("expression") or expression.args.get("using")
        ):
            args = self.expressions(expression, flat=True)
            returns = self.sql(expression, "returns")
            returns = f" RETURNS {returns}" if returns else ""
            return f"{name}({args}){returns}"

        parts: list[str] = []
        on_expr = expression.args.get("expression")
        on = self.sql(expression, "expression")
        if on:
            if isinstance(on_expr, exp.Table) and isinstance(on_expr.this, exp.Identifier):
                parts.append(f"ON {on}")
            else:
                parts.append(f"ON ({on})" if not on.startswith("(") else f"ON {on}")
        for clause in expression.expressions or []:
            parts.append(self._teradata_operator_clause_sql(clause))
        using = expression.args.get("using")
        if using:
            if isinstance(using, exp.Tuple):
                using_parts = [
                    self.sql(part) if not isinstance(part, exp.Alias) else f"{self.sql(part.this)}({self.sql(part.alias)})"
                    for part in using.expressions
                ]
                parts.append(" ".join(using_parts))
            else:
                parts.append(f"USING ({self.sql(using)})")
        returns = self.sql(expression, "returns")
        if returns:
            parts.append(f"RETURNS {returns}")
        return f"{name}({' '.join(parts)})"

    def newjson_sql(self, expression: exp.NewJson) -> str:
        return f"NEW JSON({self.sql(expression, 'this')})"

    def upsert_sql(self, expression: exp.Upsert) -> str:
        return f"{self.sql(expression, 'this')} ELSE {self.sql(expression, 'expression')}"

    def loggingerrors_sql(self, expression: exp.LoggingErrors) -> str:
        all_errors = " ALL" if expression.args.get("expression") else ""
        limit_sql = ""
        if expression.args.get("no_limit"):
            limit_sql = " WITH NO LIMIT"
        elif expression.expressions:
            limit_sql = f" WITH LIMIT OF {self.expressions(expression, flat=True)}"
        return f"{self.sql(expression, 'this')} LOGGING{all_errors} ERRORS{limit_sql}"

    def queueproperty_sql(self, expression: exp.QueueProperty) -> str:
        return "QUEUE"

    def withdefaultcolumnconstraint_sql(self, expression: exp.WithDefaultColumnConstraint) -> str:
        return "WITH DEFAULT"

    def teradataddl_sql(self, expression: exp.TeradataDdl) -> str:
        if expression.args.get("bare_replace"):
            replace = "REPLACE "
        elif expression.args.get("replace"):
            replace = "OR REPLACE "
        else:
            replace = ""
        kind = expression.text("kind")
        body_expr = expression.expression
        if isinstance(body_expr, exp.Select):
            name = self.sql(expression, "this")
            return f"{replace}{kind} {name} AS {self.sql(body_expr)}"
        if isinstance(body_expr, exp.Index):
            label = kind.removeprefix("CREATE ").removeprefix("UNIQUE ")
            unique = "UNIQUE" if body_expr.args.get("unique") else ""
            by_columns = self.expressions(expression, flat=True)
            by_sql = f" BY ({by_columns})" if by_columns else ""
            order_node = body_expr.args.get("order")
            order = self.sql(body_expr, "order")
            if isinstance(order_node, exp.Anonymous) and order_node.this == "HASH":
                order_sql = f"ORDER BY HASH ({self.expressions(order_node, flat=True)})"
            elif order and isinstance(order_node, exp.Paren):
                order_sql = f"ORDER BY HASH {order}"
            else:
                order_sql = f"ORDER BY {order}" if order else ""
            table_sql = (
                f"ON {self.sql(body_expr, 'table')}" if body_expr.args.get("table") else ""
            )
            params_sql = self.sql(body_expr, "params")
            name_sql = self.sql(body_expr, "this")
            if body_expr.args.get("params_post_table"):
                index_parts = [name_sql, table_sql, params_sql]
            else:
                index_parts = [name_sql, params_sql, table_sql]
            parts = [
                f"{replace}CREATE",
                unique,
                label,
                *index_parts,
                by_sql,
                order_sql,
            ]
            return " ".join(part for part in parts if part).replace("  ", " ")
        if kind == "CREATE MACRO":
            name = self.sql(expression, "this")
            params = self.expressions(expression, flat=True)
            params = f" ({params})" if params else ""
            body = expression.expression
            statements = self.expressions(body, sep="; ") if body else ""
            macro = "REPLACE MACRO" if expression.args.get("bare_replace") else f"{replace}CREATE MACRO"
            return f"{macro} {name}{params} AS ({statements};)"
        if kind == "CREATE ERROR TABLE" and expression.args.get("prefix") == "FOR":
            return f"CREATE ERROR TABLE FOR {self.sql(expression, 'expression')}"
        if kind == "CREATE CAST":
            cast_expr = expression.expression
            cast_pair = (
                f"{self.sql(cast_expr, 'this')} AS {self.sql(cast_expr, 'to')}"
                if isinstance(cast_expr, exp.Cast)
                else self.sql(cast_expr)
            )
            function = self.expressions(expression, flat=True)
            assignment = " AS ASSIGNMENT" if expression.args.get("prefix") == "ASSIGNMENT" else ""
            return f"CREATE CAST ({cast_pair}) WITH FUNCTION {function}{assignment}"
        if kind == "CREATE TYPE":
            name = self.sql(expression, "this")
            schema = self.sql(expression, "expression")
            no_final = " NOT FINAL" if expression.expressions else ""
            return f"CREATE TYPE {name} AS {schema}{no_final}"
        if kind == "CREATE FOREIGN TABLE":
            name = self.sql(expression, "this")
            options = self.expressions(expression, flat=True)
            options = f", EXTERNAL SECURITY {options}" if options else ""
            schema = self.sql(expression, "expression")
            return f"CREATE FOREIGN TABLE {name}{options} {schema}"
        if kind == "CREATE SERVER":
            name = self.sql(expression, "this")
            options = self.expressions(expression, flat=True)
            options = f" EXTERNAL SECURITY {options}" if options else ""
            return f"CREATE SERVER {name}{options}"
        if kind == "CREATE AUTHORIZATION":
            name = self.sql(expression, "this")
            options = self.expressions(expression, flat=True)
            return f"CREATE AUTHORIZATION {name} {options}"
        name = self.sql(expression, "this")
        name = f" {name}" if name else ""
        prefix = expression.text("prefix")
        options = self.expressions(expression, flat=True)
        if prefix == "FROM":
            source = self.sql(expression, "expression")
            options = f" AS {options}" if options else ""
            return f"{replace}{kind}{name} FROM {source}{options}"
        if prefix == "ON":
            return f"{kind} ON {self.sql(expression, 'this')}"
        if prefix == "AS":
            options = f" AS {options}" if options else ""
        elif prefix:
            options = f" {prefix}{options}"
        elif options:
            options = f" {options}"
        body = self.sql(expression, "expression")
        body = f" {body}" if body else ""
        return f"{replace}{kind}{name}{options}{body}"

    def echostatement_sql(self, expression: exp.EchoStatement) -> str:
        return f"ECHO {self.sql(expression, 'this')}"

    def drop_sql(self, expression: exp.Drop) -> str:
        kind = expression.args.get("kind")
        if not kind:
            return f"DROP {self.sql(expression, 'this')}"
        return super().drop_sql(expression)

    def alter_sql(self, expression: exp.Alter) -> str:
        actions = expression.args.get("actions") or []
        if len(actions) == 1 and isinstance(actions[0], exp.FallbackAction):
            return f"ALTER {expression.args.get('kind')} {self.sql(expression, 'this')}, FALLBACK"
        return super().alter_sql(expression)

    def splbody_sql(self, expression: exp.SplBody) -> str:
        body = self.expressions(expression, sep="; ", flat=True)
        return f"{body};" if body else ""

    def beginend_sql(self, expression: exp.BeginEnd) -> str:
        body = self.expressions(expression, sep="; ", flat=True)
        body = f" {body};" if body else ""
        return f"BEGIN{body} END"

    def fallbackaction_sql(self, expression: exp.FallbackAction) -> str:
        return ", FALLBACK"

    def postschemafallbackproperty_sql(self, expression: exp.PostSchemaFallbackProperty) -> str:
        no = "NO " if expression.args.get("no") else ""
        protection = " PROTECTION" if expression.args.get("protection") else ""
        return f"{no}FALLBACK{protection}"

    def deterministicproperty_sql(self, expression: exp.DeterministicProperty) -> str:
        return "DETERMINISTIC"

    def teradataresultsetsproperty_sql(self, expression: exp.TeradataResultSetsProperty) -> str:
        return f"DYNAMIC RESULT SETS {self.sql(expression, 'this')}"

    def splif_sql(self, expression: exp.SplIf) -> str:
        then_body = self.expressions(expression, sep="; ", flat=True)
        else_sql = ""
        if expression.expression:
            else_sql = f" ELSE {self.sql(expression, 'expression')}"
        return f"IF {self.sql(expression, 'this')} THEN {then_body}{else_sql} END IF"

    def splwhile_sql(self, expression: exp.SplWhile) -> str:
        body = self.expressions(expression, sep="; ", flat=True)
        return f"WHILE {self.sql(expression, 'this')} DO {body} END WHILE"

    def splloop_sql(self, expression: exp.SplLoop) -> str:
        label = self.sql(expression, "this")
        label_prefix = f"{label}: " if label else ""
        body = self.expressions(expression, sep="; ", flat=True)
        label_suffix = f" {label}" if label else ""
        return f"{label_prefix}LOOP {body} END LOOP{label_suffix}"

    def splrepeat_sql(self, expression: exp.SplRepeat) -> str:
        body = self.expressions(expression, sep="; ", flat=True)
        return f"REPEAT {body} UNTIL {self.sql(expression, 'this')} END REPEAT"

    def splfor_sql(self, expression: exp.SplFor) -> str:
        body = self.expressions(expression, sep="; ", flat=True)
        target_expr = expression.expression
        if isinstance(target_expr, exp.Tuple) and len(target_expr.expressions) == 2:
            low, high = target_expr.expressions
            target = f"{self.sql(low)} .. {self.sql(high)}"
        else:
            target = self.sql(target_expr)
        return f"FOR {self.sql(expression, 'this')} IN {target} DO {body} END FOR"

    def splleave_sql(self, expression: exp.SplLeave) -> str:
        target = self.sql(expression, "this")
        return f"LEAVE {target}" if target else "LEAVE"

    def splset_sql(self, expression: exp.SplSet) -> str:
        return f"SET {self.sql(expression, 'this')} = {self.sql(expression, 'expression')}"

    def anonymous_sql(self, expression: exp.Anonymous) -> str:
        name = (expression.name or "").upper()
        if name == "PREPARE" and len(expression.expressions) == 2:
            return (
                f"PREPARE {self.sql(expression.expressions[0])} "
                f"FROM {self.sql(expression.expressions[1])}"
            )
        if name == "GET DIAGNOSTICS":
            exprs = list(expression.expressions)
            idx = 0
            prefix = ""
            if (
                idx < len(exprs)
                and isinstance(exprs[idx], exp.Var)
                and exprs[idx].name.upper() == "EXCEPTION"
            ):
                prefix = f"EXCEPTION {self.sql(exprs[idx + 1])} "
                idx += 2
            assignments = " ".join(self.sql(exprs[i]) for i in range(idx, len(exprs)))
            return f"GET DIAGNOSTICS {prefix}{assignments}".strip()
        return super().anonymous_sql(expression)

    def spldeclare_sql(self, expression: exp.SplDeclare) -> str:
        kind = expression.text("kind")
        if kind in ("EXIT HANDLER", "CONTINUE HANDLER"):
            body = expression.expression
            if isinstance(body, (exp.SplBody, exp.BeginEnd)):
                body_sql = self.sql(body)
                if isinstance(body, exp.SplBody):
                    inner = self.expressions(body, sep="; ", flat=True)
                    body_sql = f"BEGIN {inner}; END" if inner else "BEGIN END"
            else:
                body_sql = self.sql(body)
            return f"DECLARE {kind} FOR {self.sql(expression, 'this')} {body_sql}"
        if kind == "CURSOR":
            options = self.expressions(expression, key="expressions", flat=True, sep=" ")
            options = f" {options}" if options else ""
            return (
                f"DECLARE {self.sql(expression, 'this')} CURSOR{options} FOR {self.sql(expression, 'expression')}"
            )
        default = self.expressions(expression, flat=True)
        default = f" DEFAULT {default}" if default else ""
        return f"DECLARE {self.sql(expression, 'this')} {self.sql(expression, 'expression')}{default}"

    def splopen_sql(self, expression: exp.SplOpen) -> str:
        return f"OPEN {self.sql(expression, 'this')}"

    def splfetch_sql(self, expression: exp.SplFetch) -> str:
        variables = self.expressions(expression, flat=True)
        return f"FETCH {self.sql(expression, 'this')} INTO {variables}"

    def splclose_sql(self, expression: exp.SplClose) -> str:
        return f"CLOSE {self.sql(expression, 'this')}"

    def splsignal_sql(self, expression: exp.SplSignal) -> str:
        message = self.sql(expression, "expression")
        message = f" SET MESSAGE_TEXT = {message}" if message else ""
        return f"SIGNAL SQLSTATE {self.sql(expression, 'this')}{message}"

    def wherecurrentof_sql(self, expression: exp.WhereCurrentOf) -> str:
        return f"CURRENT OF {self.sql(expression, 'this')}"

    def executeimmediate_sql(self, expression: exp.ExecuteImmediate) -> str:
        return f"EXECUTE IMMEDIATE {self.sql(expression, 'this')}"

    def teradatasetsession_sql(self, expression: exp.TeradataSetSession) -> str:
        parts = expression.expressions
        session_sql = " ".join(self.sql(part) for part in parts) if parts else ""
        return f"SESSION CHARACTERISTICS AS TRANSACTION {session_sql}".rstrip()

    def checksumproperty_sql(self, expression: exp.ChecksumProperty) -> str:
        on = expression.args.get("on")
        if isinstance(on, exp.Var):
            return f"CHECKSUM={on.name}"
        return super().checksumproperty_sql(expression)

    def triggerreferencing_sql(self, expression: exp.TriggerReferencing) -> str:
        parts = []

        if old_alias := expression.args.get("old"):
            kind = expression.text("old_kind") or "TABLE"
            parts.append(f"OLD {kind} AS {self.sql(old_alias)}")

        if new_alias := expression.args.get("new"):
            kind = expression.text("new_kind") or "TABLE"
            parts.append(f"NEW {kind} AS {self.sql(new_alias)}")

        return f"REFERENCING {' '.join(parts)}"

    def triggerexecute_sql(self, expression: exp.TriggerExecute) -> str:
        this = expression.this
        if isinstance(this, exp.Block):
            body = self.expressions(this, sep="; ", flat=True)
            return f"({body};)" if body else "()"
        return f"EXECUTE FUNCTION {self.sql(expression, 'this')}"

    def where_sql(self, expression: exp.Where) -> str:
        this = expression.this
        if isinstance(this, exp.WhereCurrentOf):
            return f" WHERE {self.sql(this)}"
        return super().where_sql(expression)

    def alias_sql(self, expression: exp.Alias) -> str:
        alias = expression.args.get("alias")
        if alias and isinstance(expression.this, (exp.BeginEnd, exp.SplBody)):
            alias_sql = self.sql(alias)
            return f"{alias_sql}: {self.sql(expression, 'this')} {alias_sql}"
        return super().alias_sql(expression)

    def columndef_sql(self, expression: exp.ColumnDef) -> str:
        param_constraint = expression.find(exp.InOutColumnConstraint)
        if param_constraint:
            mode_sql = self.sql(param_constraint)
            param_constraint.pop()
            return f"{mode_sql} {super().columndef_sql(expression)}"

        kind = expression.args.get("kind")
        if isinstance(kind, exp.Tuple):
            name = self.sql(expression, "this")
            type_sql = self._teradata_cast_type_sql(kind)
            constraints = self.expressions(expression, key="constraints", sep=" ")
            constraints = f" {constraints}" if constraints else ""
            return f"{name} {type_sql}{constraints}"
        sql = super().columndef_sql(expression)
        kind_text = expression.text("kind")
        if kind_text:
            return f"{kind_text} {sql}"
        return sql

    def renamecolumn_sql(self, expression: exp.RenameColumn) -> str:
        exists = " IF EXISTS" if expression.args.get("exists") else ""
        return (
            f"RENAME{exists} {self.sql(expression, 'this')} TO {self.sql(expression, 'to')}"
        )

    def diagnosticstatement_sql(self, expression: exp.DiagnosticStatement) -> str:
        rest = self.expressions(expression, flat=True, sep=" ")
        rest = f" {rest}" if rest else ""
        return f"{expression.text('this')}{rest}"
