from sqlglot import parse_one
from sqlglot.expressions import Command, Expression


class TeradataStructuredTestsMixin:
    dialect = "teradata"

    def parse_teradata(self, sql, **kwargs) -> Expression:
        return parse_one(sql, read=self.dialect, **kwargs)

    def assert_structured_ast(self, expression: Expression) -> None:
        self.assertNotIsInstance(expression, Command)
        self.assertIsNone(expression.find(Command))