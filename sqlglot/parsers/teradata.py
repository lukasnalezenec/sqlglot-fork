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

    PROPERTY_PARSERS = {
        **parser.Parser.PROPERTY_PARSERS,
        "DETERMINISTIC": lambda self: self.expression(exp.DeterministicProperty()),
        "QUEUE": lambda self: self.expression(exp.QueueProperty()),
    }

    FUNCTION_PARSERS = {
        **parser.Parser.FUNCTION_PARSERS,
        "TRYCAST": parser.Parser.FUNCTION_PARSERS["TRY_CAST"],
        "RANGE_N": lambda self: self._parse_rangen(),
        "TRANSLATE": lambda self: self._parse_translate(),
        "CASE_N": lambda self: self._parse_case_n(),
    }

    PERIOD_PREDICATES = {
        "CONTAINS",
        "MEETS",
        "PRECEDES",
        "SUCCEEDS",
        "EQUALS",
        "IMMEDIATELY PRECEDES",
        "IMMEDIATELY SUCCEEDS",
    }

    TABLE_OPERATORS = {
        "READ_NOS",
        "WRITE_NOS",
        "TD_UNPIVOT",
        "STRTOK_SPLIT_TO_TABLE",
        "REGEXP_SPLIT_TO_TABLE",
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
        locking_property = self._parse_locking()
        if self._match_text_seq("NOWAIT"):
            locking_property.set("nowait", True)

        statement = self._parse_statement()
        if not statement:
            self.raise_error("Expected a statement after LOCKING clause")

        return self.expression(exp.LockingStatement(this=locking_property, expression=statement))

    SET_PARSERS = {
        **parser.Parser.SET_PARSERS,
        "QUERY_BAND": lambda self: self._parse_query_band(),
    }

    SET_TRIE = new_trie(key.split(" ") for key in SET_PARSERS)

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
    def _parse_update(self) -> exp.Expr:
        this = self._parse_table(alias_tokens=self.UPDATE_ALIAS_TOKENS)
        from_ = None
        if self._match(TokenType.FROM):
            from_ = self.expression(
                exp.From(this=self._parse_table(joins=True, alias_tokens=self.UPDATE_ALIAS_TOKENS))
            )

        update: exp.Expr = self.expression(
            exp.Update(
                this=this,
                from_=from_,
                expressions=self._match(TokenType.SET) and self._parse_csv(self._parse_equality),
                where=self._parse_where(),
            )
        )
        if self._match_text_seq("ELSE") and self._match(TokenType.INSERT):
            return self.expression(exp.Upsert(this=update, expression=self._parse_insert()))

        return update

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
        if self._match_text_seq("WITH", "DEFAULT"):
            return self.expression(exp.ColumnConstraint(kind=exp.WithDefaultColumnConstraint()))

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

    def _parse_table_alias(
        self, alias_tokens: t.Collection[TokenType] | None = None
    ) -> exp.TableAlias | None:
        if self._curr and self._next:
            name = self._curr.text.upper()
            nxt = self._next.text.upper()
            if name in self.TEMPORAL_DIMENSIONS and nxt == "AS":
                return None
            if name == "EXPAND" and nxt == "ON":
                return None
            if name == "LOGGING" and nxt == "ERRORS":
                return None
            if name == "ORDER" and nxt == "BY":
                return None
            if name == "TO":
                return None
        return super()._parse_table_alias(alias_tokens)

    def _parse_function(
        self,
        functions: dict[str, t.Callable] | None = None,
        anonymous: bool = False,
        optional_parens: bool = True,
        any_token: bool = False,
    ) -> exp.Expr | None:
        if (
            self._curr
            and self._next
            and self._next.token_type == TokenType.L_PAREN
            and self._index + 2 < len(self._tokens)
            and self._tokens[self._index + 2].text.upper() in ("NAMED", "TITLE", "FORMAT")
        ):
            this = self._parse_id_var()
            self._advance()
            kind = self._curr.text.upper()
            self._advance()
            if kind == "FORMAT":
                phrase = self._parse_string()
                self._match_r_paren()
                return self.expression(exp.FormatPhrase(this=this, format=phrase))
            phrase = self._parse_string() or self._parse_id_var(any_token=True)
            self._match_r_paren()
            return self.expression(exp.ColumnPhrase(this=this, expression=phrase, kind=kind))

        return super()._parse_function(
            functions=functions,
            anonymous=anonymous,
            optional_parens=optional_parens,
            any_token=any_token,
        )

    def _parse_atom(self) -> exp.Expr | None:
        if self._match_text_seq("NEW", "JSON"):
            return self.expression(exp.NewJson(this=self._parse_wrapped(self._parse_expression)))
        return super()._parse_atom()

    def _parse_column_ops(self, this: exp.Expr | None) -> exp.Expr | None:
        if self._curr and self._curr.token_type == TokenType.L_PAREN and self._next:
            kind = self._next.text.upper()
            if kind == "FORMAT":
                self._advance(2)
                fmt_string = self._parse_string()
                self._match_r_paren()
                return self.expression(exp.FormatPhrase(this=this, format=fmt_string))
            if kind in ("NAMED", "TITLE"):
                self._advance(2)
                phrase = self._parse_string() or self._parse_id_var(any_token=True)
                self._match_r_paren()
                return self.expression(exp.ColumnPhrase(this=this, expression=phrase, kind=kind))

        this = super()._parse_column_ops(this)

        if self._match_pair(TokenType.L_PAREN, TokenType.FORMAT):
            # `(FORMAT <format_string>)` after a column specifies a Teradata format override.
            # See https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/SQL-Data-Types-and-Literals/Data-Type-Formats-and-Format-Phrases/FORMAT
            fmt_string = self._parse_string()
            self._match_r_paren()

            this = self.expression(exp.FormatPhrase(this=this, format=fmt_string))

        if self._match(TokenType.L_PAREN, advance=False) and self._next:
            kind = self._next.text.upper()
            if kind in ("NAMED", "TITLE"):
                self._advance(2)
                phrase = self._parse_string() or self._parse_id_var()
                self._match_r_paren()
                this = self.expression(exp.ColumnPhrase(this=this, expression=phrase, kind=kind))

        return this

    def _parse(
        self,
        parse_method: t.Callable[[parser.Parser], exp.Expr | None],
        raw_tokens: list,
        sql: str | None = None,
    ) -> list[exp.Expr | None]:
        self.reset()
        self.sql = sql or ""
        total = len(raw_tokens)
        chunks: list[list] = [[]]
        paren_depth = 0
        begin_depth = 0

        for i, token in enumerate(raw_tokens):
            if token.token_type == TokenType.L_PAREN:
                paren_depth += 1
            elif token.token_type == TokenType.R_PAREN:
                paren_depth = max(paren_depth - 1, 0)
            elif token.token_type == TokenType.BEGIN:
                nxt = raw_tokens[i + 1] if i + 1 < total else None
                if not nxt or nxt.text.upper() != "TRANSACTION":
                    begin_depth += 1
            elif token.token_type == TokenType.END and begin_depth and token.text.upper() == "END":
                begin_depth -= 1

            if token.token_type == TokenType.SEMICOLON and paren_depth == 0 and begin_depth == 0:
                if token.comments:
                    chunks.append([token])
                if i < total - 1:
                    chunks.append([])
            else:
                chunks[-1].append(token)

        self._chunks = chunks
        return self._parse_batch_statements(parse_method=parse_method, sep_first_statement=False)

    def _parse_statement(self) -> exp.Expr | None:
        if not self._curr:
            return super()._parse_statement()

        token_type = self._curr.token_type
        text = self._curr.text.upper()

        if token_type == TokenType.DOT or (
            token_type == TokenType.EQ
            and (not self._next or self._next.token_type != TokenType.DOT)
        ):
            if (
                token_type == TokenType.DOT
                or not self._prev
                or self._prev.token_type in (TokenType.SEMICOLON,)
            ):
                return self._parse_bteq()

        if text in ("BT", "ET") and (
            not self._next or self._next.token_type == TokenType.SEMICOLON
        ):
            self._advance()
            return self.expression(exp.TeradataTransaction(this=text))

        if token_type == TokenType.END and self._next and self._next.text.upper() == "TRANSACTION":
            self._advance(2)
            return self.expression(exp.TeradataTransaction(this="END TRANSACTION"))

        if token_type in (TokenType.COMMAND, TokenType.SHOW, TokenType.RENAME, TokenType.EXECUTE):
            self._advance()
            return self._parse_command()

        if (
            token_type == TokenType.BEGIN
            and self._next
            and self._next.text.upper() != "TRANSACTION"
        ):
            self._advance()
            return self._parse_block(outer=True)

        if text in self.TEMPORAL_STARTS:
            temporal = self._parse_temporal_query()
            if temporal:
                return temporal

        starters = {
            "USING": self._parse_using_statement,
            "ABORT": self._parse_abort,
            "GIVE": self._parse_give,
            "ECHO": self._parse_echo,
            "DIAGNOSTIC": self._parse_diagnostic,
            "COLLECT": self._parse_collect,
            "HELP": self._parse_help,
            "CHECKPOINT": self._parse_checkpoint,
            "EXEC": self._parse_exec,
        }
        if text in starters and self._statement_follows(text):
            self._advance()
            return starters[text]()

        if text == "MODIFY" and self._next and self._next.text.upper() in ("USER", "DATABASE"):
            self._advance()
            return self._parse_modify()

        if text == "LOGGING" and self._next and self._next.text.upper() == "ONLINE":
            self._advance()
            return self._parse_logging()

        return super()._parse_statement()

    def _statement_follows(self, text: str) -> bool:
        nxt = self._next.text.upper() if self._next else ""
        if text == "COLLECT":
            return nxt in ("STATISTICS", "DEMOGRAPHICS", "STATS")
        if text == "HELP":
            return nxt in (
                "STATISTICS",
                "STATS",
                "COLUMN",
                "TABLE",
                "INDEX",
                "DATABASE",
                "VIEW",
                "MACRO",
                "PROCEDURE",
                "FUNCTION",
                "USER",
            )
        if text == "USING":
            return self._next is not None and self._next.token_type == TokenType.L_PAREN
        if text == "GIVE":
            return bool(self._next)
        if text == "ECHO":
            return self._next is not None and self._next.token_type == TokenType.STRING
        if text == "CHECKPOINT":
            return bool(self._next)
        if text == "EXEC":
            return bool(self._next)
        if text == "ABORT":
            return (
                not self._next
                or nxt in ("WHERE",)
                or (self._next and self._next.token_type == TokenType.STRING)
            )
        if text == "DIAGNOSTIC":
            return True
        return False

    def _parse_block(self, outer: bool = False) -> exp.Expr:
        statements: list[exp.Expr] = []
        while self._curr and not (
            self._curr.token_type == TokenType.END and self._curr.text.upper() == "END"
        ):
            if self._match_text_seq("DECLARE"):
                parts: list[exp.Expr] = []
                while self._curr and self._curr.token_type != TokenType.SEMICOLON:
                    part = self._parse_field_def() or self._parse_expression()
                    if not part:
                        break
                    parts.append(part)
                    self._match(TokenType.COMMA)
                statements.append(
                    self.expression(
                        exp.DiagnosticStatement(this="DECLARE", expressions=parts or None)
                    )
                )
            else:
                statement = self._parse_statement()
                if statement:
                    statements.append(statement)
            self._match(TokenType.SEMICOLON)

        self._match(TokenType.END)
        klass = exp.BeginEnd if outer else exp.SplBody
        return self.expression(klass(expressions=statements or None))

    def _parse_bteq(self) -> exp.Bteq:
        if self._match(TokenType.EQ):
            arg = self._parse_primary()
            return self.expression(exp.Bteq(this="=", expressions=[arg] if arg else None))

        self._match(TokenType.DOT)
        name = ""
        if self._match_text_seq("SET"):
            name = "SET "
        ident = self._parse_var(any_token=True)
        name = f"{name}{ident.name.upper()}" if ident else name.strip()

        if name == "IF":
            condition = self._parse_expression()
            self._match_text_seq("THEN")
            action = self._parse_bteq()
            return self.expression(exp.Bteq(this="IF", expression=condition, expressions=[action]))

        args: list[exp.Expr] = []
        while self._curr and self._curr.token_type not in (TokenType.SEMICOLON, TokenType.DOT):
            if self._next and self._next.token_type == TokenType.EQ:
                arg = self._parse_named_assignment()
            else:
                arg = self._parse_loose_value()
                pieces = [arg.sql(dialect=self.dialect) if arg else ""]
                while arg and self._match(TokenType.COMMA):
                    extra = self._parse_loose_value()
                    pieces.append(extra.sql(dialect=self.dialect) if extra else "")
                if len(pieces) > 1:
                    arg = exp.var(",".join(pieces))
            if not arg:
                break
            args.append(arg)

        return self.expression(exp.Bteq(this=name, expressions=args or None))

    def _parse_temporal_query(self) -> exp.Expr | None:
        index = self._index
        qualifiers: list[exp.Expr] = []
        while self._curr and self._curr.text.upper() in self.TEMPORAL_STARTS:
            qualifier = self._parse_temporal_qualifier()
            if not qualifier and self._match_texts(self.TEMPORAL_DIMENSIONS):
                qualifier = self.expression(exp.TemporalQualifier(this=self._prev.text.upper()))
            if not qualifier:
                break
            qualifiers.append(qualifier)
            if not self._match(TokenType.AND):
                break

        if not qualifiers:
            self._retreat(index)
            return None

        as_of = None
        period = None
        if self._match_text_seq("AS", "OF"):
            as_of = self._parse_expression()
        elif self._match_text_seq("PERIOD"):
            period = self._parse_wrapped(self._parse_expression)

        if not self._curr or self._curr.token_type != TokenType.SELECT:
            self._retreat(index)
            return None

        return self.expression(
            exp.TemporalQuery(
                this=self._parse_select(),
                expressions=qualifiers,
                expression=period,
                as_of=as_of,
            )
        )

    def _parse_using_statement(self) -> exp.UsingModifier:
        params = self._parse_wrapped_csv(self._parse_field_def)
        return self.expression(exp.UsingModifier(this=self._parse_statement(), expressions=params))

    def _parse_abort(self) -> exp.AbortStatement:
        message = self._parse_string() if self._match(TokenType.STRING, advance=False) else None
        return self.expression(exp.AbortStatement(this=message, where=self._parse_where()))

    def _parse_give(self) -> exp.GiveStatement:
        this = self._parse_table_parts(schema=False)
        self._match_text_seq("TO")
        return self.expression(
            exp.GiveStatement(this=this, expression=self._parse_table_parts(schema=False))
        )

    def _parse_echo(self) -> exp.EchoStatement:
        return self.expression(exp.EchoStatement(this=self._parse_string()))

    def _parse_diagnostic(self) -> exp.DiagnosticStatement:
        return self.expression(
            exp.DiagnosticStatement(this="DIAGNOSTIC", expressions=self._parse_option_list())
        )

    def _parse_logging(self) -> exp.DiagnosticStatement:
        self._match_text_seq("ONLINE", "ARCHIVE")
        return self.expression(
            exp.DiagnosticStatement(
                this="LOGGING ONLINE ARCHIVE", expressions=self._parse_option_list()
            )
        )

    def _parse_named_assignment(self) -> exp.Expr | None:
        key = self._parse_id_var(any_token=True)
        if not key or not self._match(TokenType.EQ):
            return key
        value = self._parse_loose_value()
        return self.expression(exp.EQ(this=key, expression=value)) if value else key

    def _parse_loose_value(self) -> exp.Expr | None:
        if not self._curr or self._curr.token_type in (TokenType.COMMA, TokenType.SEMICOLON):
            return None
        if self._match(TokenType.STRING, advance=False):
            return self._parse_string()
        if self._match(TokenType.NUMBER, advance=False):
            return self._parse_number()
        text = self._curr.text
        self._advance()
        while self._curr and self._curr.token_type in (
            TokenType.DOT,
            TokenType.DIV,
            TokenType.MOD,
            TokenType.SLASH,
        ):
            op = self._curr.text
            self._advance()
            if not self._curr:
                break
            text = f"{text}{op}{self._curr.text}"
            self._advance()
        return exp.var(text)

    def _parse_option_list(self) -> list[exp.Expr]:
        parts: list[exp.Expr] = []
        while self._curr and self._curr.token_type != TokenType.SEMICOLON:
            if self._next and self._next.token_type == TokenType.EQ:
                part = self._parse_named_assignment()
            else:
                part = self._parse_loose_value()
            if not part:
                break
            parts.append(part)
            self._match(TokenType.COMMA)
        return parts

    def _parse_collect(self) -> exp.CollectStatistics:
        kind = "STATISTICS"
        if self._match_texts(("STATISTICS", "STATS", "DEMOGRAPHICS")):
            kind = self._prev.text.upper()
        leading = False
        columns = None
        on = None
        if self._curr and not self._match(TokenType.ON, advance=False):
            leading = True
            columns = self._parse_expression()
        if self._match(TokenType.ON):
            on = self._parse_table(alias_tokens={TokenType.STRING})
        if not columns and self._curr and self._curr.token_type != TokenType.SEMICOLON:
            columns = self._parse_expression()
        return self.expression(
            exp.CollectStatistics(kind=kind, on=on, this=columns, leading=leading or None)
        )

    def _parse_help(self) -> exp.HelpStatement:
        kind = "STATISTICS"
        if self._match_texts(
            (
                "STATISTICS",
                "STATS",
                "COLUMN",
                "TABLE",
                "INDEX",
                "DATABASE",
                "VIEW",
                "MACRO",
                "PROCEDURE",
                "FUNCTION",
                "USER",
            )
        ):
            kind = self._prev.text.upper()
        target = self._parse_table(schema=True)
        source = self._match(TokenType.FROM) and self._parse_table(schema=False)
        return self.expression(exp.HelpStatement(this=kind, expression=target, from_=source))

    def _parse_checkpoint(self) -> exp.CheckpointStatement:
        this = self._parse_table(schema=False)
        name = self._match_text_seq("NAME") and self._parse_id_var()
        return self.expression(exp.CheckpointStatement(this=this, expression=name))

    def _parse_exec(self) -> exp.ExecuteStatement:
        return self._parse_execute("EXEC")

    def _parse_modify(self) -> exp.ModifyStatement:
        kind = self._prev.text.upper() if self._match_texts(("USER", "DATABASE")) else "USER"
        this = self._parse_table_parts(schema=False)
        prefix = "AS" if self._match(TokenType.ALIAS) else None
        options = (
            self._parse_csv(self._parse_named_assignment) if prefix else self._parse_option_list()
        )
        return self.expression(
            exp.ModifyStatement(this=this, kind=kind, expressions=options, prefix=prefix)
        )

    def _parse_command(self) -> exp.Expr:
        name = self._prev.text.upper() if self._prev else ""
        if name == "EXPLAIN":
            fmt = None
            if self._match(TokenType.IN):
                fmt = f"IN {self._parse_var(any_token=True).name.upper()}"
            return self.expression(exp.ExplainStatement(this=self._parse_statement(), format=fmt))
        if name == "SHOW":
            return self.expression(
                exp.DiagnosticStatement(this="SHOW", expressions=self._parse_option_list())
            )
        if name == "RENAME":
            return self._parse_rename()
        if name == "CALL":
            return self._parse_call()
        if name in ("EXECUTE", "EXEC"):
            return self._parse_execute(name)
        return super()._parse_command()

    def _parse_rename(self) -> exp.RenameStatement:
        kind = None
        if self._match_texts(("TABLE", "VIEW", "MACRO", "PROCEDURE", "FUNCTION")):
            kind = self._prev.text.upper()
        this = self._parse_table(schema=True)
        self._match_text_seq("TO")
        return self.expression(
            exp.RenameStatement(this=this, expression=self._parse_table(schema=True), kind=kind)
        )

    def _parse_call(self) -> exp.CallStatement:
        this = self._parse_table_parts(schema=True)
        args = (
            self._parse_wrapped_csv(self._parse_expression)
            if self._match(TokenType.L_PAREN, advance=False)
            else None
        )
        return self.expression(exp.CallStatement(this=this, expressions=args))

    def _parse_execute(self, kind: str) -> exp.ExecuteStatement:
        this = self._parse_table_parts(schema=True)
        args = (
            self._parse_wrapped_csv(self._parse_expression)
            if self._match(TokenType.L_PAREN, advance=False)
            else None
        )
        return self.expression(exp.ExecuteStatement(this=this, kind=kind, expressions=args))

    def _parse_create(self) -> exp.Expr:
        self._td_nopi = False
        start = self._index
        replace = self._prev is not None and self._prev.token_type == TokenType.REPLACE
        if self._match_text_seq("OR", "REPLACE"):
            replace = True

        kind = self._match_td_create_kind()
        if kind:
            return self._parse_td_ddl(kind, replace)

        self._retreat(start)
        node = super()._parse_create()
        if getattr(self, "_td_nopi", False) and isinstance(node, exp.Create):
            props = node.args.get("properties") or self.expression(exp.Properties(expressions=[]))
            props.append("expressions", exp.NoPrimaryIndexProperty())
            node.set("properties", props)
        return node

    def _match_td_create_kind(self) -> str | None:
        for left, right in (
            ("JOIN", "INDEX"),
            ("HASH", "INDEX"),
            ("FOREIGN", "TABLE"),
            ("ERROR", "TABLE"),
            ("UNIQUE", "INDEX"),
        ):
            if self._match_text_seq(left, right):
                return f"{left} {right}"
        if self._match(TokenType.INDEX):
            return "INDEX"
        for word in ("MACRO", "ROLE", "PROFILE", "AUTHORIZATION", "SERVER", "USER"):
            if self._match_text_seq(word):
                return word
        if self._match(TokenType.DATABASE):
            return "DATABASE"
        return None

    def _parse_td_ddl(self, kind: str, replace: bool) -> exp.Expr:
        if "INDEX" in kind:
            return self._parse_td_index(kind, replace)
        if kind == "MACRO":
            return self._parse_macro(replace)

        name = self._parse_table_parts(schema=True)
        source = self._parse_table_parts(schema=False) if self._match(TokenType.FROM) else None
        options = None
        prefix = "FROM" if source else None
        if self._match(TokenType.ALIAS):
            prefix = prefix or "AS"
            options = self._parse_csv(self._parse_named_assignment)
        return self.expression(
            exp.TeradataDdl(
                this=name,
                kind=f"CREATE {kind}",
                expressions=options,
                expression=source,
                replace=replace,
                prefix=prefix,
            )
        )

    def _parse_macro(self, replace: bool) -> exp.TeradataDdl:
        name = self._parse_table(schema=True)
        params = (
            self._parse_wrapped_csv(self._parse_field_def)
            if self._match(TokenType.L_PAREN, advance=False)
            else None
        )
        self._match(TokenType.ALIAS)
        self._match(TokenType.L_PAREN)
        statements: list[exp.Expr] = []
        while self._curr and self._curr.token_type != TokenType.R_PAREN:
            statement = self._parse_statement()
            if statement:
                statements.append(statement)
            self._match(TokenType.SEMICOLON)
        self._match(TokenType.R_PAREN)
        return self.expression(
            exp.TeradataDdl(
                this=name,
                kind="CREATE MACRO",
                expressions=params,
                expression=self.expression(exp.Block(expressions=statements)),
                replace=replace,
            )
        )

    def _parse_td_index(self, kind: str, replace: bool) -> exp.TeradataDdl:
        unique = kind.startswith("UNIQUE")
        name = None
        if self._curr and self._curr.token_type not in (
            TokenType.L_PAREN,
            TokenType.ON,
            TokenType.ALIAS,
            TokenType.SELECT,
        ):
            name = self._parse_id_var()
        columns = (
            self._parse_wrapped_csv(self._parse_field)
            if self._match(TokenType.L_PAREN, advance=False)
            else None
        )
        table = (
            self._parse_table(alias_tokens={TokenType.STRING})
            if self._match(TokenType.ON)
            else None
        )
        body: exp.Expr | None = None
        if self._match(TokenType.ALIAS) or (
            self._curr and self._curr.token_type == TokenType.SELECT
        ):
            body = (
                self._parse_select()
                if self._curr and self._curr.token_type == TokenType.SELECT
                else self._parse_statement()
            )
        if self._match(TokenType.ORDER_BY) or self._match_text_seq("ORDER", "BY"):
            order = self._parse_var(any_token=True)
        else:
            order = None
        index = self.expression(
            exp.Index(
                this=name,
                table=table,
                unique=unique,
                params=self.expression(exp.IndexParameters(columns=columns)) if columns else None,
                order=order,
            )
        )
        return self.expression(
            exp.TeradataDdl(
                this=name,
                kind=f"CREATE {kind}",
                expression=body or index,
                replace=replace,
            )
        )

    def _parse_drop(self) -> exp.Expr:
        if self._match_texts(("STATISTICS", "STATS")):
            self._match(TokenType.ON)
            return self.expression(
                exp.TeradataDdl(
                    kind="DROP STATISTICS",
                    this=self._parse_table(),
                    prefix="ON",
                )
            )
        for left, right in (("JOIN", "INDEX"), ("HASH", "INDEX")):
            if self._match_text_seq(left, right):
                return self.expression(
                    exp.Drop(this=self._parse_table(schema=True), kind=f"{left} {right}")
                )
        if self._match_texts(("MACRO", "USER", "ROLE", "PROFILE")):
            kind = self._prev.text.upper()
            return self.expression(exp.Drop(this=self._parse_table(schema=True), kind=kind))
        return super()._parse_drop()

    def _parse_alter(self) -> exp.Expr:
        start = self._index
        if self._match(TokenType.TABLE):
            exists = self._parse_exists()
            this = self._parse_table(schema=True)
            if self._match(TokenType.COMMA) and self._match_text_seq("FALLBACK"):
                return self.expression(
                    exp.Alter(
                        this=this, kind="TABLE", exists=exists, actions=[exp.FallbackAction()]
                    )
                )
            self._retreat(start)
        return super()._parse_alter()

    def _parse_delete(self) -> exp.Expr:
        if self._match_texts(("DATABASE", "USER")):
            kind = self._prev.text.upper()
            return self.expression(
                exp.Delete(this=self._parse_table(schema=False), target_kind=kind)
            )

        index = self._index
        table = self._parse_table(alias_tokens=self.UPDATE_ALIAS_TOKENS - {TokenType.ALL})
        if self._match(TokenType.ALL):
            using = self._match(TokenType.FROM) and self._parse_csv(
                lambda: self._parse_table(joins=True)
            )
            return self.expression(
                exp.Delete(this=table, all=True, using=using, where=self._parse_where())
            )

        self._retreat(index)
        return super()._parse_delete()

    def _parse_insert(self) -> exp.Expr:
        insert = super()._parse_insert()
        if self._match_text_seq("LOGGING", "ERRORS"):
            return self.expression(exp.LoggingErrors(this=insert))
        return insert

    def _parse_transaction(self) -> exp.Expr:
        if self._match_text_seq("TRANSACTION"):
            return self.expression(exp.TeradataTransaction(this="BEGIN TRANSACTION"))
        return super()._parse_transaction()

    def _parse_schema(self, this: exp.Expr | None = None) -> exp.Expr | None:
        if (
            self._match_text_seq("NO", "PRIMARY", "INDEX")
            and self._curr
            and self._curr.token_type == TokenType.L_PAREN
        ):
            self._td_nopi = True
        return super()._parse_schema(this)

    def _parse_types(
        self,
        check_func: bool = False,
        schema: bool = False,
        allow_identifiers: bool = True,
        with_collation: bool = False,
    ) -> exp.Expr | None:
        if self._match_text_seq("LONG", "VARCHAR"):
            return exp.DataType(this=exp.DType.USERDEFINED, kind="LONG VARCHAR")
        if self._match_text_seq("DATASET"):
            storage = None
            if self._match_text_seq("STORAGE", "FORMAT"):
                storage = self._parse_var(any_token=True)
            return exp.DataType(
                this=exp.DType.USERDEFINED,
                kind="DATASET",
                expressions=[storage] if storage else None,
            )
        if self._match(TokenType.JSON):
            expressions = None
            if self._match(TokenType.L_PAREN):
                expressions = self._parse_csv(self._parse_type_size)
                self._match(TokenType.R_PAREN)
            return exp.DataType(this=exp.DType.JSON, expressions=expressions)

        dtype = super()._parse_types(
            check_func=check_func,
            schema=schema,
            allow_identifiers=allow_identifiers,
            with_collation=with_collation,
        )
        if (
            isinstance(dtype, exp.DataType)
            and self._match_text_seq("ARRAY")
            and self._match(TokenType.L_BRACKET)
        ):
            size = self._parse_number()
            self._match(TokenType.R_BRACKET)
            return exp.DataType(
                this=exp.DType.ARRAY, expressions=[dtype], values=[size], nested=False
            )
        return dtype

    def _parse_primary(self) -> exp.Expr | None:
        if self._curr and self._next and self._next.token_type == TokenType.L_PAREN:
            name = self._curr.text.upper()
            if name in ("BEGIN", "END"):
                self._advance()
                arg = self._parse_wrapped(self._parse_expression)
                return self.expression(exp.PeriodBound(this=name, expression=arg))

        if self._match_text_seq("NEW", "JSON"):
            return self.expression(exp.NewJson(this=self._parse_wrapped(self._parse_expression)))

        return super()._parse_primary()

    def _parse_comparison(self) -> exp.Expr | None:
        this = super()._parse_comparison()
        if not this or not self._curr:
            return this

        kind = None
        if self._match_text_seq("IMMEDIATELY", "PRECEDES"):
            kind = "IMMEDIATELY PRECEDES"
        elif self._match_text_seq("IMMEDIATELY", "SUCCEEDS"):
            kind = "IMMEDIATELY SUCCEEDS"
        elif self._curr.text.upper() in self.PERIOD_PREDICATES:
            kind = self._curr.text.upper()
            self._advance()

        if not kind:
            return this

        return self.expression(
            exp.PeriodPredicate(this=this, expression=self._parse_bitwise(), kind=kind)
        )

    def _parse_group(self, skip_group_by_token: bool = False) -> exp.Expr | None:
        group = None
        if (
            not skip_group_by_token
            and self._match(TokenType.GROUP_BY)
            and self._match_text_seq("TIME")
        ):
            group = self.expression(
                exp.Group(
                    expressions=[],
                    time=self.expression(
                        exp.GroupByTime(this=self._parse_wrapped(self._parse_expression))
                    ),
                )
            )
        else:
            if (
                group is None
                and not skip_group_by_token
                and self._prev
                and self._prev.token_type == TokenType.GROUP_BY
            ):
                self._retreat(self._index - 1)
            group = super()._parse_group(skip_group_by_token=skip_group_by_token)

        if group and self._match(TokenType.WITH):
            aggregate = self._parse_bitwise()
            by = self._match_text_seq("BY") and self._parse_csv(self._parse_column)
            group.set(
                "with_", self.expression(exp.ReportWith(this=aggregate, expressions=by or None))
            )
        return group

    def _parse_table(self, *args, **kwargs) -> exp.Expr | None:
        if (
            self._curr
            and self._next
            and self._next.token_type == TokenType.L_PAREN
            and self._curr.text.upper() in self.TABLE_OPERATORS
        ):
            name = self._curr.text.upper()
            self._advance()
            return self._parse_table_operator(name)

        table = super()._parse_table(*args, **kwargs)
        return self._parse_table_suffix(table)

    def _parse_table_operator(self, name: str) -> exp.TableOperator:
        self._match(TokenType.L_PAREN)
        on = self._parse_table() if self._match(TokenType.ON) else None
        using = None
        if self._match(TokenType.USING):
            using = (
                self._parse_wrapped(self._parse_expression)
                if self._match(TokenType.L_PAREN, advance=False)
                else self._parse_expression()
            )
        args: list[exp.Expr] = []
        returns = None
        while self._curr and self._curr.token_type != TokenType.R_PAREN:
            if self._match_text_seq("RETURNS"):
                columns = self._parse_wrapped(lambda: self._parse_csv(self._parse_field_def))
                returns = self.expression(exp.Schema(expressions=columns))
                break
            arg = self._parse_expression()
            if not arg:
                break
            args.append(arg)
            self._match(TokenType.COMMA)
        self._match(TokenType.R_PAREN)
        if returns is None and self._match_text_seq("RETURNS"):
            columns = self._parse_wrapped(lambda: self._parse_csv(self._parse_field_def))
            returns = self.expression(exp.Schema(expressions=columns))
        return self.expression(
            exp.TableOperator(
                this=name,
                expression=on,
                using=using,
                expressions=args or None,
                returns=returns,
            )
        )

    def _parse_table_suffix(self, table: exp.Expr | None) -> exp.Expr | None:
        if not table or not self._curr:
            return table

        index = self._index
        if self._match_texts(self.TEMPORAL_DIMENSIONS):
            kind = self._prev.text.upper()
            if self._match_text_seq("AS", "OF"):
                table = self.expression(
                    exp.TemporalTable(this=table, kind=kind, expression=self._parse_bitwise())
                )
            else:
                self._retreat(index)

        if self._match_text_seq("EXPAND", "ON"):
            expression = self._parse_expression()
            alias = self._match(TokenType.ALIAS) and self._parse_id_var()
            anchor = bool(self._match_text_seq("ANCHOR"))
            by = self._match_text_seq("BY") and self._parse_expression()
            table = self.expression(
                exp.Expand(this=table, expression=expression, alias=alias, by=by, anchor=anchor)
            )
        return table

    def _parse_table_sample(self, as_modifier: bool = False) -> exp.TableSample | None:
        if self._match(TokenType.TABLE_SAMPLE, advance=False):
            index = self._index
            self._advance()
            if self._match_text_seq("WHEN"):
                return self.expression(
                    exp.TableSample(method="WHEN", expressions=[self._parse_expression()])
                )
            if self._match_text_seq("WITH", "REPLACEMENT"):
                return self.expression(
                    exp.TableSample(
                        method="WITH REPLACEMENT",
                        expressions=self._parse_csv(self._parse_primary),
                    )
                )
            if self._match_text_seq("RANDOMIZED", "ALLOCATION"):
                return self.expression(
                    exp.TableSample(
                        method="RANDOMIZED ALLOCATION",
                        expressions=self._parse_csv(self._parse_primary),
                    )
                )
            self._retreat(index)
        return super()._parse_table_sample(as_modifier=as_modifier)

    def _parse_case_n(self) -> exp.CaseN:
        expressions: list[exp.Expr] = []
        no_case = False
        unknown = False
        while self._curr and self._curr.token_type != TokenType.R_PAREN:
            if self._match_text_seq("NO", "CASE"):
                no_case = True
            elif self._match_text_seq("UNKNOWN"):
                unknown = True
            else:
                arg = self._parse_expression()
                if not arg:
                    break
                expressions.append(arg)
            if not self._match(TokenType.COMMA):
                break
        return self.expression(exp.CaseN(expressions=expressions, no_case=no_case, unknown=unknown))

    def _parse_select_consume(self) -> bool | None:
        index = self._index
        if self._match(TokenType.AND) and self._match_text_seq("CONSUME"):
            return True
        self._retreat(index)
        return None

    def _parse_normalize_clause(self) -> exp.Expr | None:
        if (
            not self._curr
            or self._curr.text.upper() != "NORMALIZE"
            or (self._next and self._next.token_type == TokenType.L_PAREN)
        ):
            return None
        self._advance()
        on = None
        if self._match(TokenType.ON) and self._match_texts(("MEETS", "OVERLAPS")):
            on = self._prev.text.upper()
        return self.expression(exp.NormalizeClause(this=on))

    def _parse_window_reset(self) -> exp.Expr | None:
        if self._match_text_seq("RESET", "WHEN"):
            return self._parse_expression()
        return None
