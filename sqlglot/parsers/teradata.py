from __future__ import annotations

import typing as t

from sqlglot import exp, parser
from sqlglot.helper import seq_get
from sqlglot.tokens import TokenType
from sqlglot.trie import new_trie


class TeradataParser(parser.Parser):
    TABLESAMPLE_CSV = True
    VALUES_FOLLOWED_BY_PAREN = False

    TABLE_ALIAS_TOKENS = parser.Parser.TABLE_ALIAS_TOKENS | {
        TokenType.ANTI,
        TokenType.SEMI,
    }

    CHARSET_TRANSLATORS = {
        "GRAPHIC_TO_KANJISJIS",
        "GRAPHIC_TO_LATIN",
        "GRAPHIC_TO_UNICODE",
        "GRAPHIC_TO_UNICODE_PadSpace",
        "KANJI1_KanjiEBCDIC_TO_UNICODE",
        "KANJI1_KanjiEUC_TO_UNICODE",
        "KANJI1_KANJISJIS_TO_UNICODE",
        "KANJI1_SBC_TO_UNICODE",
        "KANJISJIS_TO_GRAPHIC",
        "KANJISJIS_TO_LATIN",
        "KANJISJIS_TO_UNICODE",
        "LATIN_TO_GRAPHIC",
        "LATIN_TO_KANJISJIS",
        "LATIN_TO_UNICODE",
        "LOCALE_TO_UNICODE",
        "UNICODE_TO_GRAPHIC",
        "UNICODE_TO_GRAPHIC_PadGraphic",
        "UNICODE_TO_GRAPHIC_VarGraphic",
        "UNICODE_TO_KANJI1_KanjiEBCDIC",
        "UNICODE_TO_KANJI1_KanjiEUC",
        "UNICODE_TO_KANJI1_KANJISJIS",
        "UNICODE_TO_KANJI1_SBC",
        "UNICODE_TO_KANJISJIS",
        "UNICODE_TO_LATIN",
        "UNICODE_TO_LOCALE",
        "UNICODE_TO_UNICODE_FoldSpace",
        "UNICODE_TO_UNICODE_Fullwidth",
        "UNICODE_TO_UNICODE_Halfwidth",
        "UNICODE_TO_UNICODE_NFC",
        "UNICODE_TO_UNICODE_NFD",
        "UNICODE_TO_UNICODE_NFKC",
        "UNICODE_TO_UNICODE_NFKD",
    }

    FUNC_TOKENS = parser.Parser.FUNC_TOKENS - {TokenType.REPLACE}

    # https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/Temporal-Table-Support/SQL-Data-Definition-Language-Temporal-Forms/CREATE-TABLE/CREATE-TABLE-AS-Temporal-Forms/CREATE-TABLE/CREATE-TABLE-AS-Syntax-Elements-Temporal-Form
    TEMPORAL_QUALIFIERS = {"CURRENT", "SEQUENCED", "NONSEQUENCED"}
    TEMPORAL_DIMENSIONS = {"VALIDTIME", "TRANSACTIONTIME"}
    TEMPORAL_STARTS = TEMPORAL_QUALIFIERS | TEMPORAL_DIMENSIONS

    CONSTRAINT_PARSERS = {
        **parser.Parser.CONSTRAINT_PARSERS,
        "PERIOD": lambda self: self._parse_derived_period(),
    }

    STATEMENT_PARSERS = {
        **parser.Parser.STATEMENT_PARSERS,
        TokenType.DATABASE: lambda self: self.expression(
            exp.Use(this=self._parse_table(schema=False))
        ),
        TokenType.REPLACE: lambda self: self._parse_create(),
        TokenType.LOCK: lambda self: self._parse_locking_statement(),
    }

    def _parse_locking_statement(self) -> exp.LockingStatement:
        # Reuse exp.LockingProperty parsing for the lock kind, type etc
        locking_property = self._parse_locking()
        wrapped_query = self._parse_select()

        if not wrapped_query:
            self.raise_error("Expected SELECT statement after LOCKING clause")

        return self.expression(
            exp.LockingStatement(this=locking_property, expression=wrapped_query)
        )

    SET_PARSERS = {
        **parser.Parser.SET_PARSERS,
        "QUERY_BAND": lambda self: self._parse_query_band(),
    }

    SET_TRIE = new_trie(key.split(" ") for key in SET_PARSERS)

    FUNCTION_PARSERS = {
        **parser.Parser.FUNCTION_PARSERS,
        # https://docs.teradata.com/r/SQL-Functions-Operators-Exprs-and-Predicates/June-2017/Data-Type-Conversions/TRYCAST
        "TRYCAST": parser.Parser.FUNCTION_PARSERS["TRY_CAST"],
        "RANGE_N": lambda self: self._parse_rangen(),
        "TRANSLATE": lambda self: self._parse_translate(),
    }

    FUNCTIONS = {
        **parser.Parser.FUNCTIONS,
        "CARDINALITY": exp.ArraySize.from_arg_list,
        "RANDOM": lambda args: exp.Rand(lower=seq_get(args, 0), upper=seq_get(args, 1)),
    }

    EXPONENT = {
        TokenType.DSTAR: exp.Pow,
    }

    def _parse_translate(self) -> exp.TranslateCharacters:
        this = self._parse_assignment()
        self._match(TokenType.USING)
        self._match_texts(self.CHARSET_TRANSLATORS)

        return self.expression(
            exp.TranslateCharacters(
                this=this,
                expression=self._prev.text.upper(),
                with_error=self._match_text_seq("WITH", "ERROR"),
            )
        )

    # FROM before SET in Teradata UPDATE syntax
    # https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/Teradata-VantageTM-SQL-Data-Manipulation-Language-17.20/Statement-Syntax/UPDATE/UPDATE-Syntax-Basic-Form-FROM-Clause
    def _parse_update(self) -> exp.Update:
        return self.expression(
            exp.Update(
                this=self._parse_table(alias_tokens=self.UPDATE_ALIAS_TOKENS),
                from_=self._parse_from(joins=True),
                expressions=self._match(TokenType.SET) and self._parse_csv(self._parse_equality),
                where=self._parse_where(),
            )
        )

    def _parse_rangen(self):
        this = self._parse_id_var()
        self._match(TokenType.BETWEEN)

        expressions = self._parse_csv(self._parse_assignment)
        each = self._match_text_seq("EACH") and self._parse_assignment()

        return self.expression(exp.RangeN(this=this, expressions=expressions, each=each))

    def _parse_query_band(self) -> exp.QueryBand:
        # Parse: SET QUERY_BAND = 'key=value;key2=value2;' FOR SESSION|TRANSACTION
        # Also supports: SET QUERY_BAND = 'key=value;' UPDATE FOR SESSION|TRANSACTION
        # Also supports: SET QUERY_BAND = NONE FOR SESSION|TRANSACTION
        self._match(TokenType.EQ)

        # Handle both string literals and NONE keyword
        if self._match_text_seq("NONE"):
            query_band_string: exp.Expr | None = exp.Var(this="NONE")
        else:
            query_band_string = self._parse_string()

        update = self._match_text_seq("UPDATE")
        self._match_text_seq("FOR")

        # Handle scope - can be SESSION, TRANSACTION, VOLATILE, or SESSION VOLATILE
        if self._match_text_seq("SESSION", "VOLATILE"):
            scope = "SESSION VOLATILE"
        elif self._match_texts(("SESSION", "TRANSACTION")):
            scope = self._prev.text.upper()
        else:
            scope = None

        return self.expression(exp.QueryBand(this=query_band_string, scope=scope, update=update))

    def _parse_index_params(self) -> exp.IndexParameters:
        this = super()._parse_index_params()

        if this.args.get("on"):
            this.set("on", None)
            self._retreat(self._index - 2)
        return this

    def _parse_function(
        self,
        functions: dict[str, t.Callable] | None = None,
        anonymous: bool = False,
        optional_parens: bool = True,
        any_token: bool = False,
    ) -> exp.Expr | None:
        # Teradata uses a `(FORMAT <format_string>)` clause after column references to
        # override the output format. When we see this pattern we do not
        # parse it as a function call.  The syntax is documented at
        # https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/SQL-Data-Types-and-Literals/Data-Type-Formats-and-Format-Phrases/FORMAT
        if (
            self._next
            and self._next.token_type == TokenType.L_PAREN
            and self._index + 2 < len(self._tokens)
            and self._tokens[self._index + 2].token_type == TokenType.FORMAT
        ):
            return None

        return super()._parse_function(
            functions=functions,
            anonymous=anonymous,
            optional_parens=optional_parens,
            any_token=any_token,
        )

    def _parse_column_constraint(self) -> exp.Expr | None:
        constraint = super()._parse_column_constraint()
        if constraint:
            return constraint

        # [AS] VALIDTIME | [AS] TRANSACTIONTIME after the column attributes.
        dimension = self._parse_temporal_dimension()
        if not dimension:
            return None

        return self.expression(
            exp.ColumnConstraint(kind=exp.TemporalColumnConstraint(this=dimension))
        )

    def _parse_unnamed_constraint(
        self, constraints: t.Collection[str] | None = None
    ) -> exp.Expr | None:
        temporal = self._parse_temporal_table_constraint()
        if temporal:
            return temporal
        return super()._parse_unnamed_constraint(constraints)

    def _parse_alter_table_add(self) -> list[exp.Expr]:
        # ALTER falls back to Command unless the action consumes every token.
        # Temporal keys and PERIOD FOR are not in ADD_CONSTRAINT_TOKENS.
        if self._curr and (
            self._curr.text.upper() in self.TEMPORAL_STARTS
            or self._match_text_seq("PERIOD", "FOR", advance=False)
        ):
            return [
                self.expression(
                    exp.AddConstraint(expressions=self._parse_csv(self._parse_constraint))
                )
            ]

        return super()._parse_alter_table_add()

    def _parse_field_def(self) -> exp.Expr | None:
        # UNIQUE (col WITHOUT OVERLAPS). WITHOUT is not a type name here.
        following = self._index + 2
        if (
            self._next
            and self._next.text.upper() == "WITHOUT"
            and following < len(self._tokens)
            and self._tokens[following].text.upper() == "OVERLAPS"
        ):
            return self._parse_without_overlaps(self._parse_id_var())

        return self._parse_without_overlaps(super()._parse_field_def())

    def _parse_primary_key_part(self) -> exp.Expr | None:
        return self._parse_without_overlaps(super()._parse_primary_key_part())

    def _parse_without_overlaps(self, this: exp.Expr | None) -> exp.Expr | None:
        if this and self._match_text_seq("WITHOUT", "OVERLAPS"):
            return self.expression(exp.WithoutOverlaps(this=this))
        return this

    def _parse_temporal_dimension(self) -> str | None:
        if not self._curr:
            return None

        index = self._index
        self._match(TokenType.ALIAS)
        if self._curr and self._match_texts(self.TEMPORAL_DIMENSIONS):
            return self._prev.text.upper()

        self._retreat(index)
        return None

    def _parse_derived_period(self) -> exp.Expr | None:
        # PERIOD has already been consumed. Callers retreat when this returns None.
        if not self._match(TokenType.FOR):
            return None

        name = self._parse_id_var()
        columns = self._parse_wrapped_csv(self._parse_id_var)
        if not name or len(columns) != 2 or not columns[0] or not columns[1]:
            self.raise_error("Expected PERIOD FOR name (start_column, end_column)")
            return None

        return self.expression(
            exp.DerivedPeriod(
                this=name,
                expression=columns[0],
                end=columns[1],
                kind=self._parse_temporal_dimension(),
            )
        )

    def _parse_temporal_qualifier(self) -> exp.TemporalQualifier | None:
        if not self._curr:
            return None

        index = self._index
        kind = None
        if self._match_texts(self.TEMPORAL_QUALIFIERS):
            kind = self._prev.text.upper()
        if self._curr and self._match_texts(self.TEMPORAL_DIMENSIONS):
            return self.expression(exp.TemporalQualifier(this=self._prev.text.upper(), kind=kind))

        self._retreat(index)
        return None

    def _parse_temporal_constraint_body(self) -> exp.Expr | None:
        if not self._curr:
            return None
        if self._match(TokenType.PRIMARY_KEY):
            return self._parse_primary_key()
        if self._match(TokenType.UNIQUE):
            return self._parse_unique()
        if self._match(TokenType.FOREIGN_KEY):
            return self._parse_foreign_key()
        return None

    def _parse_temporal_table_constraint(self) -> exp.Expr | None:
        if not self._curr or self._curr.text.upper() not in self.TEMPORAL_STARTS:
            return None

        index = self._index
        qualifier = self._parse_temporal_qualifier()
        if not qualifier:
            return None

        qualifiers = [qualifier]
        if self._match(TokenType.AND):
            second = self._parse_temporal_qualifier()
            if second:
                qualifiers.append(second)
            else:
                self._retreat(self._index - 1)

        body = self._parse_temporal_constraint_body()
        if not body:
            self._retreat(index)
            return None

        return self.expression(exp.TemporalConstraint(this=body, expressions=qualifiers))

    def _parse_column_ops(self, this: exp.Expr | None) -> exp.Expr | None:
        this = super()._parse_column_ops(this)

        if self._match_pair(TokenType.L_PAREN, TokenType.FORMAT):
            # `(FORMAT <format_string>)` after a column specifies a Teradata format override.
            # See https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/SQL-Data-Types-and-Literals/Data-Type-Formats-and-Format-Phrases/FORMAT
            fmt_string = self._parse_string()
            self._match_r_paren()

            this = self.expression(exp.FormatPhrase(this=this, format=fmt_string))

        return this
