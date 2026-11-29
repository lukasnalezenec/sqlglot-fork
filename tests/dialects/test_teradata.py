from sqlglot import ErrorLevel, UnsupportedError, exp, parse_one
from sqlglot.parser import logger as parser_logger
from tests.dialects.test_dialect import Validator


class TestTeradata(Validator):
    dialect = "teradata"

    def parse_teradata(self, sql, **kwargs):
        return parse_one(sql, read=self.dialect, **kwargs)

    def assert_structured_ast(self, expression, *, allow_command=False):
        if allow_command:
            return
        self.assertNotIsInstance(expression, exp.Command)
        self.assertIsNone(expression.find(exp.Command))

    def structured_statement(self, sql, node_type, write_sql=None):
        expression = self.validate_identity(sql, write_sql)
        self.assertIsInstance(expression, node_type)
        return expression

    def validate_identity(
        self,
        sql,
        write_sql=None,
        pretty=False,
        check_command_warning=False,
        identify=False,
        allow_command=False,
    ):
        if check_command_warning:
            with self.assertLogs(parser_logger) as cm:
                expression = self.parse_teradata(sql)
                assert f"'{sql[:100]}' contains unsupported syntax" in cm.output[0]
        else:
            expression = self.parse_teradata(sql)

        if not check_command_warning and not allow_command:
            self.assert_structured_ast(expression)

        self.assertEqual(
            write_sql or sql,
            expression.sql(dialect=self.dialect, pretty=pretty, identify=identify),
        )
        return expression

    def validate_all(
        self,
        sql,
        read=None,
        write=None,
        pretty=False,
        identify=False,
        allow_command=False,
    ):
        expression = self.parse_teradata(sql)
        if not allow_command:
            self.assert_structured_ast(expression)

        for read_dialect, read_sql in (read or {}).items():
            with self.subTest(f"{read_dialect} -> {sql}"):
                read_expression = parse_one(read_sql, read_dialect)
                if read_dialect == self.dialect and not allow_command:
                    self.assert_structured_ast(read_expression)
                self.assertEqual(
                    read_expression.sql(
                        self.dialect,
                        unsupported_level=ErrorLevel.IGNORE,
                        pretty=pretty,
                        identify=identify,
                    ),
                    sql,
                )

        for write_dialect, write_sql in (write or {}).items():
            with self.subTest(f"{sql} -> {write_dialect}"):
                if write_sql is UnsupportedError:
                    with self.assertRaises(UnsupportedError):
                        expression.sql(write_dialect, unsupported_level=ErrorLevel.RAISE)
                else:
                    self.assertEqual(
                        expression.sql(
                            write_dialect,
                            unsupported_level=ErrorLevel.IGNORE,
                            pretty=pretty,
                            identify=identify,
                        ),
                        write_sql,
                    )

    def test_teradata(self):
        self.validate_all(
            "RANDOM(l, u)",
            write={
                "": "(u - l) * RAND() + l",
                "teradata": "RANDOM(l, u)",
            },
        )
        self.validate_identity("TO_NUMBER(expr, fmt, nlsparam)")
        self.validate_identity("SELECT TOP 10 * FROM tbl")
        self.validate_identity("SELECT * FROM tbl SAMPLE 5")
        self.validate_identity(
            "SELECT * FROM tbl SAMPLE 0.33, .25, .1",
            "SELECT * FROM tbl SAMPLE 0.33, 0.25, 0.1",
        )

        self.validate_all(
            "DATABASE tduser",
            read={
                "databricks": "USE tduser",
            },
            write={
                "databricks": "USE tduser",
                "teradata": "DATABASE tduser",
            },
        )

        self.validate_identity("SELECT 0x1d", "SELECT X'1d'")
        self.validate_identity("SELECT X'1D'", "SELECT X'1D'")
        self.validate_identity("SELECT x'1d'", "SELECT X'1d'")

        self.validate_identity("RENAME TABLE emp TO employee").assert_is(exp.RenameStatement)

    def test_translate(self):
        self.validate_identity("TRANSLATE(x USING LATIN_TO_UNICODE)")
        self.validate_identity("TRANSLATE(x USING LATIN_TO_UNICODE WITH ERROR)")

    def test_locking(self):
        self.validate_identity("LOCKING ROW FOR ACCESS SELECT * FROM table1")
        self.validate_identity("LOCKING TABLE table1 FOR ACCESS SELECT col1, col2 FROM table1")
        self.validate_identity("LOCKING ROW FOR SHARE SELECT * FROM table1")
        self.validate_identity("LOCKING DATABASE db1 FOR READ SELECT * FROM table1")
        self.validate_identity("LOCKING ROW FOR EXCLUSIVE SELECT * FROM table1")
        self.validate_identity("LOCKING VIEW view1 FOR ACCESS SELECT * FROM view1")

        # Test with more complex SELECT statements
        self.validate_identity(
            "LOCKING ROW FOR ACCESS SELECT col1, col2 FROM table1 WHERE col1 > 10"
        )
        self.validate_identity(
            "LOCKING TABLE table1 FOR ACCESS SELECT * FROM table1 JOIN table2 ON table1.id = table2.id"
        )

        # Test that it still works in CREATE VIEW context (regression test)
        self.validate_identity(
            "CREATE VIEW view_b AS LOCKING ROW FOR ACCESS SELECT COL1, COL2 FROM table_b"
        )

    def test_update(self):
        self.validate_all(
            "UPDATE A FROM schema.tableA AS A, (SELECT col1 FROM schema.tableA GROUP BY col1) AS B SET col2 = '' WHERE A.col1 = B.col1",
            write={
                "teradata": "UPDATE A FROM schema.tableA AS A, (SELECT col1 FROM schema.tableA GROUP BY col1) AS B SET col2 = '' WHERE A.col1 = B.col1",
                "mysql": "UPDATE A JOIN `schema`.tableA AS A ON TRUE JOIN (SELECT col1 FROM `schema`.tableA GROUP BY col1) AS B ON TRUE SET A.col2 = '' WHERE A.col1 = B.col1",
            },
        )

    def test_statistics(self):
        self.validate_identity("COLLECT STATISTICS ON tbl INDEX(col)").assert_is(
            exp.CollectStatistics
        )
        self.validate_identity("COLLECT STATS ON tbl COLUMNS(col)").assert_is(exp.CollectStatistics)
        self.validate_identity("COLLECT STATS COLUMNS(col) ON tbl").assert_is(exp.CollectStatistics)
        self.validate_identity("HELP STATISTICS personel.employee").assert_is(exp.HelpStatement)
        self.validate_identity("HELP STATISTICS personnel.employee FROM my_qcd").assert_is(
            exp.HelpStatement
        )

    def test_create(self):
        self.validate_identity(
            "REPLACE VIEW view_b (COL1, COL2) AS LOCKING ROW FOR ACCESS SELECT COL1, COL2 FROM table_b",
            "CREATE OR REPLACE VIEW view_b (COL1, COL2) AS LOCKING ROW FOR ACCESS SELECT COL1, COL2 FROM table_b",
        )
        self.validate_identity(
            "REPLACE VIEW view_b (COL1, COL2) AS LOCKING ROW FOR ACCESS SELECT COL1, COL2 FROM table_b",
            "CREATE OR REPLACE VIEW view_b (COL1, COL2) AS LOCKING ROW FOR ACCESS SELECT COL1, COL2 FROM table_b",
        )
        self.validate_identity("CREATE TABLE x (y INT) PRIMARY INDEX (y) PARTITION BY y INDEX (y)")
        self.validate_identity("CREATE TABLE x (y INT) PARTITION BY y INDEX (y)")
        self.validate_identity(
            "CREATE MULTISET VOLATILE TABLE my_table (id INT) PRIMARY INDEX (id) ON COMMIT PRESERVE ROWS"
        )
        self.validate_identity(
            "CREATE SET VOLATILE TABLE my_table (id INT) PRIMARY INDEX (id) ON COMMIT DELETE ROWS"
        )
        self.validate_identity(
            "CREATE TABLE a (b INT) PRIMARY INDEX (y) PARTITION BY RANGE_N(b BETWEEN 'a', 'b' AND 'c' EACH '1')"
        )
        self.validate_identity(
            "CREATE TABLE a (b INT) PARTITION BY RANGE_N(b BETWEEN 0, 1 AND 2 EACH 1)"
        )
        self.validate_identity(
            "CREATE TABLE a (b INT) PARTITION BY RANGE_N(b BETWEEN *, 1 AND * EACH b) INDEX (a)"
        )
        self.validate_identity(
            "CREATE TABLE a, NO FALLBACK PROTECTION, NO LOG, NO JOURNAL, CHECKSUM=ON, NO MERGEBLOCKRATIO, BLOCKCOMPRESSION=ALWAYS (a INT)"
        )
        self.validate_identity(
            "CREATE TABLE a, NO FALLBACK PROTECTION, NO LOG, NO JOURNAL, CHECKSUM=ON, NO MERGEBLOCKRATIO, BLOCKCOMPRESSION=ALWAYS (a INT)"
        )
        self.validate_identity(
            "CREATE TABLE a, WITH JOURNAL TABLE=x.y.z, CHECKSUM=OFF, MERGEBLOCKRATIO=1, DATABLOCKSIZE=10 KBYTES (a INT)"
        )
        self.validate_identity(
            "CREATE TABLE a, BEFORE JOURNAL, AFTER JOURNAL, FREESPACE=1, DEFAULT DATABLOCKSIZE, BLOCKCOMPRESSION=DEFAULT (a INT)"
        )
        self.validate_identity(
            "CREATE TABLE a, DUAL JOURNAL, DUAL AFTER JOURNAL, MERGEBLOCKRATIO=1 PERCENT, DATABLOCKSIZE=10 KILOBYTES (a INT)"
        )
        self.validate_identity(
            "CREATE TABLE a, DUAL BEFORE JOURNAL, LOCAL AFTER JOURNAL, MAXIMUM DATABLOCKSIZE, BLOCKCOMPRESSION=AUTOTEMP(c1 INT) (a INT)"
        )
        self.validate_identity(
            "CREATE VOLATILE MULTISET TABLE a, NOT LOCAL AFTER JOURNAL, FREESPACE=1 PERCENT, DATABLOCKSIZE=10 BYTES, WITH NO CONCURRENT ISOLATED LOADING FOR ALL (a INT)"
        )
        self.validate_identity(
            "CREATE VOLATILE SET TABLE example1 AS (SELECT col1, col2, col3 FROM table1) WITH DATA PRIMARY INDEX (col1) ON COMMIT PRESERVE ROWS"
        )
        self.validate_identity(
            "CREATE SET GLOBAL TEMPORARY TABLE a, NO BEFORE JOURNAL, NO AFTER JOURNAL, MINIMUM DATABLOCKSIZE, BLOCKCOMPRESSION=NEVER (a INT)"
        )
        self.validate_all(
            """
            CREATE SET TABLE test, NO FALLBACK, NO BEFORE JOURNAL, NO AFTER JOURNAL,
            CHECKSUM = DEFAULT (x INT, y INT, z CHAR(30), a INT, b DATE, e INT)
            PRIMARY INDEX (a),
            INDEX(x, y)
            """,
            write={
                "teradata": "CREATE SET TABLE test, NO FALLBACK, NO BEFORE JOURNAL, NO AFTER JOURNAL, CHECKSUM=DEFAULT (x INT, y INT, z CHAR(30), a INT, b DATE, e INT) PRIMARY INDEX (a) INDEX (x, y)",
            },
        )
        self.validate_all(
            "REPLACE VIEW a AS (SELECT b FROM c)",
            write={"teradata": "CREATE OR REPLACE VIEW a AS (SELECT b FROM c)"},
        )
        self.validate_all(
            "CREATE VOLATILE TABLE a",
            write={
                "teradata": "CREATE VOLATILE TABLE a",
                "bigquery": "CREATE TABLE a",
                "clickhouse": "CREATE TABLE a",
                "databricks": "CREATE TABLE a",
                "drill": "CREATE TABLE a",
                "duckdb": "CREATE TABLE a",
                "hive": "CREATE TABLE a",
                "mysql": "CREATE TABLE a",
                "oracle": "CREATE TABLE a",
                "postgres": "CREATE TABLE a",
                "presto": "CREATE TABLE a",
                "redshift": "CREATE TABLE a",
                "snowflake": "CREATE TABLE a",
                "spark": "CREATE TABLE a",
                "sqlite": "CREATE TABLE a",
                "starrocks": "CREATE TABLE a",
                "tableau": "CREATE TABLE a",
                "trino": "CREATE TABLE a",
                "tsql": "CREATE TABLE a",
            },
        )
        self.validate_identity(
            "CREATE TABLE db.foo (id INT NOT NULL, valid_date DATE FORMAT 'YYYY-MM-DD', measurement INT COMPRESS)"
        )
        self.validate_identity(
            "CREATE TABLE db.foo (id INT NOT NULL, valid_date DATE FORMAT 'YYYY-MM-DD', measurement INT COMPRESS (1, 2, 3))"
        )
        self.validate_identity(
            "CREATE TABLE db.foo (id INT NOT NULL, valid_date DATE FORMAT 'YYYY-MM-DD' COMPRESS (CAST('9999-09-09' AS DATE)), measurement INT)"
        )

    def test_insert(self):
        self.validate_all(
            "INS INTO x SELECT * FROM y", write={"teradata": "INSERT INTO x SELECT * FROM y"}
        )

    def test_mod(self):
        self.validate_all("a MOD b", write={"teradata": "a MOD b", "mysql": "a % b"})

    def test_power(self):
        self.validate_all("a ** b", write={"teradata": "a ** b", "mysql": "POWER(a, b)"})

    def test_abbrev(self):
        self.validate_identity("a LT b", "a < b")
        self.validate_identity("a LE b", "a <= b")
        self.validate_identity("a GT b", "a > b")
        self.validate_identity("a GE b", "a >= b")
        self.validate_identity("a ^= b", "a <> b")
        self.validate_identity("a NE b", "a <> b")
        self.validate_identity("a NOT= b", "a <> b")
        self.validate_identity("a EQ b", "a = b")
        self.validate_identity("SEL a FROM b", "SELECT a FROM b")
        self.validate_identity(
            "SELECT col1, col2 FROM dbc.table1 WHERE col1 EQ 'value1' MINUS SELECT col1, col2 FROM dbc.table2",
            "SELECT col1, col2 FROM dbc.table1 WHERE col1 = 'value1' EXCEPT SELECT col1, col2 FROM dbc.table2",
        )
        self.validate_identity("UPD a SET b = 1", "UPDATE a SET b = 1")
        self.validate_identity("DEL FROM a", "DELETE FROM a")

    def test_datatype(self):
        self.validate_all(
            "CREATE TABLE z (a ST_GEOMETRY(1))",
            write={
                "teradata": "CREATE TABLE z (a ST_GEOMETRY(1))",
                "redshift": "CREATE TABLE z (a GEOMETRY(1))",
            },
        )

        self.validate_identity("CREATE TABLE z (a SYSUDTLIB.INT)")

    def test_cast(self):
        self.validate_all(
            "CAST('1992-01' AS DATE FORMAT 'YYYY-DD')",
            read={
                "bigquery": "CAST('1992-01' AS DATE FORMAT 'YYYY-DD')",
            },
            write={
                "teradata": "CAST('1992-01' AS DATE FORMAT 'YYYY-DD')",
                "bigquery": "PARSE_DATE('%Y-%d', '1992-01')",
                "databricks": "TO_DATE('1992-01', 'yyyy-dd')",
                "mysql": "STR_TO_DATE('1992-01', '%Y-%d')",
                "spark": "TO_DATE('1992-01', 'yyyy-dd')",
                "": "STR_TO_DATE('1992-01', '%Y-%d')",
            },
        )
        self.validate_identity("CAST('1992-01' AS FORMAT 'YYYY-DD')")

        self.validate_all(
            "TRYCAST('-2.5' AS DECIMAL(5, 2))",
            read={
                "snowflake": "TRY_CAST('-2.5' AS DECIMAL(5, 2))",
            },
            write={
                "snowflake": "TRY_CAST('-2.5' AS DECIMAL(5, 2))",
                "teradata": "TRYCAST('-2.5' AS DECIMAL(5, 2))",
            },
        )

    def test_format_override(self):
        # Teradata column format overrides use the `(FORMAT <format_string>)` syntax.
        # https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/SQL-Data-Types-and-Literals/Data-Type-Formats-and-Format-Phrases/FORMAT
        self.validate_identity("SELECT ('a' || 'b') (FORMAT '...')")
        self.validate_identity("SELECT Col1 (FORMAT '+9999') FROM Test1")
        self.validate_identity("SELECT date_col (FORMAT 'YYYY-MM-DD') FROM t")
        self.validate_identity(
            "SELECT CAST(Col1 AS INTEGER) FROM Test1",
            "SELECT CAST(Col1 AS INT) FROM Test1",
        )

    def test_time(self):
        self.validate_identity("CAST(CURRENT_TIMESTAMP(6) AS TIMESTAMP WITH TIME ZONE)")

        self.validate_all(
            "CURRENT_TIMESTAMP",
            read={
                "teradata": "CURRENT_TIMESTAMP",
                "snowflake": "CURRENT_TIMESTAMP()",
            },
        )

        self.validate_all(
            "SELECT '2023-01-01' + INTERVAL '5' YEAR",
            read={
                "teradata": "SELECT '2023-01-01' + INTERVAL '5' YEAR",
                "snowflake": "SELECT DATEADD(YEAR, 5, '2023-01-01')",
            },
        )
        self.validate_all(
            "SELECT '2023-01-01' - INTERVAL '5' YEAR",
            read={
                "teradata": "SELECT '2023-01-01' - INTERVAL '5' YEAR",
                "snowflake": "SELECT DATEADD(YEAR, -5, '2023-01-01')",
            },
        )
        self.validate_all(
            "SELECT '2023-01-01' - INTERVAL '5' YEAR",
            read={
                "teradata": "SELECT '2023-01-01' - INTERVAL '5' YEAR",
                "sqlite": "SELECT DATE_SUB('2023-01-01', 5, YEAR)",
            },
        )
        self.validate_all(
            "SELECT '2023-01-01' + INTERVAL '5' YEAR",
            read={
                "teradata": "SELECT '2023-01-01' + INTERVAL '5' YEAR",
                "sqlite": "SELECT DATE_SUB('2023-01-01', -5, YEAR)",
            },
        )
        self.validate_all(
            "SELECT INTERVAL '1' QUARTER",
            read={
                "teradata": "SELECT INTERVAL '1' QUARTER",
                "snowflake": "SELECT INTERVAL '1' QUARTER",
            },
        )
        self.validate_all(
            "SELECT INTERVAL '1' WEEK",
            read={
                "teradata": "SELECT INTERVAL '1' WEEK",
                "snowflake": "SELECT INTERVAL '1' WEEK",
            },
        )
        self.validate_all(
            "SELECT '2023-01-01' + INTERVAL '5' QUARTER",
            read={
                "teradata": "SELECT '2023-01-01' + INTERVAL '5' QUARTER",
                "snowflake": "SELECT DATEADD(QUARTER, 5, '2023-01-01')",
            },
        )
        self.validate_all(
            "SELECT '2023-01-01' + INTERVAL '5' WEEK",
            read={
                "teradata": "SELECT '2023-01-01' + INTERVAL '5' WEEK",
                "snowflake": "SELECT DATEADD(WEEK, 5, '2023-01-01')",
            },
        )
        self.validate_all(
            "CAST(TO_CHAR(x, 'Q') AS INT)",
            read={
                "teradata": "CAST(TO_CHAR(x, 'Q') AS INT)",
                "snowflake": "DATE_PART(QUARTER, x)",
                "bigquery": "EXTRACT(QUARTER FROM x)",
            },
        )
        self.validate_all(
            "EXTRACT(MONTH FROM x)",
            read={
                "teradata": "EXTRACT(MONTH FROM x)",
                "snowflake": "DATE_PART(MONTH, x)",
                "bigquery": "EXTRACT(MONTH FROM x)",
            },
        )
        self.validate_all(
            "CAST(TO_CHAR(x, 'Q') AS INT)",
            read={
                "snowflake": "quarter(x)",
                "teradata": "CAST(TO_CHAR(x, 'Q') AS INT)",
            },
        )

    def test_query_band(self):
        self.validate_identity("SET QUERY_BAND = 'app=myapp;' FOR SESSION")
        self.validate_identity("SET QUERY_BAND = 'app=myapp;user=john;' FOR TRANSACTION")
        self.validate_identity("SET QUERY_BAND = 'priority=high;' UPDATE FOR SESSION")
        self.validate_identity("SET QUERY_BAND = 'workload=batch;' UPDATE FOR TRANSACTION")
        self.validate_identity("SET QUERY_BAND = 'org=Finance;report=Fin123;' FOR SESSION")
        self.validate_identity("SET QUERY_BAND = NONE FOR SESSION")
        self.validate_identity("SET QUERY_BAND = NONE FOR SESSION VOLATILE")
        self.validate_identity("SET QUERY_BAND = 'priority=high;' UPDATE FOR SESSION VOLATILE")
        self.validate_identity(
            "SET QUERY_BAND = 'NONE' FOR SESSION"
        )  # quoted NONE should remain quoted
        self.validate_identity("SET QUERY_BAND = '' FOR SESSION")

    def test_validtime(self):
        employee = self.validate_identity(
            "CREATE MULTISET TABLE employee (eid INT NOT NULL, ename VARCHAR(50) NOT NULL, job_duration PERIOD(DATE) NOT NULL AS VALIDTIME) PRIMARY INDEX (eid)"
        )
        column = employee.this.expressions[2]
        self.assertIsInstance(column, exp.ColumnDef)
        self.assertIsInstance(column.constraints[-1].kind, exp.TemporalColumnConstraint)
        self.assertEqual(column.constraints[-1].kind.text("this"), "VALIDTIME")

        self.validate_identity(
            "CREATE TABLE t (a PERIOD(DATE) NOT NULL VALIDTIME)",
            "CREATE TABLE t (a PERIOD(DATE) NOT NULL AS VALIDTIME)",
        )
        self.validate_identity(
            "CREATE TABLE t (id INT NOT NULL, vt PERIOD(DATE) NOT NULL AS VALIDTIME, tt PERIOD(TIMESTAMP(6) WITH TIME ZONE) NOT NULL AS TRANSACTIONTIME, SEQUENCED VALIDTIME AND NONSEQUENCED TRANSACTIONTIME PRIMARY KEY (id))"
        )
        self.validate_identity(
            "CREATE TABLE t (a PERIOD(TIMESTAMP(6) WITH TIME ZONE) NOT NULL AS TRANSACTIONTIME)"
        )

        derived = self.validate_identity(
            "CREATE MULTISET TABLE employee (eid INT NOT NULL, job_start DATE NOT NULL, job_end DATE NOT NULL, PERIOD FOR job_dur (job_start, job_end) AS VALIDTIME, PRIMARY KEY (eid, job_dur WITHOUT OVERLAPS)) PRIMARY INDEX (eid)"
        )
        self.assertIsInstance(derived.this.expressions[3], exp.DerivedPeriod)
        primary_key = derived.this.expressions[4]
        self.assertIsInstance(primary_key, exp.PrimaryKey)
        self.assertIsInstance(primary_key.expressions[1], exp.WithoutOverlaps)

        self.validate_identity(
            "CREATE TABLE policy (policy_id INT, policy_begin DATE NOT NULL, policy_end DATE NOT NULL, PERIOD FOR policy_duration (policy_begin, policy_end))"
        )
        self.validate_identity(
            "CREATE TABLE t (id INT, PERIOD FOR policy_duration (policy_begin, policy_end) AS TRANSACTIONTIME)"
        )

        sequenced = self.validate_identity(
            "CREATE TABLE t (id INT NOT NULL, CONSTRAINT pk SEQUENCED VALIDTIME PRIMARY KEY (id))"
        )
        self.assertIsInstance(sequenced.this.expressions[1].expressions[0], exp.TemporalConstraint)

        self.validate_identity("CREATE TABLE t (id INT NOT NULL, CURRENT VALIDTIME UNIQUE (id))")
        unique = self.validate_identity(
            "CREATE TABLE t (id INT NOT NULL, UNIQUE (id WITHOUT OVERLAPS))"
        )
        self.assertIsInstance(unique.this.expressions[1].this.expressions[0], exp.WithoutOverlaps)
        self.validate_identity(
            "CREATE TABLE t (id INT NOT NULL, SEQUENCED VALIDTIME UNIQUE (id WITHOUT OVERLAPS))"
        )
        self.validate_identity(
            "CREATE TABLE t (dept_id INT, NONSEQUENCED VALIDTIME FOREIGN KEY (dept_id) REFERENCES dept (dept_id))"
        )
        self.validate_identity(
            "CREATE TABLE t (id INT NOT NULL, NONSEQUENCED TRANSACTIONTIME AND CURRENT VALIDTIME UNIQUE (id))"
        )
        self.validate_identity("CREATE TABLE t (id INT NOT NULL, VALIDTIME PRIMARY KEY (id))")
        self.validate_identity(
            "CREATE TABLE t (a PERIOD(DATE) NOT NULL FORMAT 'YYYY-MM-DD' AS VALIDTIME)"
        )
        self.validate_identity("CREATE TABLE t (sequenced INT, validtime INT)")

        added = self.validate_identity(
            "ALTER TABLE t ADD job_duration PERIOD(DATE) NOT NULL AS VALIDTIME"
        )
        self.assertIsInstance(added, exp.Alter)
        self.assertNotIn("COLUMN", added.sql(dialect="teradata"))

        self.validate_identity(
            "ALTER TABLE t ADD PERIOD FOR job_dur (job_start, job_end) AS VALIDTIME"
        )
        self.validate_identity("ALTER TABLE t ADD SEQUENCED VALIDTIME PRIMARY KEY (id)")
        self.validate_identity(
            "ALTER TABLE t ADD CONSTRAINT pk SEQUENCED VALIDTIME PRIMARY KEY (id)"
        )

    def test_structured_statements(self):
        structured = self.structured_statement

        structured("SELECT CAST(1 AS BYTEINT)", exp.Select)
        structured("SELECT CAST(1 AS BYTE(8))", exp.Select)
        structured("SELECT CAST(1 AS NUMBER(10, 2))", exp.Select)
        structured("SELECT CAST(1 AS BLOB)", exp.Select)
        structured("SELECT CAST(1 AS CLOB)", exp.Select)
        structured("SELECT CAST(1 AS JSON(100))", exp.Select)
        structured("SELECT CAST(1 AS TIME(6) WITH TIME ZONE)", exp.Select)
        structured("SELECT CAST(1 AS LONG VARCHAR)", exp.Select)
        structured("CREATE TABLE t (a DATASET STORAGE FORMAT AVRO)", exp.Create)
        structured(
            "CREATE TABLE t (a INTEGER ARRAY[10])",
            exp.Create,
            "CREATE TABLE t (a INT ARRAY[10])",
        )
        structured("SELECT CURRENT_TIME", exp.Select)
        structured("SELECT CURRENT_TIME(6)", exp.Select)
        structured("SELECT INTERVAL '1' WEEK", exp.Select)
        structured("SELECT INTERVAL '1' QUARTER", exp.Select)
        structured(
            "CREATE SET TABLE t, NO PRIMARY INDEX (a INT)",
            exp.Create,
            "CREATE SET TABLE t (a INT) NO PRIMARY INDEX",
        )
        structured("DELETE t ALL", exp.Delete)
        structured("DELETE DATABASE db", exp.Delete)
        structured("DELETE t ALL FROM t WHERE a = 1", exp.Delete)
        structured("UPDATE t FROM s SET a = 1", exp.Update)
        structured(
            "UPDATE t SET a = 1 ELSE INSERT INTO t (a) VALUES (1)",
            exp.Upsert,
        )
        structured("INSERT INTO t (a) VALUES (1) LOGGING ERRORS", exp.LoggingErrors)
        structured("SELECT NORMALIZE a, p", exp.Select)
        structured("SELECT NORMALIZE ON OVERLAPS a, p", exp.Select)
        structured("SELECT AND CONSUME TOP 1 * FROM q", exp.Select)
        structured("SELECT BEGIN(p), END(p)", exp.Select)
        structured("SELECT NEW JSON('{}')", exp.Select)
        structured("SELECT p CONTAINS d", exp.Select)
        structured("SELECT p IMMEDIATELY PRECEDES d", exp.Select)
        structured("SELECT CASE_N(a = 1, NO CASE, UNKNOWN)", exp.Select)
        structured("SELECT a (NAMED alias)", exp.Select)
        structured("SELECT a (TITLE 'ttl')", exp.Select)
        structured("SELECT * FROM t SAMPLE WHEN a > 1", exp.Select)
        structured("SELECT * FROM t SAMPLE WITH REPLACEMENT 5", exp.Select)
        structured("SELECT SUM(a) OVER (ORDER BY b RESET WHEN c = 1)", exp.Select)
        structured("SELECT a FROM t GROUP BY TIME (MINUTES(5))", exp.Select)
        structured("SELECT SUM(sal) FROM t GROUP BY dept WITH SUM(sal) BY dept", exp.Select)
        structured("VALIDTIME SELECT a FROM t", exp.TemporalQuery)
        structured("SEQUENCED VALIDTIME SELECT a FROM t", exp.TemporalQuery)
        structured("SELECT * FROM t EXPAND ON pd AS x BY INTERVAL '1' DAY", exp.Select)
        structured(
            "SELECT * FROM READ_NOS(ON (SELECT 1) USING (a = 1))",
            exp.Select,
        )
        structured(
            "SELECT * FROM STRTOK_SPLIT_TO_TABLE(ON t USING (a) RETURNS (b INT))",
            exp.Select,
        )
        structured("BEGIN TRANSACTION", exp.TeradataTransaction)
        structured("END TRANSACTION", exp.TeradataTransaction)
        structured("BT", exp.TeradataTransaction)
        structured("ET", exp.TeradataTransaction)
        structured("BEGIN DECLARE a INT; SELECT a; END", exp.BeginEnd)
        structured("CREATE PROCEDURE p() BEGIN END", exp.Create)
        structured("CREATE FUNCTION f() DETERMINISTIC RETURN a", exp.Create)
        structured("CREATE MACRO m AS (SELECT 1;)", exp.TeradataDdl)
        structured("CREATE DATABASE db AS PERM = 1000000", exp.TeradataDdl)
        structured("CREATE DATABASE db FROM sysdba AS PERM = 1000000", exp.TeradataDdl)
        structured("CREATE USER u AS PERM = 1", exp.TeradataDdl)
        structured("CREATE ROLE r", exp.TeradataDdl)
        structured("CREATE INDEX idx (a) ON t ORDER BY VALUES", exp.TeradataDdl)
        structured("CREATE HASH INDEX h (a) ON t", exp.TeradataDdl)
        structured("CREATE JOIN INDEX j AS SELECT a FROM t", exp.TeradataDdl)
        structured("CREATE TABLE q, QUEUE (a INT)", exp.Create)
        structured("CREATE TABLE t (a INT WITH DEFAULT)", exp.Create)
        structured("DROP STATISTICS ON t", exp.TeradataDdl)
        structured("DROP MACRO m", exp.Drop)
        structured("ALTER TABLE t, FALLBACK", exp.Alter)
        structured("USING (a INT) INSERT INTO t (a) VALUES (a)", exp.UsingModifier)
        structured("ABORT 'msg' WHERE a = 1", exp.AbortStatement)
        structured(
            "LOCKING ROW FOR ACCESS NOWAIT UPDATE t SET a = 1",
            exp.LockingStatement,
        )
        structured("EXPLAIN SELECT 1", exp.ExplainStatement)
        structured("EXPLAIN IN XML SELECT 1", exp.ExplainStatement)
        structured("SHOW TABLE t", exp.DiagnosticStatement)
        structured("CALL p(1)", exp.CallStatement)
        structured("EXECUTE m", exp.ExecuteStatement)
        structured("GIVE db TO u", exp.GiveStatement)
        structured("MODIFY USER u AS PASSWORD = pw", exp.ModifyStatement)
        structured("CHECKPOINT db", exp.CheckpointStatement)
        structured("ECHO '.SET WIDTH 80'", exp.EchoStatement)
        structured("DIAGNOSTIC HELPSTATS ON FOR SESSION", exp.DiagnosticStatement)
        structured("LOGGING ONLINE ARCHIVE ON FOR t", exp.DiagnosticStatement)
        structured(".LOGON tdpid/user,password", exp.Bteq)
        structured(".SET WIDTH 80", exp.Bteq)
        structured(".IF ERRORCODE > 0 THEN .GOTO fail", exp.Bteq)
        structured(".QUIT", exp.Bteq)
        structured("= 2", exp.Bteq)

    def test_plan_implementation(self):
        structured = self.structured_statement

        structured("CREATE TABLE t (a INT) NO FALLBACK", exp.Create)
        structured("REPLACE MACRO m AS (SELECT 1;)", exp.TeradataDdl)
        structured("ALTER TABLE t RENAME a TO b", exp.Alter)
        structured("NONSEQUENCED VALIDTIME UPDATE t SET a = 1", exp.TemporalQuery)
        structured(
            "CREATE PROCEDURE p() BEGIN DECLARE c CURSOR FOR SELECT 1; END",
            exp.Create,
        )
        self.validate_identity(
            "CREATE PROCEDURE p() BEGIN IF a > 0 THEN SELECT 1; END IF; END",
            "CREATE PROCEDURE p() BEGIN IF a > 0 THEN SELECT 1 END IF; END",
        ).assert_is(exp.Create)
        structured("UPDATE t SET a = 1 WHERE CURRENT OF c", exp.Update)
        structured(
            "INSERT INTO t SELECT * FROM s LOGGING ALL ERRORS WITH NO LIMIT",
            exp.LoggingErrors,
        )
        structured("CREATE TYPE addr AS (city VARCHAR(20)) NOT FINAL", exp.TeradataDdl)
        self.validate_identity(
            "CREATE CAST (a AS INT) WITH FUNCTION f(a) AS ASSIGNMENT",
            "CREATE CAST (a AS INT) WITH FUNCTION F(a) AS ASSIGNMENT",
        ).assert_is(exp.TeradataDdl)
        structured("ALTER TABLE t DROP a", exp.Alter)
        structured("EXECUTE IMMEDIATE 'SELECT 1'", exp.ExecuteImmediate)
        structured("ABORT 'msg' FROM t WHERE a = 1", exp.AbortStatement)
        self.validate_identity(
            "CREATE PROCEDURE p() DYNAMIC RESULT SETS 1 BEGIN END",
            "CREATE DYNAMIC RESULT SETS 1 PROCEDURE p() BEGIN END",
        ).assert_is(exp.Create)
        structured("SELECT NORMALIZE ON MEETS OR OVERLAPS a, p FROM t", exp.Select)
        structured(
            "SELECT * FROM t EXPAND ON pd AS expd BY ANCHOR PERIOD MONTH_BEGIN",
            exp.Select,
        )
        self.validate_identity(
            "COLLECT STATISTICS USING SAMPLE ON t COLUMN (a)",
            "COLLECT STATISTICS USING SAMPLE ON t COLUMN AS (a)",
        ).assert_is(exp.CollectStatistics)
        structured(
            "CREATE TRIGGER tr AFTER INSERT ON t REFERENCING NEW ROW AS n FOR EACH ROW (INSERT INTO u VALUES (1);)",
            exp.Create,
        )
        structured("CREATE HASH INDEX hi ON t (a) BY (a) ORDER BY HASH (a)", exp.TeradataDdl)
        structured(
            "CREATE FOREIGN TABLE f, EXTERNAL SECURITY DEFINER (a INT)",
            exp.TeradataDdl,
        )
        self.validate_identity(
            "SEQUENCED VALIDTIME PERIOD (DATE '2020-01-01', DATE '2021-01-01') SELECT * FROM t",
            "SEQUENCED VALIDTIME PERIOD (CAST('2020-01-01' AS DATE), CAST('2021-01-01' AS DATE)) SELECT * FROM t",
        ).assert_is(exp.TemporalQuery)
        self.validate_identity(
            "CREATE PROCEDURE p() BEGIN FOR i IN 1 .. 10 DO SET x = 1; END FOR; END",
            "CREATE PROCEDURE p() BEGIN FOR i IN 1 .. 10 DO SET x = 1 END FOR; END",
        ).assert_is(exp.Create)
        structured(
            "SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL READ UNCOMMITTED",
            exp.Set,
        )
        funcs = self.validate_identity(
            "SELECT NVP('n', 1, 2), HASHROW(a), OREPLACE(s, 'a', 'b'), BITAND(x, y) FROM t"
        )
        self.assertIsInstance(funcs.expressions[0], exp.Nvp)
        self.assertIsInstance(funcs.expressions[1], exp.HashRow)
        self.assertIsInstance(funcs.expressions[2], exp.OReplace)
        self.assertIsInstance(funcs.expressions[3], exp.BitwiseAnd)
