from __future__ import annotations

from sqlglot.expressions.constraints import ColumnConstraintKind
from sqlglot.expressions.core import Expression, Func
from sqlglot.expressions.properties import Property


class PeriodBound(Expression):
    arg_types = {"this": True, "expression": True}


class NormalizeClause(Expression):
    arg_types = {"this": False}


class TemporalQuery(Expression):
    arg_types = {"this": True, "expressions": False, "expression": False, "as_of": False}


class TemporalTable(Expression):
    arg_types = {"this": True, "kind": True, "expression": True}


class Expand(Expression):
    arg_types = {"this": True, "expression": True, "alias": False, "by": False, "anchor": False}


class PeriodPredicate(Expression):
    arg_types = {"this": True, "expression": True, "kind": True}


class CaseN(Expression):
    arg_types = {"expressions": True, "no_case": False, "unknown": False}


class ColumnPhrase(Expression):
    arg_types = {"this": False, "expression": True, "kind": True}


class TeradataOutputModifier(Expression):
    arg_types = {"this": True, "expressions": True}


class TeradataLiteralSuffix(Expression):
    arg_types = {"this": True, "expression": True, "kind": True}


class GroupByTime(Expression):
    arg_types = {"this": True}


class ReportWith(Expression):
    arg_types = {"this": True, "expressions": False}


class AbortStatement(Expression):
    arg_types = {"this": False, "expression": False, "where": False}


class UsingModifier(Expression):
    arg_types = {"this": True, "expressions": True}


class GiveStatement(Expression):
    arg_types = {"this": True, "expression": True}


class ModifyStatement(Expression):
    arg_types = {"this": True, "kind": True, "expressions": False, "prefix": False}


class CollectStatistics(Expression):
    arg_types = {
        "this": False,
        "kind": False,
        "expression": False,
        "on": False,
        "leading": False,
        "sample": False,
    }


class HelpStatement(Expression):
    arg_types = {"this": True, "expression": False, "from_": False}


class ExplainStatement(Expression):
    arg_types = {"this": True, "format": False, "expressions": False}


class RenameStatement(Expression):
    arg_types = {"this": True, "expression": True, "kind": False}


class CallStatement(Expression):
    arg_types = {"this": True, "expressions": False}


class ExecuteStatement(Expression):
    arg_types = {"this": True, "kind": True, "expressions": False}


class CheckpointStatement(Expression):
    arg_types = {"this": True, "expression": False}


class TeradataTransaction(Expression):
    arg_types = {"this": True}


class Bteq(Expression):
    arg_types = {"this": True, "expressions": False, "expression": False}


class TableOperator(Expression):
    arg_types = {
        "this": True,
        "expression": False,
        "using": False,
        "returns": False,
        "expressions": False,
    }


class NewJson(Expression):
    arg_types = {"this": True}


class Upsert(Expression):
    arg_types = {"this": True, "expression": True}


class LoggingErrors(Expression):
    arg_types = {"this": True, "expression": False, "expressions": False, "no_limit": False}


class QueueProperty(Property):
    arg_types = {}


class WithDefaultColumnConstraint(Expression, ColumnConstraintKind):
    arg_types = {}


class TeradataDdl(Expression):
    arg_types = {
        "this": False,
        "kind": True,
        "expressions": False,
        "expression": False,
        "replace": False,
        "bare_replace": False,
        "prefix": False,
    }


class EchoStatement(Expression):
    arg_types = {"this": True}


class DiagnosticStatement(Expression):
    arg_types = {"this": True, "expressions": False}


class SplBody(Expression):
    arg_types = {"expressions": False}


class BeginEnd(Expression):
    arg_types = {"expressions": False}


class FallbackAction(Expression):
    arg_types = {}


class PostSchemaFallbackProperty(Property):
    arg_types = {"no": False, "protection": False}


class DeterministicProperty(Property):
    arg_types = {}


class TeradataResultSetsProperty(Property):
    arg_types = {"this": True}


class SplIf(Expression):
    arg_types = {"this": True, "expressions": False, "expression": False}


class SplWhile(Expression):
    arg_types = {"this": True, "expressions": False}


class SplLoop(Expression):
    arg_types = {"this": False, "expressions": False}


class SplRepeat(Expression):
    arg_types = {"expressions": False, "this": True}


class SplLeave(Expression):
    arg_types = {"this": False}


class SplSet(Expression):
    arg_types = {"this": True, "expression": True}


class SplDeclare(Expression):
    arg_types = {"this": True, "kind": False, "expression": False, "expressions": False}


class SplOpen(Expression):
    arg_types = {"this": True}


class SplFetch(Expression):
    arg_types = {"this": True, "expressions": False}


class SplClose(Expression):
    arg_types = {"this": True}


class SplSignal(Expression):
    arg_types = {"this": True, "expression": False}


class WhereCurrentOf(Expression):
    arg_types = {"this": True}


class ExecuteImmediate(Expression):
    arg_types = {"this": True}


class SplFor(Expression):
    arg_types = {"this": True, "expression": False, "expressions": False}


class TeradataSetSession(Expression):
    arg_types = {"expressions": True}


class Nvp(Expression, Func):
    is_var_len_args = True
    arg_types = {"this": True, "expressions": True}
    _sql_names = ["NVP"]


class HashRow(Expression, Func):
    arg_types = {"this": True}
    _sql_names = ["HASHROW"]


class OReplace(Expression, Func):
    is_var_len_args = True
    arg_types = {"this": True, "expressions": True}
    _sql_names = ["OREPLACE"]


class TdDayOfWeek(Expression, Func):
    arg_types = {"this": True}
    _sql_names = ["TD_DAY_OF_WEEK"]


class PIntersect(Expression, Func):
    arg_types = {"this": True, "expression": True}
    _sql_names = ["P_INTERSECT"]


class NoFinalProperty(Property):
    arg_types = {}
