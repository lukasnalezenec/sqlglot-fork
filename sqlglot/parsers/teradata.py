from __future__ import annotations

import typing as t

from sqlglot import exp, parser
from sqlglot.helper import seq_get
from sqlglot.time import format_time
from sqlglot.tokens import Token, TokenType
from sqlglot.trie import new_trie


class TeradataParser(parser.Parser):
    TABLESAMPLE_CSV = True
    VALUES_FOLLOWED_BY_PAREN = False
    ALTER_RENAME_REQUIRES_COLUMN = False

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
        "DYNAMIC": lambda self: self._parse_dynamic_property(),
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
        "SCRIPT",
        "STRTOK_SPLIT_TO_TABLE",
        "REGEXP_SPLIT_TO_TABLE",
        "NPATH",
        "TD_PLOT",
        "TD_GLMPREDICT",
        "TD_SCALETRANSFORM",
        "TD_SPM",
        "JSON_TABLE",
    }

    ANALYTICS_TABLE_OPERATORS = frozenset(
        {"NPATH", "TD_PLOT", "TD_GLMPREDICT", "TD_SCALETRANSFORM"}
    )

    RAW_TABLE_OPERATOR_BODIES = frozenset(
        {
            "NPATH",
            "TD_PLOT",
            "TD_GLMPREDICT",
            "TD_SCALETRANSFORM",
            "READ_NOS",
            "WRITE_NOS",
            "JSON_TABLE",
        }
    )

    STATEMENT_PARSERS = {
        **parser.Parser.STATEMENT_PARSERS,
        TokenType.DATABASE: lambda self: self.expression(
            exp.Use(this=self._parse_table(schema=False))
        ),
        TokenType.REPLACE: lambda self: self._parse_create(),
        TokenType.LOCK: lambda self: self._parse_locking_statement(),
        TokenType.EXECUTE: lambda self: (
            self._parse_execute_immediate()
            if self._curr and self._curr.text.upper() == "IMMEDIATE"
            else self._parse_execute("EXECUTE")
        ),
    }

    def _parse_locking(self) -> exp.LockingProperty:
        self._match(TokenType.LOCK)
        if self._match(TokenType.TABLE):
            kind = "TABLE"
        elif self._match(TokenType.VIEW):
            kind = "VIEW"
        elif self._match(TokenType.ROW):
            kind = "ROW"
        elif self._match_text_seq("DATABASE"):
            kind = "DATABASE"
        else:
            kind = None

        if kind in ("DATABASE", "TABLE", "VIEW"):
            this = self._parse_table_parts()
        else:
            this = None

        if self._match(TokenType.FOR):
            for_or_in = "FOR"
        elif self._match(TokenType.IN):
            for_or_in = "IN"
        else:
            for_or_in = None

        if self._match_text_seq("ACCESS"):
            lock_type = "ACCESS"
        elif self._match_texts(("EXCL", "EXCLUSIVE")):
            lock_type = "EXCLUSIVE"
        elif self._match_text_seq("SHARE"):
            lock_type = "SHARE"
        elif self._match_text_seq("READ"):
            lock_type = "READ"
        elif self._match_text_seq("WRITE"):
            lock_type = "WRITE"
        elif self._match_text_seq("CHECKSUM"):
            lock_type = "CHECKSUM"
        else:
            lock_type = None

        override = self._match_text_seq("OVERRIDE")

        return self.expression(
            exp.LockingProperty(
                this=this,
                kind=kind or "ROW",
                for_or_in=for_or_in,
                lock_type=lock_type,
                override=override,
            )
        )

    def _parse_locking_statement(self) -> exp.LockingStatement:
        locking_property = self._parse_locking()
        if self._match_text_seq("NOWAIT"):
            locking_property.set("nowait", True)

        cte = self._parse_with()
        statement = self._parse_statement()
        if not statement:
            self.raise_error("Expected a statement after LOCKING clause")

        if cte and "with_" in statement.arg_types:
            statement.set("with_", cte)

        return self.expression(exp.LockingStatement(this=locking_property, expression=statement))

    SET_PARSERS = {
        **parser.Parser.SET_PARSERS,
        "QUERY_BAND": lambda self: self._parse_query_band(),
        "SESSION": lambda self: self._parse_set_session(),
    }

    SET_TRIE = new_trie(key.split(" ") for key in SET_PARSERS)

    FUNCTIONS = {
        **parser.Parser.FUNCTIONS,
        "CARDINALITY": exp.ArraySize.from_arg_list,
        "RANDOM": lambda args: exp.Rand(lower=seq_get(args, 0), upper=seq_get(args, 1)),
        "NVP": exp.Nvp.from_arg_list,
        "HASHROW": exp.HashRow.from_arg_list,
        "OREPLACE": exp.OReplace.from_arg_list,
        "STRTOK": exp.Strtok.from_arg_list,
        "BITAND": lambda args: exp.BitwiseAnd(
            this=seq_get(args, 0), expression=seq_get(args, 1)
        ),
        "TD_DAY_OF_WEEK": exp.TdDayOfWeek.from_arg_list,
        "P_INTERSECT": exp.PIntersect.from_arg_list,
        "DEFAULT": lambda args: exp.Anonymous(this="DEFAULT", expressions=args),
        "ZEROIFNULL": lambda args: exp.Anonymous(this="ZEROIFNULL", expressions=args),
        "NULLIFZERO": lambda args: exp.Anonymous(this="NULLIFZERO", expressions=args),
    }

    TERADATA_ORDERED_FUNCS = frozenset(
        {"CSUM", "MAVG", "MSUM", "MDIFF", "QUANTILE", "RANK", "PERCENT_RANK", "CUME_DIST"}
    )

    TERADATA_OUTPUT_STARTS = frozenset(
        {
            "FORMAT",
            "NAMED",
            "TITLE",
            "DATE",
            "TIMESTAMP",
            "TIME",
            "CHAR",
            "VARCHAR",
            "INTEGER",
            "INT",
            "DEC",
            "DECIMAL",
            "NUMBER",
            "BYTEINT",
            "SMALLINT",
            "BIGINT",
            "FLOAT",
            "DOUBLE",
            "REAL",
            "UPPERCASE",
            "UC",
            "CHARACTER",
            "GRAPHIC",
            "VARGRAPHIC",
            "JSON",
            "INTERVAL",
        }
    )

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
        self._match(TokenType.UPDATE)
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

    def _parse_range(self, this: exp.Expr | None = None) -> exp.Expr | None:
        this = this or self._parse_bitwise()
        if (
            this
            and self._curr
            and self._curr.text.upper() == "OF"
            and self._next
            and self._next.token_type in self.ID_VAR_TOKENS
        ):
            self._advance()
            right = self._parse_bitwise()
            this = self.expression(exp.Tuple(expressions=[this, exp.var("OF"), right]))
        return super()._parse_range(this)

    def _parse_rangen(self):
        this = self._parse_id_var() or self._parse_assignment()
        self._match(TokenType.BETWEEN)

        expressions = self._parse_csv(self._parse_assignment)
        each = self._match_text_seq("EACH") and self._parse_assignment()

        extras: list[exp.Expr] = []
        while self._curr and self._curr.token_type not in (
            TokenType.R_PAREN,
            TokenType.SEMICOLON,
            TokenType.FROM,
        ):
            if self._match_text_seq("NO", "RANGE"):
                if self._match_text_seq("OR", "UNKNOWN"):
                    extras.append(exp.var("NO RANGE OR UNKNOWN"))
                else:
                    extras.append(exp.var("NO RANGE"))
            elif self._match_text_seq("UNKNOWN"):
                extras.append(exp.var("UNKNOWN"))
            elif self._match(TokenType.COMMA) and not extras and not each:
                break
            elif self._match(TokenType.COMMA):
                continue
            else:
                arg = self._parse_assignment()
                if arg:
                    extras.append(arg)
                elif self._match_text_seq("NO", "RANGE"):
                    continue
                else:
                    break

        if extras:
            expressions = (expressions or []) + extras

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

    def _parse_id_var(
        self,
        any_token: bool = False,
        tokens: t.Collection[TokenType] | None = None,
    ) -> exp.Expr | None:
        if self._match(TokenType.HASH):
            ident = self._parse_var(any_token=any_token)
            return exp.to_identifier(f"#{ident.name}") if ident else None
        return super()._parse_id_var(any_token=any_token, tokens=tokens)

    def _parse_alias(self, this: exp.Expr | None, explicit: bool = False) -> exp.Expr | None:
        if getattr(self, "_td_handler_body", False):
            return this
        if (
            this
            and not explicit
            and self._curr
            and self._curr.text.upper() == "OF"
            and self._next
            and self._next.token_type in self.ID_VAR_TOKENS
        ):
            return this
        if (
            this
            and self._next
            and self._next.token_type == TokenType.L_PAREN
            and self._looks_like_teradata_output_paren(self._index)
        ):
            return this
        if (
            this
            and isinstance(this, (exp.Column, exp.Identifier))
            and this.name.upper() == "DEFAULT"
            and self._next
            and self._next.token_type == TokenType.L_PAREN
        ):
            index = self._index
            self._retreat(1)
            func = self._parse_function()
            if func:
                return func
            self._retreat(index)
        return super()._parse_alias(this, explicit=explicit)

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
            if name == "LOGGING":
                return None
            if name == "ORDER" and nxt == "BY":
                return None
            if name == "TO":
                return None
            if name == "RETURNS":
                return None
        return super()._parse_table_alias(alias_tokens)

    def _parse_introducer(self, token: Token) -> exp.Introducer | exp.Identifier:
        literal = self._parse_primary()
        if literal and self._match_texts(("XC", "XN")):
            suffix = self._prev.text.upper()
            literal = self.expression(
                exp.TeradataLiteralSuffix(this=literal, expression=exp.var(suffix), kind=suffix)
            )
        if literal:
            return self.expression(exp.Introducer(this=token.text, expression=literal), token)
        return self._identifier_expression(token)

    def _match_character_set(self) -> bool:
        return self._match(TokenType.CHARACTER_SET) or self._match_text_seq(
            "CHARACTER", "SET"
        )

    def _looks_like_teradata_output_paren(self, paren_index: int) -> bool:
        tok = self._tokens[paren_index] if 0 <= paren_index < len(self._tokens) else None
        if not tok or tok.token_type != TokenType.L_PAREN:
            return False
        peek = self._tokens[paren_index + 1] if paren_index + 1 < len(self._tokens) else None
        if not peek:
            return False
        if peek.token_type == TokenType.FORMAT:
            return True
        if peek.token_type == TokenType.CHARACTER_SET:
            return True
        if peek.token_type in self.TYPE_TOKENS:
            return True
        return peek.text.upper() in self.TERADATA_OUTPUT_STARTS

    def _is_teradata_output_modifier(self) -> bool:
        return self._looks_like_teradata_output_paren(self._index)

    def _parse_output_modifier_part(self) -> exp.Expr | None:
        if self._match_text_seq("FORMAT"):
            return self.expression(exp.FormatPhrase(this=exp.null(), format=self._parse_string()))
        if self._match_text_seq("NAMED"):
            return self.expression(
                exp.ColumnPhrase(
                    expression=self._parse_id_var(any_token=True) or self._parse_string(),
                    kind="NAMED",
                )
            )
        if self._match_text_seq("TITLE"):
            return self.expression(
                exp.ColumnPhrase(
                    expression=self._parse_string() or self._parse_id_var(any_token=True),
                    kind="TITLE",
                )
            )
        if self._match_text_seq("UPPERCASE"):
            return exp.var("UPPERCASE")
        if self._match_text_seq("UC"):
            return exp.var("UC")
        if self._match_character_set():
            charset = self._parse_var(any_token=True)
            value = exp.var(f"CHARACTER SET {charset.name if charset else ''}")
            if self._match_text_seq("NOT", "CASESPECIFIC"):
                return self.expression(exp.Tuple(expressions=[value, exp.var("NOT CASESPECIFIC")]))
            if self._match_text_seq("CASESPECIFIC"):
                return self.expression(exp.Tuple(expressions=[value, exp.var("CASESPECIFIC")]))
            return value
        dtype = self._parse_types(check_func=False, schema=False, allow_identifiers=True)
        if not dtype and self._curr and self._curr.text.upper() in self.TERADATA_OUTPUT_STARTS:
            dtype = exp.DataType.build(self._curr.text.upper(), dialect=self.dialect)
            self._advance()
        if dtype:
            return self._parse_teradata_type_suffix(dtype, column=True)
        return None

    def _parse_teradata_output_modifier_group(self, this: exp.Expr) -> exp.Expr:
        self._match(TokenType.L_PAREN)
        parts: list[exp.Expr] = []
        while self._curr and not self._match(TokenType.R_PAREN, advance=False):
            part = self._parse_output_modifier_part()
            if part:
                parts.append(part)
            if not self._match(TokenType.COMMA):
                break
        self._match_r_paren()
        return self.expression(exp.TeradataOutputModifier(this=this, expressions=parts))

    def _parse_teradata_output_modifiers(self, this: exp.Expr | None) -> exp.Expr | None:
        while this and self._is_teradata_output_modifier():
            this = self._parse_teradata_output_modifier_group(this)
        return this

    def _parse_teradata_type_suffix(
        self, dtype: exp.Expr, column: bool = False
    ) -> exp.Expr:
        if not isinstance(dtype, exp.DataType):
            return dtype

        suffixes: list[exp.Expr] = []
        if dtype.this == exp.DType.JSON:
            if self._match_text_seq("STORAGE", "FORMAT"):
                storage = self._parse_var(any_token=True)
                if storage:
                    suffixes.append(exp.var(f"STORAGE FORMAT {storage.name}"))
            if self._match_character_set():
                charset = self._parse_var(any_token=True)
                if charset:
                    suffixes.append(exp.var(f"CHARACTER SET {charset.name}"))

        if self._match_character_set():
            charset = self._parse_var(any_token=True)
            if charset:
                suffixes.append(exp.var(f"CHARACTER SET {charset.name}"))
            if self._match_text_seq("NOT", "CASESPECIFIC"):
                suffixes.append(exp.var("NOT CASESPECIFIC"))
            elif self._match_text_seq("CASESPECIFIC"):
                suffixes.append(exp.var("CASESPECIFIC"))
        elif self._match_text_seq("UPPERCASE"):
            suffixes.append(exp.var("UPPERCASE"))
            if self._match_text_seq("NOT", "CASESPECIFIC"):
                suffixes.append(exp.var("NOT CASESPECIFIC"))
            elif self._match_text_seq("CASESPECIFIC"):
                suffixes.append(exp.var("CASESPECIFIC"))
        elif self._match_text_seq("NOT", "CASESPECIFIC"):
            suffixes.append(exp.var("NOT CASESPECIFIC"))
        elif self._match_text_seq("CASESPECIFIC"):
            suffixes.append(exp.var("CASESPECIFIC"))

        if dtype.this in (exp.DType.TIMESTAMP, exp.DType.TIMESTAMPTZ, exp.DType.TIME):
            if self._match_text_seq("AT", "LOCAL"):
                suffixes.append(exp.var("AT LOCAL"))
            elif self._match_text_seq("AT", "TIME", "ZONE"):
                tz = self._parse_assignment()
                if tz:
                    suffixes.append(
                        self.expression(exp.AtTimeZone(this=dtype, zone=tz))
                    )

        if suffixes:
            dtype = self.expression(exp.Tuple(expressions=[dtype, *suffixes]))
        return dtype

    def _parse_function(
        self,
        functions: dict[str, t.Callable] | None = None,
        anonymous: bool = False,
        optional_parens: bool = True,
        any_token: bool = False,
    ) -> exp.Expr | None:
        if self._next and self._next.token_type == TokenType.L_PAREN:
            if self._looks_like_teradata_output_paren(self._index + 1):
                return None
        if self._curr and self._curr.text.upper() in ("NAMED", "TITLE", "FORMAT"):
            return None
        if (
            self._next
            and self._next.token_type == TokenType.L_PAREN
            and self._index + 2 < len(self._tokens)
            and (
                self._tokens[self._index + 2].token_type == TokenType.FORMAT
                or self._tokens[self._index + 2].text.upper() in ("NAMED", "TITLE")
            )
        ):
            return None

        return super()._parse_function(
            functions=functions,
            anonymous=anonymous,
            optional_parens=optional_parens,
            any_token=any_token,
        )

    def _parse_function_args(self, alias: bool = False) -> list[exp.Expr]:
        func_name = None
        if self._index >= 2 and self._tokens[self._index - 2].token_type not in (
            TokenType.COMMA,
            TokenType.L_PAREN,
        ):
            func_name = self._tokens[self._index - 2].text.upper()
        if func_name in self.TERADATA_ORDERED_FUNCS:
            return self._parse_csv(self._parse_teradata_ordered_arg)
        return super()._parse_function_args(alias=alias)

    def _parse_teradata_ordered_arg(self) -> exp.Expr | None:
        expr = self._parse_assignment()
        if not expr:
            return None
        if self._match_set((TokenType.ASC, TokenType.DESC)):
            return self.expression(
                exp.Ordered(
                    this=expr,
                    desc=self._prev.token_type == TokenType.DESC,
                    nulls_first=False,
                )
            )
        return expr

    def _parse_atom(self) -> exp.Expr | None:
        if (
            self._curr
            and self._curr.token_type == TokenType.DEFAULT
            and self._next
            and self._next.token_type == TokenType.L_PAREN
        ):
            return self._parse_primary()
        if (
            self._curr
            and self._curr.text.upper() == "CAST"
            and self._next
            and self._next.token_type == TokenType.L_PAREN
        ):
            self._advance()
            self._match(TokenType.L_PAREN)
            cast = self._parse_cast(self.STRICT_CAST)
            self._match_r_paren()
            return self._parse_teradata_output_modifiers(cast)
        if self._match_text_seq("NEW", "JSON"):
            return self.expression(exp.NewJson(this=self._parse_wrapped(self._parse_expression)))
        return super()._parse_atom()

    def _parse_paren(self) -> exp.Expr | None:
        this = super()._parse_paren()
        if this:
            this = self._parse_teradata_interval_span(this)
            return self._parse_teradata_output_modifiers(this)
        return this

    def _parse_teradata_interval_span(self, this: exp.Expr) -> exp.Expr:
        index = self._index
        unit = self._curr.text.upper() if self._curr else ""
        if unit not in ("DAY", "HOUR", "MINUTE", "MONTH", "YEAR"):
            return this

        self._advance()
        start_prec = (
            self._parse_wrapped(self._parse_number)
            if self._match(TokenType.L_PAREN, advance=False)
            else None
        )
        if not self._match_text_seq("TO"):
            self._retreat(index)
            return this

        end_unit = self._parse_var(any_token=True)
        end_prec = (
            self._parse_wrapped(self._parse_number)
            if self._match(TokenType.L_PAREN, advance=False)
            else None
        )

        parts = [unit]
        if start_prec is not None:
            parts.append(f"({start_prec.sql(dialect=self.dialect)})")
        parts.append("TO")
        parts.append(end_unit.name if end_unit else "")
        if end_prec is not None:
            parts.append(f"({end_prec.sql(dialect=self.dialect)})")

        return self.expression(exp.Interval(this=this, unit=exp.var(" ".join(parts))))

    def _parse_column_ops(self, this: exp.Expr | None) -> exp.Expr | None:
        this = self._parse_teradata_output_modifiers(this)
        this = super()._parse_column_ops(this)
        return self._parse_teradata_output_modifiers(this)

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
                nxt = raw_tokens[i + 1] if i + 1 < total else None
                if not nxt or nxt.text.upper() not in (
                    "IF",
                    "WHILE",
                    "LOOP",
                    "REPEAT",
                    "FOR",
                    "TRANSACTION",
                ):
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

        if token_type in (TokenType.COMMAND, TokenType.SHOW, TokenType.RENAME):
            self._advance()
            return self._parse_command()

        if (
            token_type == TokenType.BEGIN
            and self._next
            and self._next.text.upper() != "TRANSACTION"
        ):
            return self._parse_block()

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

    def _spl_block_end(self) -> bool:
        return (
            self._curr.token_type == TokenType.END
            and self._curr.text.upper() == "END"
            and (
                not self._next
                or self._next.text.upper()
                not in ("IF", "WHILE", "LOOP", "REPEAT", "FOR", "TRANSACTION")
            )
        )

    def _parse_block(
        self, outer: bool = False, spl_body: bool = False, preopened: bool = False
    ) -> exp.Expr:
        label = None
        if self._curr and self._next and self._next.token_type == TokenType.COLON:
            label = self._parse_id_var()
            self._match(TokenType.COLON)
        procedure_body = getattr(self, "_td_procedure_body", False)
        if procedure_body:
            self._td_procedure_body = False
        if preopened or procedure_body:
            if procedure_body:
                self._match(TokenType.BEGIN)
            outer = True
        elif self._match(TokenType.BEGIN):
            outer = True
        statements: list[exp.Expr] = []
        depth = 1 if outer else 0
        if depth:
            while self._curr and depth:
                if self._spl_block_end():
                    depth -= 1
                    if depth == 0:
                        self._advance()
                        break
                    self._advance()
                    continue
                statement = self._parse_spl_statement()
                if statement:
                    statements.append(statement)
                self._match(TokenType.SEMICOLON)
        else:
            while self._curr and not self._spl_block_end():
                statement = self._parse_spl_statement()
                if statement:
                    statements.append(statement)
                self._match(TokenType.SEMICOLON)
            self._match(TokenType.END)
        if label and self._curr and self._curr.text.upper() == label.name.upper():
            self._advance()
        if spl_body:
            klass = exp.SplBody
        elif outer:
            klass = exp.BeginEnd
        else:
            klass = exp.SplBody
        block = self.expression(klass(expressions=statements or None))
        if label:
            block = self.expression(exp.Alias(this=block, alias=label))
        return block

    def _parse_spl_statement(self) -> exp.Expr | None:
        if self._match_text_seq("DECLARE"):
            return self._parse_spl_declare()
        if self._match_text_seq("IF"):
            return self._parse_spl_if()
        if self._match_text_seq("WHILE"):
            return self._parse_spl_while()
        if self._match_text_seq("REPEAT"):
            return self._parse_spl_repeat()
        if self._match_text_seq("FOR"):
            return self._parse_spl_for()
        if self._match_text_seq("LEAVE"):
            return self.expression(exp.SplLeave(this=self._parse_id_var()))
        if self._match_text_seq("OPEN"):
            return self.expression(exp.SplOpen(this=self._parse_id_var()))
        if self._match_text_seq("FETCH"):
            return self._parse_spl_fetch()
        if self._match_text_seq("CLOSE"):
            return self.expression(exp.SplClose(this=self._parse_id_var()))
        if self._match_text_seq("PREPARE"):
            if self._match(TokenType.L_PAREN, advance=False):
                self._advance()
                stmt = self._parse_id_var()
                self._match(TokenType.COMMA)
                source = self._parse_bitwise()
                self._match_r_paren()
            else:
                stmt = self._parse_id_var()
                self._match_text_seq("FROM")
                source = self._parse_bitwise()
            return self.expression(exp.Anonymous(this="PREPARE", expressions=[stmt, source]))
        if self._match_text_seq("RESIGNAL"):
            return exp.var("RESIGNAL")
        if self._match_text_seq("GET", "DIAGNOSTICS"):
            if self._match(TokenType.L_PAREN, advance=False):
                self._advance()
                parts = []
                if self._match_text_seq("EXCEPTION"):
                    parts.append(exp.var("EXCEPTION"))
                    parts.append(self._parse_number())
                if self._curr and self._curr.token_type != TokenType.R_PAREN:
                    parts.extend(self._parse_csv(self._parse_assignment) or [])
                self._match_r_paren()
                return self.expression(exp.Anonymous(this="GET DIAGNOSTICS", expressions=parts))
            parts = []
            if self._match_text_seq("EXCEPTION"):
                parts.append(exp.var("EXCEPTION"))
                parts.append(self._parse_number())
            parts.extend(self._parse_csv(self._parse_assignment) or [])
            return self.expression(exp.Anonymous(this="GET DIAGNOSTICS", expressions=parts))
        if self._match_text_seq("SIGNAL"):
            return self._parse_spl_signal()
        if self._curr and self._curr.text.upper() == "SET" and self._next:
            return self._parse_spl_set()
        if (
            self._curr
            and self._next
            and self._next.token_type == TokenType.COLON
            and self._tokens[self._index + 2].text.upper() == "LOOP"
        ):
            return self._parse_spl_loop()
        if self._match_text_seq("LOOP"):
            return self._parse_spl_loop()
        return self._parse_statement()

    def _parse_spl_statements_until(self, *stop: str) -> list[exp.Expr]:
        statements: list[exp.Expr] = []
        while self._curr:
            if self._curr.text.upper() in stop:
                break
            stmt = self._parse_spl_statement()
            if stmt:
                statements.append(stmt)
            self._match(TokenType.SEMICOLON)
        return statements

    def _parse_spl_declare(self) -> exp.SplDeclare:
        if self._match_text_seq("EXIT", "HANDLER"):
            kind = "EXIT HANDLER"
        elif self._match_text_seq("CONTINUE", "HANDLER"):
            kind = "CONTINUE HANDLER"
        else:
            kind = None

        if kind:
            self._match_text_seq("FOR")
            condition = self._parse_id_var(any_token=True) or self._parse_type()
            if self._curr and self._curr.token_type == TokenType.BEGIN:
                self._td_handler_body = True
                statement = self._parse_block(spl_body=True)
                self._td_handler_body = False
            else:
                statement = self._parse_spl_statement()
            return self.expression(
                exp.SplDeclare(this=condition, kind=kind, expression=statement)
            )

        name = self._parse_id_var()
        if self._match_text_seq("CURSOR"):
            options = None
            if self._match_text_seq("WITH", "RETURN", "ONLY"):
                options = exp.var("WITH RETURN ONLY")
            self._match_text_seq("FOR")
            query = self._parse_id_var() or self._parse_select() or self._parse_expression()
            return self.expression(
                exp.SplDeclare(
                    this=name,
                    kind="CURSOR",
                    expression=query,
                    expressions=[options] if options else None,
                )
            )

        dtype = self._parse_types()
        default = self._match_text_seq("DEFAULT") and self._parse_assignment()
        return self.expression(
            exp.SplDeclare(
                this=name,
                kind="VAR",
                expression=dtype,
                expressions=[default] if default else None,
            )
        )

    def _parse_spl_if(self) -> exp.SplIf:
        condition = self._parse_expression()
        self._match_text_seq("THEN")
        then_body = self._parse_spl_statements_until("ELSE", "END")
        else_body = None
        if self._match_text_seq("ELSE"):
            else_body = self._parse_spl_statements_until("END")
        self._match_text_seq("END", "IF")
        return self.expression(
            exp.SplIf(
                this=condition,
                expressions=then_body or None,
                expression=self.expression(exp.SplBody(expressions=else_body))
                if else_body
                else None,
            )
        )

    def _parse_spl_while(self) -> exp.SplWhile:
        condition = self._parse_expression()
        self._match_text_seq("DO")
        body = self._parse_spl_statements_until("END")
        self._match_text_seq("END", "WHILE")
        return self.expression(exp.SplWhile(this=condition, expressions=body or None))

    def _parse_spl_repeat(self) -> exp.SplRepeat:
        body = self._parse_spl_statements_until("UNTIL")
        self._match_text_seq("UNTIL")
        condition = self._parse_expression()
        self._match_text_seq("END", "REPEAT")
        return self.expression(exp.SplRepeat(expressions=body or None, this=condition))

    def _parse_spl_loop(self) -> exp.SplLoop:
        label = None
        if self._curr and self._next and self._next.token_type == TokenType.COLON:
            label = self._parse_id_var()
            self._match(TokenType.COLON)
        body = self._parse_spl_statements_until("END")
        self._match_text_seq("END", "LOOP")
        if label and self._curr and self._curr.text.upper() == label.name.upper():
            self._advance()
        return self.expression(exp.SplLoop(this=label, expressions=body or None))

    def _parse_spl_set(self) -> exp.SplSet:
        self._match_text_seq("SET")
        target = self._parse_column()
        self._match(TokenType.EQ)
        value = self._parse_expression()
        return self.expression(exp.SplSet(this=target, expression=value))

    def _parse_spl_fetch(self) -> exp.SplFetch:
        cursor = self._parse_id_var()
        self._match_text_seq("INTO")
        variables = self._parse_csv(self._parse_id_var)
        return self.expression(exp.SplFetch(this=cursor, expressions=variables or None))

    def _parse_spl_signal(self) -> exp.SplSignal:
        self._match_text_seq("SQLSTATE")
        state = self._parse_string()
        message = None
        if self._match_text_seq("SET", "MESSAGE", "TEXT"):
            self._match(TokenType.EQ)
            message = self._parse_string()
        return self.expression(exp.SplSignal(this=state, expression=message))

    def _parse_execute_immediate(self) -> exp.ExecuteImmediate:
        self._match_text_seq("IMMEDIATE")
        if self._match(TokenType.STRING, advance=False):
            immediate = self._parse_string()
        else:
            immediate = self._parse_bitwise()
        return self.expression(exp.ExecuteImmediate(this=immediate))

    def _parse_dynamic_property(self) -> exp.TeradataResultSetsProperty | exp.DynamicProperty:
        if self._match_text_seq("RESULT", "SETS"):
            count = self._parse_number()
            return self.expression(exp.TeradataResultSetsProperty(this=count))
        return self.expression(exp.DynamicProperty())

    def _parse_checksum(self) -> exp.ChecksumProperty:
        if self._curr and self._curr.token_type == TokenType.EQ:
            self._advance()
            level = self._parse_var(any_token=True)
            if level and level.name.upper() == "OFF":
                return self.expression(exp.ChecksumProperty(on=False))
            if level and level.name.upper() == "ON":
                return self.expression(exp.ChecksumProperty(on=True))
            return self.expression(exp.ChecksumProperty(on=level))
        return super()._parse_checksum()

    def _parse_map_property(self) -> exp.Property | None:
        if (
            self._curr
            and self._curr.text.upper() == "MAP"
            and self._next
            and self._next.token_type == TokenType.EQ
        ):
            self._advance()
            self._match(TokenType.EQ)
            value = self._parse_var(any_token=True)
            return self.expression(exp.Property(this=exp.var("MAP"), value=value))
        return None

    def _parse_property_before(self) -> exp.Expr | list[exp.Expr] | None:
        index = self._index
        self._match(TokenType.COMMA)
        map_property = self._parse_map_property()
        if map_property:
            return map_property
        self._retreat(index)
        return super()._parse_property_before()

    def _parse_blockcompression(self) -> exp.BlockCompressionProperty:
        self._match(TokenType.EQ)
        always = self._match_text_seq("ALWAYS")
        manual = self._match_text_seq("MANUAL")
        never = self._match_text_seq("NEVER")
        default = self._match_text_seq("DEFAULT")

        autotemp = None
        if self._match_text_seq("AUTOTEMP"):
            autotemp = self._parse_schema() if self._match(TokenType.L_PAREN, advance=False) else True

        return self.expression(
            exp.BlockCompressionProperty(
                always=always, manual=manual, never=never, default=default, autotemp=autotemp
            )
        )

    def _parse_property(self) -> exp.Expr | list[exp.Expr] | None:
        index = self._index
        map_property = self._parse_map_property()
        if map_property:
            return map_property
        self._retreat(index)
        no = self._match_text_seq("NO")
        if self._match_texts(self.PROPERTY_PARSERS):
            key = self._prev.text.upper()
            if key == "FALLBACK":
                return self.expression(
                    exp.PostSchemaFallbackProperty(
                        no=no, protection=self._match_text_seq("PROTECTION")
                    )
                )
            parser = self.PROPERTY_PARSERS[key]
            try:
                return parser(self)
            except TypeError:
                self.raise_error(f"Cannot parse property '{self._prev.text}'")
        if no:
            self._retreat(index)
        return super()._parse_property()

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
            if self._match(TokenType.STRING, advance=False):
                period = self._parse_string()
            else:
                period = self._parse_wrapped(
                    lambda: self.expression(
                        exp.Tuple(expressions=self._parse_csv(self._parse_assignment))
                    )
                )

        statement: exp.Expr | None = None
        if self._curr and self._curr.token_type == TokenType.LOCK:
            statement = self._parse_locking_statement()
        elif self._curr and self._curr.token_type == TokenType.SELECT:
            statement = self._parse_select()
        elif self._curr and self._curr.token_type == TokenType.UPDATE:
            statement = self._parse_update()
        elif self._curr and self._curr.token_type == TokenType.DELETE:
            statement = self._parse_delete()
        else:
            self._retreat(index)
            return None

        return self.expression(
            exp.TemporalQuery(
                this=statement,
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
        source = self._match(TokenType.FROM) and self._parse_table()
        return self.expression(
            exp.AbortStatement(this=message, expression=source, where=self._parse_where())
        )

    def _parse_where(self, skip_where_token: bool = False) -> exp.Where | None:
        index = self._index
        if skip_where_token or self._match(TokenType.WHERE):
            if self._match_text_seq("CURRENT", "OF"):
                cursor = self._parse_id_var()
                return self.expression(
                    exp.Where(this=self.expression(exp.WhereCurrentOf(this=cursor)))
                )
            self._retreat(index)
        return super()._parse_where(skip_where_token=skip_where_token)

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

        using_options: list[exp.Expr] = []
        sample = None
        if self._match_text_seq("USING"):
            using_tokens: list[str] = []
            while self._curr and not self._match(TokenType.ON, advance=False):
                if self._match_text_seq("SAMPLE") or self._match(TokenType.TABLE_SAMPLE):
                    sample = True
                    if not using_tokens or using_tokens[-1].upper() != "SAMPLE":
                        using_tokens.append("SAMPLE")
                    continue
                if self._match(TokenType.AND):
                    using_tokens.append("AND")
                    continue
                using_tokens.append(self._curr.text)
                self._advance()
            if using_tokens:
                using_options.append(exp.var(" ".join(using_tokens)))

        leading = False
        columns = None
        on = None
        if self._curr and not self._match(TokenType.ON, advance=False):
            leading = True
            columns = self._parse_expression()
        if self._match(TokenType.ON):
            on_start = self._index
            on = self._parse_table(alias_tokens={TokenType.STRING})
            if on and isinstance(on, exp.Table) and on.args.get("db"):
                on_text = self._find_sql(self._tokens[on_start], self._tokens[self._index - 1])
                on = exp.var(on_text)
        column_specs: list[exp.Expr] = []
        while self._curr and self._curr.token_type != TokenType.SEMICOLON:
            if self._match_text_seq("COLUMN"):
                prefix = "COLUMN"
            elif self._match_text_seq("INDEX"):
                prefix = "INDEX"
            else:
                break
            if self._match(TokenType.L_PAREN):
                inner = self._parse_csv(self._parse_column) or []
                self._match_r_paren()
                inner_sql = ", ".join(e.sql(dialect=self.dialect, identify=False) for e in inner)
                if prefix == "COLUMN":
                    column_specs.append(exp.var(f"COLUMN AS ({inner_sql})"))
                else:
                    column_specs.append(exp.var(f"{prefix}({inner_sql})"))
            else:
                column_specs.append(exp.var(prefix))
            self._match(TokenType.COMMA)
        if column_specs:
            columns = (
                column_specs[0]
                if len(column_specs) == 1
                else self.expression(exp.Tuple(expressions=column_specs))
            )
        elif not columns and self._curr and self._curr.token_type != TokenType.SEMICOLON:
            columns = self._parse_expression()
        return self.expression(
            exp.CollectStatistics(
                kind=kind,
                on=on,
                this=columns,
                leading=leading or None,
                sample=sample or None,
                expression=using_options or None,
            )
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
        if name == "CT":
            return self._parse_teradata_create_abbrev("TABLE")
        if name == "CV":
            return self._parse_teradata_create_abbrev("VIEW")
        if name == "CM":
            return self._parse_macro(False, False)
        if name == "EXPLAIN":
            fmt = None
            if self._match(TokenType.IN):
                fmt = f"IN {self._parse_var(any_token=True).name.upper()}"
            using = (
                self._parse_wrapped_csv(self._parse_field_def)
                if self._match_text_seq("USING")
                else None
            )
            return self.expression(
                exp.ExplainStatement(
                    this=self._parse_statement(),
                    format=fmt,
                    expressions=using,
                )
            )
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
        if self._match_text_seq("FUNCTION"):
            parts: list[exp.Expr] = [exp.var("FUNCTION")]
            if self._match_text_seq("INTO"):
                into: list[exp.Expr] = [exp.var("INTO")]
                if self._match_text_seq("VOLATILE"):
                    into.append(exp.var("VOLATILE"))
                if self._match_text_seq("ART"):
                    into.append(exp.var("ART"))
                    if self._match(TokenType.L_PAREN, advance=False):
                        into.append(
                            self.expression(
                                exp.Tuple(
                                    expressions=self._parse_wrapped_csv(self._parse_id_var)
                                )
                            )
                        )
                    else:
                        into.append(self._parse_id_var())
                else:
                    into.append(self._parse_table_parts(schema=False))
                parts.extend(into)
            if (
                self._curr
                and self._next
                and self._next.token_type == TokenType.L_PAREN
                and self._curr.text.upper() in self.TABLE_OPERATORS
            ):
                op_name = self._curr.text.upper()
                self._advance()
                if op_name in self.RAW_TABLE_OPERATOR_BODIES:
                    self._advance()
                    self._match(TokenType.L_PAREN)
                    parts.append(
                        self.expression(
                            exp.TableOperator(
                                this=op_name,
                                expression=self._parse_teradata_operator_raw_body(),
                            )
                        )
                    )
                    self._match_r_paren()
                else:
                    parts.append(self._parse_table_operator(op_name))
            else:
                func = self._parse_table_parts(schema=True)
                if self._match(TokenType.L_PAREN, advance=False):
                    func = self._parse_function() or func
                parts.append(func)
            return self.expression(
                exp.ExecuteStatement(
                    kind=kind,
                    this=self.expression(exp.Tuple(expressions=parts)),
                )
            )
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
        bare_replace = self._prev is not None and self._prev.token_type == TokenType.REPLACE
        replace = bare_replace
        if self._match_text_seq("OR", "REPLACE"):
            replace = True
            bare_replace = False

        recursive = self._match(TokenType.RECURSIVE)
        kind = self._match_td_create_kind()
        if kind:
            return self._parse_td_ddl(kind, replace, bare_replace)

        self._retreat(start)
        if recursive:
            self._advance()
        self._td_procedure_body = self._curr is not None and self._curr.token_type == TokenType.PROCEDURE
        node = super()._parse_create()
        if isinstance(node, exp.Create) and str(node.args.get("kind") or "").upper() == "PROCEDURE":
            if isinstance(node.expression, exp.BeginEnd) and node.args.get("begin"):
                node.set("begin", False)
        if recursive and isinstance(node, exp.Create):
            node.set("recursive", True)
        if getattr(self, "_td_nopi", False) and isinstance(node, exp.Create):
            props = node.args.get("properties") or self.expression(exp.Properties(expressions=[]))
            props.append("expressions", exp.NoPrimaryIndexProperty())
            node.set("properties", props)
        return node

    def _match_td_create_kind(self) -> str | None:
        if self._match_text_seq("CAST"):
            return "CAST"
        if self._match_text_seq("TYPE"):
            return "TYPE"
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

    def _parse_td_ddl(self, kind: str, replace: bool, bare_replace: bool = False) -> exp.Expr:
        if "INDEX" in kind:
            return self._parse_td_index(kind, replace, bare_replace)
        if kind == "MACRO":
            return self._parse_macro(replace, bare_replace)
        if kind == "CAST":
            return self._parse_td_cast(replace, bare_replace)
        if kind == "TYPE":
            return self._parse_td_type(replace, bare_replace)
        if kind == "ERROR TABLE":
            self._match_text_seq("FOR")
            target = self._parse_table(schema=True)
            return self.expression(
                exp.TeradataDdl(
                    kind="CREATE ERROR TABLE",
                    expression=target,
                    replace=replace,
                    bare_replace=bare_replace or None,
                    prefix="FOR",
                )
            )
        if kind == "FOREIGN TABLE":
            name = self._parse_table_parts(schema=True)
            options = None
            if self._match(TokenType.COMMA) and self._match_text_seq("EXTERNAL", "SECURITY"):
                options = [self._parse_var(any_token=True)]
            schema = self._parse_schema()
            return self.expression(
                exp.TeradataDdl(
                    this=name,
                    kind="CREATE FOREIGN TABLE",
                    expressions=options,
                    expression=schema,
                    replace=replace,
                    bare_replace=bare_replace or None,
                )
            )
        if kind == "SERVER":
            name = self._parse_table_parts(schema=True)
            options = self._match_text_seq("EXTERNAL", "SECURITY") and self._parse_csv(
                self._parse_expression
            )
            return self.expression(
                exp.TeradataDdl(
                    this=name,
                    kind="CREATE SERVER",
                    expressions=options,
                    replace=replace,
                    bare_replace=bare_replace or None,
                )
            )
        if kind == "AUTHORIZATION":
            name = self._parse_table_parts(schema=True)
            options = self._parse_option_list()
            return self.expression(
                exp.TeradataDdl(
                    this=name,
                    kind="CREATE AUTHORIZATION",
                    expressions=options,
                    replace=replace,
                    bare_replace=bare_replace or None,
                )
            )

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
                bare_replace=bare_replace or None,
                prefix=prefix,
            )
        )

    def _parse_td_cast(self, replace: bool, bare_replace: bool) -> exp.TeradataDdl:
        def _parse_cast_pair() -> exp.Cast:
            source = self._parse_types()
            self._match(TokenType.ALIAS)
            target = self._parse_types()
            return self.expression(exp.Cast(this=source, to=target))

        cast_pair = self._parse_wrapped(_parse_cast_pair)
        self._match_text_seq("WITH", "FUNCTION")
        function = self._parse_function()
        assignment = self._match_text_seq("AS", "ASSIGNMENT")
        return self.expression(
            exp.TeradataDdl(
                kind="CREATE CAST",
                expression=cast_pair,
                expressions=[function] if function else None,
                prefix="ASSIGNMENT" if assignment else None,
                replace=replace,
                bare_replace=bare_replace or None,
            )
        )

    def _parse_td_type(self, replace: bool, bare_replace: bool) -> exp.TeradataDdl:
        name = self._parse_table_parts(schema=True)
        self._match(TokenType.ALIAS)
        schema = self._parse_schema()
        no_final = self._match_text_seq("NOT", "FINAL")
        expressions = [self.expression(exp.NoFinalProperty())] if no_final else None
        return self.expression(
            exp.TeradataDdl(
                this=name,
                kind="CREATE TYPE",
                expression=schema,
                expressions=expressions,
                replace=replace,
                bare_replace=bare_replace or None,
            )
        )

    def _parse_teradata_create_abbrev(self, kind: str) -> exp.Create:
        this = self._parse_table_parts(schema=True)
        self._match(TokenType.ALIAS)
        if kind == "TABLE":
            expression = self._parse_table(schema=False)
            properties = None
            if self._match_text_seq("WITH", "DATA"):
                properties = self.expression(
                    exp.Properties(expressions=[exp.WithDataProperty()])
                )
            return self.expression(
                exp.Create(kind=kind, this=this, expression=expression, properties=properties)
            )
        if kind == "VIEW":
            return self.expression(exp.Create(kind=kind, this=this, expression=self._parse_select()))
        return self.expression(exp.Create(kind=kind, this=this, expression=self._parse_select()))

    def _parse_macro(self, replace: bool, bare_replace: bool = False) -> exp.TeradataDdl:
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
                bare_replace=bare_replace or None,
            )
        )

    def _parse_td_index(self, kind: str, replace: bool, bare_replace: bool = False) -> exp.TeradataDdl:
        unique = kind.startswith("UNIQUE")
        name = None
        if self._curr and self._curr.token_type not in (
            TokenType.L_PAREN,
            TokenType.ON,
            TokenType.ALIAS,
            TokenType.SELECT,
        ):
            name = self._parse_id_var()
        params_post_table = False
        columns = (
            self._parse_wrapped_csv(self._parse_field)
            if self._match(TokenType.L_PAREN, advance=False)
            else None
        )
        table = None
        if self._match(TokenType.ON):
            table_name = self._parse_id_var()
            if table_name:
                table = self.expression(exp.Table(this=table_name))
        if columns is None and self._match(TokenType.L_PAREN, advance=False):
            columns = self._parse_wrapped_csv(self._parse_field)
            params_post_table = True
        by_columns = (
            self._parse_wrapped_csv(self._parse_field)
            if self._match_text_seq("BY")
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
        order = None
        if self._match(TokenType.ORDER_BY) or self._match_text_seq("ORDER", "BY"):
            if self._match_text_seq("HASH"):
                order = self.expression(
                    exp.Anonymous(
                        this="HASH",
                        expressions=[self._parse_wrapped(self._parse_expression)],
                    )
                )
            else:
                order = self._parse_var(any_token=True)
        index = self.expression(
            exp.Index(
                this=name,
                table=table,
                unique=unique,
                params=self.expression(exp.IndexParameters(columns=columns)) if columns else None,
                params_post_table=params_post_table or None,
                order=order,
            )
        )
        return self.expression(
            exp.TeradataDdl(
                this=name,
                kind=f"CREATE {kind}",
                expression=body or index,
                expressions=by_columns,
                replace=replace,
                bare_replace=bare_replace or None,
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
        if self._match_texts(("MACRO", "USER", "ROLE", "PROFILE", "AUTHORIZATION")):
            kind = self._prev.text.upper()
            return self.expression(exp.Drop(this=self._parse_table(schema=True), kind=kind))
        return super()._parse_drop()

    def _parse_alter_drop_action(self) -> exp.Expr | None:
        if self._match(TokenType.DROP):
            self._match(TokenType.COLUMN)
            column = self._parse_column()
            if column:
                return self.expression(exp.Drop(this=column))
        column = self._parse_column()
        if column:
            return self.expression(exp.Drop(this=column))
        return super()._parse_alter_drop_action()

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
            if self._match_text_seq("MODIFY", "PRIMARY", "INDEX"):
                tail_tokens: list[str] = []
                while self._curr and self._curr.token_type != TokenType.SEMICOLON:
                    if (
                        tail_tokens
                        and tail_tokens[-1].upper() == "DATE"
                        and self._curr.token_type not in (TokenType.AND, TokenType.WITH)
                    ):
                        tail_tokens[-1] = f"DATE '{self._curr.text}'"
                        self._advance()
                        continue
                    if tail_tokens and tail_tokens[-1].upper() == "INTERVAL":
                        tail_tokens.append(f"'{self._curr.text}'")
                        self._advance()
                        continue
                    tail_tokens.append(self._curr.text)
                    self._advance()
                tail = " ".join(["MODIFY", "PRIMARY", "INDEX", *tail_tokens])
                return self.expression(
                    exp.Alter(
                        this=this,
                        kind="TABLE",
                        exists=exists,
                        actions=[exp.var(tail)],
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

    def _parse_merge(self) -> exp.Merge:
        merge = super()._parse_merge()
        if self._match_text_seq("LOGGING"):
            return self._parse_insert_logging_suffix(merge)
        return merge

    def _parse_insert_logging_suffix(self, this: exp.Expr) -> exp.LoggingErrors:
        all_errors = self._match_text_seq("ALL")
        self._match_text_seq("ERRORS")
        limit = None
        no_limit = False
        if self._match_text_seq("WITH"):
            if self._match_text_seq("NO", "LIMIT"):
                no_limit = True
            elif self._match_text_seq("LIMIT", "OF"):
                limit = self._parse_number()
        return self.expression(
            exp.LoggingErrors(
                this=this,
                expression=all_errors or None,
                expressions=[limit] if limit else None,
                no_limit=no_limit or None,
            )
        )

    def _parse_insert(self) -> exp.Expr:
        insert = super()._parse_insert()
        if self._match_text_seq("LOGGING"):
            return self._parse_insert_logging_suffix(insert)
        return insert

    def _parse_transaction(self) -> exp.Expr:
        if self._match_text_seq("TRANSACTION"):
            return self.expression(exp.TeradataTransaction(this="BEGIN TRANSACTION"))
        return super()._parse_transaction()

    def _parse_commit_or_rollback(self) -> exp.Expr:
        statement = super()._parse_commit_or_rollback()
        if self._match_text_seq("WORK"):
            transaction = statement.find(exp.Transaction) or statement
            if isinstance(transaction, (exp.Commit, exp.Rollback)):
                transaction.set("this", "WORK")
            elif isinstance(statement, exp.TeradataTransaction):
                statement.set("this", f"{statement.text('this')} WORK")
        return statement

    def _parse_spl_for(self) -> exp.SplFor:
        var = self._parse_id_var()
        self._match_text_seq("IN")
        low: exp.Expr | None = None
        high = self._parse_primary()
        if self._match(TokenType.DOT) and self._match(TokenType.DOT):
            low = high
            high = self._parse_primary()
        self._match_text_seq("DO")
        body = self._parse_spl_statements_until("END")
        self._match_text_seq("END", "FOR")
        range_expr = (
            self.expression(exp.Tuple(expressions=[low, high])) if low else high
        )
        return self.expression(
            exp.SplFor(this=var, expression=range_expr, expressions=body or None)
        )

    def _parse_set_session(self) -> exp.SetItem | exp.TeradataSetSession:
        if not self._match_text_seq("CHARACTERISTICS"):
            return self._parse_set_item_assignment(kind="SESSION")
        self._match_text_seq("AS", "TRANSACTION")
        parts: list[exp.Expr] = []
        while self._curr:
            if self._match_text_seq("ISOLATION", "LEVEL"):
                parts.append(exp.var("ISOLATION LEVEL"))
                if self._match_text_seq("READ", "UNCOMMITTED"):
                    parts.append(exp.var("READ UNCOMMITTED"))
                elif self._match_text_seq("READ", "COMMITTED"):
                    parts.append(exp.var("READ COMMITTED"))
                elif self._match_text_seq("SERIALIZABLE"):
                    parts.append(exp.var("SERIALIZABLE"))
                else:
                    part = self._parse_var(any_token=True)
                    if part:
                        parts.append(part)
            elif self._match_text_seq("READ", "ONLY"):
                parts.append(exp.var("READ ONLY"))
            else:
                part = self._parse_var(any_token=True)
                if not part:
                    break
                parts.append(part)
        return self.expression(exp.TeradataSetSession(expressions=parts))

    def _parse_trigger_execute(self) -> exp.TriggerExecute | None:
        if self._match(TokenType.L_PAREN, advance=False):
            self._match(TokenType.L_PAREN)
            statements: list[exp.Expr] = []
            while self._curr and self._curr.token_type != TokenType.R_PAREN:
                statement = self._parse_spl_statement() or self._parse_statement()
                if statement:
                    statements.append(statement)
                self._match(TokenType.SEMICOLON)
            self._match(TokenType.R_PAREN)
            return self.expression(
                exp.TriggerExecute(this=self.expression(exp.Block(expressions=statements)))
            )
        return super()._parse_trigger_execute()

    def _parse_trigger_referencing_clause(
        self, keyword: str
    ) -> tuple[exp.Expr | None, str | None]:
        if not self._match_text_seq(keyword):
            return None, None
        kind = None
        if self._match_text_seq("TABLE"):
            kind = "TABLE"
        elif self._match_text_seq("ROW"):
            kind = "ROW"
        else:
            self.raise_error(f"Expected TABLE or ROW after {keyword} in REFERENCING clause")
            return None, None
        self._match_text_seq("AS")
        return self._parse_id_var(), kind

    def _parse_trigger_referencing(self) -> exp.TriggerReferencing | None:
        if not self._match_text_seq("REFERENCING"):
            return None

        old_alias = None
        new_alias = None
        old_kind = None
        new_kind = None

        while True:
            alias, kind = self._parse_trigger_referencing_clause("OLD")
            if alias is not None:
                if old_alias is not None:
                    self.raise_error("Duplicate OLD clause in REFERENCING")
                old_alias, old_kind = alias, kind
                continue
            alias, kind = self._parse_trigger_referencing_clause("NEW")
            if alias is not None:
                if new_alias is not None:
                    self.raise_error("Duplicate NEW clause in REFERENCING")
                new_alias, new_kind = alias, kind
                continue
            break

        if old_alias is None and new_alias is None:
            self.raise_error("REFERENCING clause requires at least OLD TABLE or NEW TABLE")

        return self.expression(
            exp.TriggerReferencing(
                old=old_alias, new=new_alias, old_kind=old_kind, new_kind=new_kind
            )
        )

    def _parse_function_parameter(self) -> exp.Expr | None:
        mode = None
        if self._match_texts(("IN", "OUT", "INOUT")):
            mode = self._prev.token_type
        parameter = super()._parse_function_parameter()
        if mode and isinstance(parameter, exp.ColumnDef):
            parameter.append(
                "constraints",
                self.expression(
                    exp.InOutColumnConstraint(
                        input_=mode in (TokenType.IN, TokenType.INOUT),
                        output=mode in (TokenType.OUT, TokenType.INOUT),
                    )
                ),
            )
        return parameter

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
        if self._match_text_seq("LONG", "VARGRAPHIC"):
            return exp.DataType(this=exp.DType.USERDEFINED, kind="LONG VARGRAPHIC")
        if self._match_text_seq("VARGRAPHIC"):
            kind = "VARGRAPHIC"
        elif self._match_text_seq("GRAPHIC"):
            kind = "GRAPHIC"
        else:
            kind = None
        if kind:
            expressions = None
            if self._match(TokenType.L_PAREN):
                expressions = self._parse_csv(self._parse_type_size)
                self._match(TokenType.R_PAREN)
            return exp.DataType(
                this=exp.DType.USERDEFINED, kind=kind, expressions=expressions or None
            )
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
            return self._parse_teradata_type_suffix(
                exp.DataType(this=exp.DType.JSON, expressions=expressions)
            )

        index = self._index
        if self._match(TokenType.INTERVAL):
            return self._parse_teradata_interval_type()

        dtype = super()._parse_types(
            check_func=check_func,
            schema=schema,
            allow_identifiers=allow_identifiers,
            with_collation=False,
        )
        if dtype is None:
            self._retreat(index)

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
        if isinstance(dtype, exp.DataType):
            return self._parse_teradata_type_suffix(dtype)
        return dtype

    def _parse_teradata_interval_type(self) -> exp.DataType:
        start = self._parse_interval_range_part()
        self._match_text_seq("TO")
        end = self._parse_interval_range_part()
        expressions = [start]
        if end:
            expressions.append(end)
        return exp.DataType(this=exp.DType.INTERVAL, expressions=expressions)

    def _parse_interval_range_part(self) -> exp.Expr | None:
        if not self._match_texts(("YEAR", "MONTH", "DAY", "HOUR", "MINUTE", "SECOND")):
            return self._parse_var(any_token=True)

        parts = [self._prev.text.upper()]
        if self._match(TokenType.L_PAREN):
            inner = self._parse_csv(self._parse_type_size)
            self._match_r_paren()
            inner_sql = ", ".join(e.sql(dialect=self.dialect) for e in inner if e)
            parts.append(f"({inner_sql})")
        return exp.var("".join(parts))

    def _parse_primary(self) -> exp.Expr | None:
        if (
            self._curr
            and self._curr.token_type == TokenType.DEFAULT
            and self._next
            and self._next.token_type == TokenType.L_PAREN
        ):
            self._advance()
            self._match(TokenType.L_PAREN)
            args = self._parse_csv(self._parse_assignment)
            self._match_r_paren()
            return exp.Anonymous(this="DEFAULT", expressions=args or None)

        if self._curr and self._next and self._next.token_type == TokenType.L_PAREN:
            name = self._curr.text.upper()
            if name in ("BEGIN", "END"):
                self._advance()
                arg = self._parse_wrapped(self._parse_expression)
                return self.expression(exp.PeriodBound(this=name, expression=arg))

        if self._match_text_seq("NEW", "JSON"):
            return self.expression(exp.NewJson(this=self._parse_wrapped(self._parse_expression)))

        node = super()._parse_primary()
        if isinstance(node, exp.Literal) and node.is_string and self._match_texts(("XC", "XN")):
            suffix = self._prev.text.upper()
            return self.expression(
                exp.TeradataLiteralSuffix(this=node, expression=exp.var(suffix), kind=suffix)
            )
        return node

    def _parse_cast(self, strict: bool, safe: bool | None = None) -> exp.Expr:
        this = self._parse_assignment()
        if not self._match(TokenType.ALIAS):
            self.raise_error("Expected AS after CAST")
        to = self._parse_types(with_collation=False)
        suffixes: list[exp.Expr] = []
        while self._curr:
            if self._match_character_set():
                charset = self._parse_var(any_token=True)
                if charset:
                    suffixes.append(exp.var(f"CHARACTER SET {charset.name}"))
                if self._match_text_seq("NOT", "CASESPECIFIC"):
                    suffixes.append(exp.var("NOT CASESPECIFIC"))
                elif self._match_text_seq("CASESPECIFIC"):
                    suffixes.append(exp.var("CASESPECIFIC"))
            elif self._match_text_seq("UPPERCASE"):
                suffixes.append(exp.var("UPPERCASE"))
                if self._match_text_seq("NOT", "CASESPECIFIC"):
                    suffixes.append(exp.var("NOT CASESPECIFIC"))
                elif self._match_text_seq("CASESPECIFIC"):
                    suffixes.append(exp.var("CASESPECIFIC"))
            elif self._match_text_seq("NOT", "CASESPECIFIC"):
                suffixes.append(exp.var("NOT CASESPECIFIC"))
            elif self._match_text_seq("CASESPECIFIC"):
                suffixes.append(exp.var("CASESPECIFIC"))
            elif self._match_text_seq("STORAGE", "FORMAT"):
                storage = self._parse_var(any_token=True)
                if storage:
                    suffixes.append(exp.var(f"STORAGE FORMAT {storage.name}"))
            elif self._match_text_seq("AT", "LOCAL"):
                suffixes.append(exp.var("AT LOCAL"))
            elif self._match_text_seq("AT", "TIME", "ZONE"):
                tz = self._parse_assignment()
                if tz:
                    base = to.expressions[0] if isinstance(to, exp.Tuple) and to.expressions else to
                    to = self.expression(exp.AtTimeZone(this=base, zone=tz))
                    suffixes.clear()
            else:
                break
        if suffixes and to and not isinstance(to, exp.AtTimeZone):
            parts = to.expressions if isinstance(to, exp.Tuple) else [to]
            to = self.expression(exp.Tuple(expressions=[*parts, *suffixes]))

        fmt = None
        if self._match_set((TokenType.FORMAT, TokenType.COMMA)):
            fmt_string = self._parse_wrapped(self._parse_string, optional=True)
            fmt = self._parse_at_time_zone(fmt_string)

        if not to and not fmt:
            self.raise_error("Expected TYPE after CAST")

        inner_to = to
        if isinstance(to, exp.Tuple) and to.expressions:
            inner_to = to.expressions[0]

        if (
            fmt
            and isinstance(inner_to, exp.DataType)
            and inner_to.this in exp.DataType.TEMPORAL_TYPES
        ):
            klass = exp.StrToDate if inner_to.this == exp.DType.DATE else exp.StrToTime
            parsed = self.expression(
                klass(
                    this=this,
                    format=exp.Literal.string(
                        format_time(
                            fmt_string.this if fmt_string else "",
                            self.dialect.FORMAT_MAPPING or self.dialect.TIME_MAPPING,
                            self.dialect.FORMAT_TRIE or self.dialect.TIME_TRIE,
                        )
                    ),
                    safe=safe,
                )
            )
            if isinstance(fmt, exp.AtTimeZone) and isinstance(parsed, exp.StrToTime):
                parsed.set("zone", fmt.args["zone"])
            return parsed

        return self.build_cast(
            strict=strict,
            this=this,
            to=to or exp.DType.UNKNOWN.into_expr(),
            format=fmt,
            safe=safe,
        )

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
            time_expr = self._parse_wrapped(self._parse_expression)
            if self._match_text_seq("USING", "TIMECODE"):
                tc = self._parse_wrapped(self._parse_assignment)
                time_expr = self.expression(
                    exp.Tuple(
                        expressions=[
                            time_expr,
                            exp.Anonymous(this="TIMECODE", expressions=[tc] if tc else None),
                        ]
                    )
                )
            fill = self._match_text_seq("FILL") and self._parse_wrapped(self._parse_assignment)
            if fill:
                time_expr = self.expression(
                    exp.Tuple(
                        expressions=[
                            time_expr,
                            exp.Anonymous(this="FILL", expressions=[fill] if fill else None),
                        ]
                    )
                )
            group = self.expression(
                exp.Group(
                    expressions=[],
                    time=self.expression(exp.GroupByTime(this=time_expr)),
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
            by = self._match_text_seq("BY") and self._parse_csv(self._parse_ordered)
            group.set(
                "with_", self.expression(exp.ReportWith(this=aggregate, expressions=by or None))
            )
        return group

    def _parse_query_modifiers(self, this: exp.Expr | None) -> exp.Expr | None:
        this = super()._parse_query_modifiers(this)
        if isinstance(this, exp.Select):
            reports = self._parse_teradata_report_with_clauses()
            if reports:
                this.set("report_with", reports)
        return this

    def _parse_teradata_report_with_clauses(self) -> list[exp.Expr] | None:
        clauses: list[exp.Expr] = []
        while self._match(TokenType.WITH):
            aggregate = self._parse_teradata_output_modifiers(self._parse_bitwise())
            clause = exp.ReportWith(this=aggregate)
            by = self._match_text_seq("BY") and self._parse_csv(self._parse_ordered)
            if by:
                clause.set("expressions", by)
            clauses.append(clause)
        return clauses or None

    def _parse_teradata_table_from_operator(
        self, operator: exp.Expr, **kwargs: t.Any
    ) -> exp.Expr | None:
        alias_tokens = kwargs.get("alias_tokens") or self.TABLE_ALIAS_TOKENS
        joins = kwargs.get("joins", False)
        table_keyword = kwargs.get("table_keyword", False)
        table = self.expression(exp.Table(this=operator))
        if table_keyword:
            table.set("table_keyword", True)
        alias = self._parse_table_alias(alias_tokens=alias_tokens)
        if alias:
            table.set("alias", alias)
        if joins:
            for join in self._parse_joins(alias_tokens=alias_tokens):
                table.append("joins", join)
        return self._parse_table_suffix(table)

    def _parse_teradata_operator_on(self) -> exp.Expr:
        if self._match(TokenType.L_PAREN, advance=False):
            operand = self._parse_select(table=True) or self._parse_wrapped(self._parse_expression)
        else:
            operand = self._parse_table(schema=False) or self._parse_table_parts(schema=True)
        if self._match_text_seq("AS"):
            operand = self.expression(exp.Alias(this=operand, alias=self._parse_id_var()))
        if self._match_text_seq("DIMENSION"):
            operand = self.expression(exp.Tuple(expressions=[operand, exp.var("DIMENSION")]))
        return operand

    def _parse_teradata_operator_using_clause(self) -> exp.Expr | None:
        if self._match(TokenType.L_PAREN, advance=False):
            part = self._parse_wrapped(self._parse_assignment)
            if (
                self._curr
                and self._curr.text.upper() == "RETURNS"
                and isinstance(part, exp.Expr)
                and part.find(exp.Alias)
            ):
                part = t.cast(exp.Expr, part).this
            return part
        parts: list[exp.Expr] = []
        stop_leaders = {
            "PARTITION",
            "HASH",
            "ORDER",
            "RETURNS",
            "RESULT",
            "ON",
            "MODE",
            "PATTERN",
            "SYMBOLS",
        }
        while self._curr and self._curr.token_type != TokenType.R_PAREN:
            leader = self._curr.text.upper()
            if leader in stop_leaders and (
                leader == "ON"
                or (
                    self._next
                    and (
                        self._next.token_type == TokenType.L_PAREN
                        or self._next.text.upper() == "BY"
                    )
                )
            ):
                break
            part = self._parse_named_assignment() or self._parse_bitwise()
            if not part:
                break
            parts.append(part)
            if not self._match(TokenType.COMMA):
                break
        if not parts:
            return None
        if len(parts) == 1:
            return parts[0]
        return self.expression(exp.Tuple(expressions=parts))

    def _parse_teradata_operator_arg(self) -> exp.Expr | None:
        arg = self._parse_assignment()
        if arg and self._match_text_seq("AS"):
            return self.expression(exp.Alias(this=arg, alias=self._parse_id_var()))
        return arg

    def _parse_teradata_operator_raw_paren(self) -> exp.Expr:
        if not self._match(TokenType.L_PAREN):
            return self._parse_expression() or exp.null()
        return self._parse_teradata_operator_raw_body()

    def _parse_teradata_operator_raw_body(self) -> exp.Literal:
        start_index = self._index
        depth = 1
        while self._curr and depth:
            if self._curr.token_type == TokenType.L_PAREN:
                depth += 1
            elif self._curr.token_type == TokenType.R_PAREN:
                depth -= 1
                if depth == 0:
                    break
            self._advance()
        first = self._tokens[start_index]
        last = self._tokens[self._index - 1]
        return exp.Literal.string(self._find_sql(first, last))

    def _parse_teradata_operator_clause(self) -> exp.Expr | None:
        index = self._index
        if self._match_text_seq("WHERE"):
            return self.expression(
                exp.Tuple(expressions=[exp.var("WHERE"), self._parse_disjunction()])
            )
        if self._match(TokenType.PARTITION_BY):
            values = self._parse_csv(self._parse_assignment) or []
            return self.expression(exp.Tuple(expressions=[exp.var("PARTITION BY"), *values]))
        if self._match_text_seq("HASH", "BY"):
            values = self._parse_csv(self._parse_assignment) or []
            parts: list[exp.Expr] = [exp.var("HASH BY"), *values]
            if self._match_text_seq("LOCAL"):
                parts.append(exp.var("LOCAL"))
            return self.expression(exp.Tuple(expressions=parts))
        if self._match(TokenType.ORDER_BY) or self._match_text_seq("ORDER", "BY"):
            values = self._parse_csv(self._parse_ordered) or []
            return self.expression(exp.Tuple(expressions=[exp.var("ORDER BY"), *values]))
        for keyword in ("MODE", "PATTERN", "SYMBOLS", "RESULT", "FUNC_PARAMS", "SERIES_SPEC"):
            if self._match_text_seq(keyword):
                if self._match(TokenType.L_PAREN, advance=False):
                    if keyword == "SERIES_SPEC":
                        value = self._parse_wrapped(lambda: self._parse_csv(self._parse_expression))
                        if isinstance(value, list):
                            value = (
                                value[0]
                                if len(value) == 1
                                else self.expression(exp.Tuple(expressions=value))
                            )
                    elif keyword == "FUNC_PARAMS":
                        value = self._parse_teradata_operator_raw_paren()
                    else:
                        value = self._parse_wrapped(
                            lambda: self._parse_csv(self._parse_teradata_operator_arg)
                        )
                else:
                    value = self._parse_expression()
                if isinstance(value, list):
                    value = (
                        value[0]
                        if len(value) == 1
                        else self.expression(exp.Tuple(expressions=value))
                    )
                return self.expression(exp.Tuple(expressions=[exp.var(keyword), value]))
        self._retreat(index)
        return self._parse_named_assignment() or self._parse_expression()

    def _parse_table(self, *args, **kwargs) -> exp.Expr | None:
        if (
            self._curr
            and self._curr.token_type == TokenType.TABLE
            and self._next
            and self._next.token_type == TokenType.L_PAREN
        ):
            self._advance(2)
            operator = self._parse_table_operator_inner()
            self._match_r_paren()
            return self._parse_teradata_table_from_operator(
                operator, table_keyword=True, **kwargs
            )

        if self._curr and self._next and self._next.token_type == TokenType.L_PAREN:
            name = self._curr.text.upper()
            if name == "XMLTABLE":
                self._advance()
                self._match(TokenType.L_PAREN)
                xml_table = self._parse_xml_table()
                self._match_r_paren()
                return self._parse_teradata_table_from_operator(xml_table, **kwargs)
            if name in self.TABLE_OPERATORS:
                self._advance()
                return self._parse_teradata_table_from_operator(
                    self._parse_table_operator(name), **kwargs
                )

        table = super()._parse_table(*args, **kwargs)
        if self._curr and self._curr.text.upper() == "LOGGING":
            return table
        return self._parse_table_suffix(table)

    def _parse_table_operator_inner(self) -> exp.TableOperator:
        name = self._curr.text.upper()
        return self._parse_table_operator(name, consume_name=True)

    def _parse_table_operator(self, name: str, consume_name: bool = False) -> exp.TableOperator:
        name = name.upper()
        if consume_name and self._curr and self._curr.text.upper() == name:
            self._advance()
        self._match(TokenType.L_PAREN)
        if name in self.RAW_TABLE_OPERATOR_BODIES:
            body = self._parse_teradata_operator_raw_body()
            self._match_r_paren()
            return self.expression(exp.TableOperator(this=name, expression=body))
        if consume_name and name in ("STRTOK_SPLIT_TO_TABLE", "REGEXP_SPLIT_TO_TABLE"):
            expressions = self._parse_csv(self._parse_expression)
            self._match_r_paren()
            returns = None
            if self._match_text_seq("RETURNS"):
                columns = self._parse_wrapped(lambda: self._parse_csv(self._parse_field_def))
                returns = self.expression(exp.Schema(expressions=columns))
            return self.expression(
                exp.TableOperator(
                    this=name,
                    expressions=expressions,
                    returns=returns,
                )
            )
        on_clauses: list[exp.Expr] = []
        using = None
        args: list[exp.Expr] = []
        returns = None
        while self._curr and self._curr.token_type != TokenType.R_PAREN:
            if (
                self._curr
                and self._next
                and self._next.token_type == TokenType.L_PAREN
                and (
                    self._curr.text.upper() == name
                    or self._curr.text.upper() in self.TABLE_OPERATORS
                    or self._curr.text.upper()
                    in ("STRTOK_SPLIT_TO_TABLE", "REGEXP_SPLIT_TO_TABLE")
                )
            ):
                func = self._parse_function(optional_parens=False)
                if func:
                    args.append(func)
                    if self._match_text_seq("RETURNS"):
                        columns = self._parse_wrapped(
                            lambda: self._parse_csv(self._parse_field_def)
                        )
                        returns = self.expression(exp.Schema(expressions=columns))
                    continue
            if self._match(TokenType.ON):
                on_clauses.append(self._parse_teradata_operator_on())
                continue
            if self._match(TokenType.USING):
                using = self._parse_teradata_operator_using_clause()
                continue
            if self._match_text_seq("RETURNS"):
                self._match(TokenType.L_PAREN)
                columns = self._parse_csv(self._parse_field_def)
                self._match_r_paren()
                returns = self.expression(exp.Schema(expressions=columns))
                continue
            clause = self._parse_teradata_operator_clause()
            if clause:
                args.append(clause)
                self._match(TokenType.COMMA)
                continue
            break
        self._match_r_paren()
        return self.expression(
            exp.TableOperator(
                this=name,
                expression=on_clauses[0] if on_clauses else None,
                using=using,
                expressions=on_clauses[1:] or args or None,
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
            anchor = False
            by = None
            if self._match_text_seq("BY"):
                if self._match_text_seq("ANCHOR", "PERIOD"):
                    anchor = True
                    by = self._parse_var(any_token=True)
                else:
                    by = self._parse_expression()
            elif self._match_text_seq("ANCHOR"):
                anchor = True
                if self._match_text_seq("PERIOD"):
                    by = self._parse_var(any_token=True)
            table = self.expression(
                exp.Expand(this=table, expression=expression, alias=alias, by=by, anchor=anchor)
            )
        return table

    def _parse_table_sample(self, as_modifier: bool = False) -> exp.TableSample | None:
        if self._match(TokenType.TABLE_SAMPLE, advance=False):
            index = self._index
            self._advance()
            methods: list[str] = []
            expressions: list[exp.Expr] = []
            if self._match_text_seq("WITH", "REPLACEMENT"):
                methods.append("WITH REPLACEMENT")
            if self._match_text_seq("RANDOMIZED", "ALLOCATION"):
                methods.append("RANDOMIZED ALLOCATION")
            if self._match_text_seq("WHEN"):
                methods.append("WHEN")
                while True:
                    if expressions and not self._match_text_seq("WHEN"):
                        break
                    condition = self._parse_disjunction()
                    self._match_text_seq("THEN")
                    values = self._parse_csv(self._parse_primary) or []
                    if condition:
                        expressions.extend([condition, *values])
                if self._match_text_seq("ELSE"):
                    else_value = self._parse_primary()
                    if else_value:
                        expressions.append(else_value)
                self._match_text_seq("END")
            elif not methods:
                expressions.extend(self._parse_csv(self._parse_primary) or [])
            else:
                expressions.extend(self._parse_csv(self._parse_primary) or [])
            method = " ".join(methods) if methods else None
            if method or expressions:
                return self.expression(
                    exp.TableSample(method=method, expressions=expressions or None)
                )
            self._retreat(index)
        return super()._parse_table_sample(as_modifier=as_modifier)

    def _parse_case_n(self) -> exp.CaseN:
        expressions: list[exp.Expr] = []
        no_case = False
        unknown = False
        while self._curr and self._curr.token_type != TokenType.R_PAREN:
            if self._match_text_seq("NO", "CASE", "OR", "UNKNOWN"):
                no_case = True
                unknown = True
            elif self._match_text_seq("NO", "CASE"):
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
        if self._match(TokenType.ON):
            if self._match_text_seq("MEETS", "OR", "OVERLAPS"):
                on = "MEETS OR OVERLAPS"
            elif self._match_texts(("MEETS", "OVERLAPS")):
                on = self._prev.text.upper()
        return self.expression(exp.NormalizeClause(this=on))

    def _parse_partition_and_order(
        self,
    ) -> tuple[list[exp.Expr], exp.Expr | None]:
        partition = self._parse_partition_by()
        order = None
        if self._match(TokenType.ORDER_BY):
            expressions: list[exp.Expr] = []
            while True:
                ordered = self._parse_ordered()
                if ordered:
                    expressions.append(ordered)
                if self._match_text_seq("RESET", "WHEN"):
                    self._td_window_reset = self._parse_disjunction()
                    break
                if not self._match(TokenType.COMMA):
                    break
            order = self.expression(exp.Order(expressions=expressions))
        return partition, order

    def _parse_window_reset(self) -> exp.Expr | None:
        reset = getattr(self, "_td_window_reset", None)
        self._td_window_reset = None
        return reset

    def _parse_teradata_window_spec(self, kind: str) -> exp.WindowSpec:
        if self._match(TokenType.BETWEEN):
            start = self._parse_window_spec()
            end = self._parse_window_spec() if self._match(TokenType.AND) else {}
            return self.expression(
                exp.WindowSpec(
                    kind=kind,
                    start=start["value"],
                    start_side=start["side"],
                    end=end.get("value"),
                    end_side=end.get("side"),
                )
            )

        start_value = (
            "UNBOUNDED"
            if self._match_text_seq("UNBOUNDED")
            else "CURRENT ROW"
            if self._match_text_seq("CURRENT", "ROW")
            else self._parse_bitwise()
        )
        start_side = self._prev.text if self._match_texts(self.WINDOW_SIDES) else None
        return self.expression(
            exp.WindowSpec(kind=kind, start=start_value, start_side=start_side)
        )

    def _parse_window_spec(self) -> dict[str, str | exp.Expr | None]:
        self._match(TokenType.BETWEEN)
        if self._match_text_seq("UNBOUNDED"):
            value: str | exp.Expr = "UNBOUNDED"
        elif self._match_text_seq("CURRENT", "ROW"):
            value = "CURRENT ROW"
        else:
            value = self._parse_bitwise() or ""

        side = self._prev.text if self._match_texts(self.WINDOW_SIDES) else None
        return {"value": value, "side": side}

    def _parse_window(self, this: exp.Expr | None, alias: bool = False) -> exp.Expr | None:
        self._td_window_reset = None
        func = this
        comments = func.comments if isinstance(func, exp.Expr) else None

        if self._match_text_seq("WITHIN", "GROUP"):
            order = self._parse_wrapped(self._parse_order)
            this = self.expression(exp.WithinGroup(this=this, expression=order))

        if self._match_pair(TokenType.FILTER, TokenType.L_PAREN):
            self._match(TokenType.WHERE)
            this = self.expression(
                exp.Filter(this=this, expression=self._parse_where(skip_where_token=True))
            )
            self._match_r_paren()

        if isinstance(this, exp.AggFunc):
            ignore_respect = this.find(exp.IgnoreNulls, exp.RespectNulls)
            if ignore_respect and ignore_respect is not this:
                ignore_respect.replace(ignore_respect.this)
                this = self.expression(ignore_respect.__class__(this=this))

        this = self._parse_respect_or_ignore_nulls(this)

        if alias:
            over = None
            self._match(TokenType.ALIAS)
        elif not self._match_set(self.WINDOW_BEFORE_PAREN_TOKENS):
            return this
        else:
            over = self._prev.text.upper()

        if comments and isinstance(func, exp.Expr):
            func.pop_comments()

        if not self._match(TokenType.L_PAREN):
            return self.expression(
                exp.Window(this=this, alias=self._parse_id_var(False), over=over),
                comments=comments,
            )

        window_alias = self._parse_id_var(any_token=False, tokens=self.WINDOW_ALIAS_TOKENS)
        first: bool | None = True if self._match(TokenType.FIRST) else None
        if self._match_text_seq("LAST"):
            first = False

        partition, order = self._parse_partition_and_order()
        reset = self._parse_window_reset()

        kind = (
            self._match_set((TokenType.ROWS, TokenType.RANGE)) or self._match_text_seq("GROUPS")
        ) and self._prev.text

        spec = None
        if kind:
            if self._match(TokenType.BETWEEN):
                start = self._parse_window_spec()
                end = self._parse_window_spec() if self._match(TokenType.AND) else {}
                exclude = (
                    self._parse_var_from_options(self.WINDOW_EXCLUDE_OPTIONS)
                    if self._match_text_seq("EXCLUDE")
                    else None
                )
                spec = self.expression(
                    exp.WindowSpec(
                        kind=kind,
                        start=start["value"],
                        start_side=start["side"],
                        end=end.get("value"),
                        end_side=end.get("side"),
                        exclude=exclude,
                    )
                )
            else:
                spec = self._parse_teradata_window_spec(kind)

        self._match_r_paren()

        window = self.expression(
            exp.Window(
                this=this,
                partition_by=partition,
                order=order,
                spec=spec,
                alias=window_alias,
                over=over,
                first=first,
                reset=reset,
            ),
            comments=comments,
        )

        if self._match_set(self.WINDOW_BEFORE_PAREN_TOKENS, advance=False):
            return self._parse_window(window, alias=alias)

        return window
