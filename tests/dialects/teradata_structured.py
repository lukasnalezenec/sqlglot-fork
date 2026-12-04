from sqlglot import parse_one
from sqlglot.expressions import Command, Expression


class TeradataStructuredTestsMixin:
    dialect = "teradata"

    def parse_teradata(self, sql, **kwargs) -> Expression:
        return parse_one(sql, read=self.dialect, **kwargs)

    def assert_structured_ast(self, expression: Expression) -> None:
        self.assertNotIsInstance(expression, Command)
        self.assertIsNone(expression.find(Command))

    def assert_roundtrip(self, sql: str, expression: Expression | None = None) -> Expression:
        expression = expression or self.parse_teradata(sql)
        generated = expression.sql(dialect=self.dialect)
        roundtripped = self.parse_teradata(generated)
        self.assert_structured_ast(roundtripped)
        self.assertEqual(generated, roundtripped.sql(dialect=self.dialect))
        return roundtripped