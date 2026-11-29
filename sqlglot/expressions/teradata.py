from __future__ import annotations

from sqlglot.expressions.constraints import ColumnConstraintKind
from sqlglot.expressions.core import Expression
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
    arg_types = {"this": True, "expression": True, "kind": True}


class GroupByTime(Expression):
    arg_types = {"this": True}


class ReportWith(Expression):
    arg_types = {"this": True, "expressions": False}


class AbortStatement(Expression):
    arg_types = {"this": False, "where": False}


class UsingModifier(Expression):
    arg_types = {"this": True, "expressions": True}


class GiveStatement(Expression):
    arg_types = {"this": True, "expression": True}


class ModifyStatement(Expression):
    arg_types = {"this": True, "kind": True, "expressions": False, "prefix": False}


class CollectStatistics(Expression):
    arg_types = {"this": False, "kind": False, "expression": False, "on": False, "leading": False}


class HelpStatement(Expression):
    arg_types = {"this": True, "expression": False, "from_": False}


class ExplainStatement(Expression):
    arg_types = {"this": True, "format": False}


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
    arg_types = {"this": True}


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


class DeterministicProperty(Property):
    arg_types = {}
