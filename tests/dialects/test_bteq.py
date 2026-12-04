import subprocess
import tempfile
import unittest
from pathlib import Path

from sqlglot import exp
from sqlglot.dialects import bteq
from sqlglot.dialects.bteq import (
    BteqCommand,
    BteqExport,
    BteqGoto,
    BteqIf,
    BteqImport,
    BteqLogon,
    BteqLogoff,
    BteqOs,
    BteqParseError,
    BteqQuit,
    BteqRepeat,
    BteqResubmit,
    BteqRemark,
    BteqSet,
    BteqErrorLevel,
    BteqLabel,
    BteqScript,
    SqlStatement,
    SourceSpan,
)


class TestBteq(unittest.TestCase):
    def test_etl_script_end_to_end(self):
        source = """
.LOGON tdpid/user,secret,acct
.SET WIDTH 200
.SET ERRORLEVEL (3807, 3803) SEVERITY 0
DROP TABLE staging.tmp_load;
.IMPORT VARTEXT ',' FILE=/data/in.csv
.REPEAT *
USING (col1 INTEGER) INSERT INTO staging.tmp_load VALUES (:col1);
.IF ERRORCODE <> 0 THEN .GOTO err_exit
.OS awk '{print $1}' # strip header
.LABEL err_exit
.QUIT ERRORCODE
"""
        script = bteq.parse(source.strip(), on_sql_error="fallback")
        self.assertIsInstance(script, BteqScript)
        kinds = [type(s).__name__ for s in script.statements]
        self.assertIn("BteqLogon", kinds)
        self.assertIn("BteqSet", kinds)
        self.assertIn("BteqErrorLevel", kinds)
        self.assertIn("SqlStatement", kinds)
        self.assertIn("BteqImport", kinds)
        self.assertIn("BteqRepeat", kinds)
        self.assertIn("BteqIf", kinds)
        self.assertIn("BteqOs", kinds)
        self.assertIn("BteqLabel", kinds)
        self.assertIn("BteqQuit", kinds)

        width = next(s for s in script.statements if isinstance(s, BteqSet) and s.name == "WIDTH")
        self.assertEqual(width.args, ("200",))
        self.assertTrue(width.explicit_set)

        err_lvl = next(s for s in script.statements if isinstance(s, BteqErrorLevel))
        self.assertEqual(err_lvl.codes, (3807, 3803))
        self.assertEqual(err_lvl.mode, "SEVERITY")
        self.assertEqual(err_lvl.severity, 0)

        imp = next(s for s in script.statements if isinstance(s, BteqImport))
        self.assertEqual(imp.mode, "VARTEXT")
        self.assertEqual(imp.delimiter, ",")
        self.assertEqual(imp.file, "/data/in.csv")

        rep = next(s for s in script.statements if isinstance(s, BteqRepeat))
        self.assertEqual(rep.count, "*")

        using_stmt = next(
            s
            for s in script.statements
            if isinstance(s, SqlStatement) and s.raw_sql.strip().startswith("USING")
        )
        self.assertIsNone(using_stmt.expr)
        self.assertIsNotNone(using_stmt.parse_error)

        iff = next(s for s in script.statements if isinstance(s, BteqIf))
        self.assertFalse(iff.is_block)
        self.assertIsInstance(iff.then_body[0], BteqGoto)

        os_cmd = next(s for s in script.statements if isinstance(s, BteqOs))
        self.assertIn("awk", os_cmd.command)
        self.assertIn("#", os_cmd.command)

        quit_node = next(s for s in script.statements if isinstance(s, BteqQuit))
        self.assertIsNotNone(quit_node.return_code)

    def test_inline_if_undotted_and_block_if(self):
        inline1 = bteq.parse(".IF ACTIVITYCOUNT = 0 THEN GOTO fail")
        node1 = inline1.statements[0]
        self.assertIsInstance(node1, BteqIf)
        self.assertIsInstance(node1.then_body[0], BteqGoto)
        self.assertEqual(node1.then_body[0].target, "fail")

        inline2 = bteq.parse(".IF ERRORCODE <> 0 THEN QUIT 8")
        node2 = inline2.statements[0]
        self.assertIsInstance(node2.then_body[0], BteqQuit)

        block = bteq.parse(
            """
.IF ACTIVITYCOUNT > 0 THEN
SELECT * FROM db.t;
.EXPORT REPORT FILE=out.txt
.ELSEIF ACTIVITYCOUNT = 0 THEN
.REMARK empty
.ELSE
.QUIT 4
.ENDIF
""".strip()
        )
        bif = block.statements[0]
        self.assertIsInstance(bif, BteqIf)
        self.assertTrue(bif.is_block)
        self.assertEqual(len(bif.then_body), 2)
        self.assertIsInstance(bif.then_body[0], SqlStatement)
        self.assertIsInstance(bif.then_body[1], BteqExport)
        self.assertEqual(len(bif.elifs), 1)
        self.assertIsInstance(bif.elifs[0].body[0], BteqRemark)
        self.assertEqual(len(bif.else_body), 1)
        self.assertIsInstance(bif.else_body[0], BteqQuit)

    def test_if_comments_and_inline_else(self):
        block = bteq.parse(
            ".IF ERRORCODE <> 0 THEN -- failed\n.REMARK x\n.ENDIF -- done\n"
        ).statements[0]
        self.assertIsInstance(block, BteqIf)
        self.assertTrue(block.is_block)

        bteq.parse(".IF 1=1 THEN\n.ENDIF -- trailing comment\n")

        inline_else = bteq.parse(".IF 1=0 THEN\nSEL 1;\n.ELSE .QUIT 1\n.ENDIF").statements[0]
        self.assertEqual(len(inline_else.else_body), 1)
        self.assertIsInstance(inline_else.else_body[0], BteqQuit)

        inline_elif = bteq.parse(
            ".IF 1=0 THEN\n.REMARK a\n.ELSEIF ERRORCODE <> 0 THEN .GOTO fail\n.ENDIF"
        ).statements[0]
        self.assertEqual(len(inline_elif.elifs), 1)
        self.assertIsInstance(inline_elif.elifs[0].body[0], BteqGoto)

    def test_unclosed_if_and_stray_directives(self):
        with self.assertRaises(BteqParseError) as ctx:
            bteq.parse(".IF 1 = 1 THEN\nSELECT 1;\n")
        self.assertIsNotNone(ctx.exception.span)

        with self.assertRaises(BteqParseError) as ctx2:
            bteq.parse(".ENDIF")
        self.assertIsInstance(ctx2.exception.span, SourceSpan)

        with self.assertRaises(BteqParseError):
            bteq.parse(".ELSE\n.QUIT 0")

    def test_directives_inside_sql_literals_and_comments(self):
        source = """
SELECT '.QUIT' AS x, '.LABEL foo' AS y;
SELECT 1
/* .GOTO hidden
.LABEL also_hidden */
WHERE col = 1;
"""
        script = bteq.parse(source.strip())
        self.assertEqual(len(script.statements), 2)
        self.assertTrue(all(isinstance(s, SqlStatement) for s in script.statements))
        sql_text = "\n".join(s.raw_sql for s in script.statements)
        self.assertIn(".QUIT", sql_text)
        self.assertIn(".GOTO hidden", sql_text)

    def test_msr_chaining_and_request_terminator(self):
        source = """
UPDATE db.t1 SET x = 1
;INSERT INTO db.t2 SELECT * FROM db.t1;
"""
        script = bteq.parse(source.strip())
        self.assertEqual(len(script.statements), 2)
        a, b = script.statements
        self.assertEqual(a.msr_group, b.msr_group)

        same_line = bteq.parse("SELECT DATE; SELECT TIME;")
        self.assertEqual(len(same_line.statements), 1)
        self.assertEqual(same_line.statements[0].msr_group, 1)

        closing = bteq.parse("SELECT * FROM table1\n; SELECT * FROM table2\n;\n")
        self.assertEqual(len(closing.statements), 2)
        self.assertEqual(closing.statements[0].msr_group, closing.statements[1].msr_group)

        semicolon_comment = bteq.parse("SELECT col; -- trailing comment\n")
        self.assertEqual(len(semicolon_comment.statements), 1)

    def test_line_continuation_and_semicolon_split(self):
        script = bteq.parse(".SET WIDTH 200; .SET SEPARATOR '|';")
        self.assertEqual(len(script.statements), 2)
        self.assertEqual(script.statements[1].args, ("|",))

        cont = bteq.parse(".IMPORT VARTEXT ',' -\nFILE=/data/in.csv")
        imp = cont.statements[0]
        self.assertIsInstance(imp, BteqImport)
        self.assertEqual(imp.file, "/data/in.csv")

        vartext = bteq.parse(".IMPORT VARTEXT ';' FILE=x.csv")
        self.assertEqual(vartext.statements[0].delimiter, ";")
        no_delim = bteq.parse(".IMPORT VARTEXT FILE=x.csv")
        self.assertIsNone(no_delim.statements[0].delimiter)
        self.assertEqual(no_delim.statements[0].file, "x.csv")

    def test_logon_variants_and_redacted(self):
        n1 = bteq.parse(".LOGON tdp/user,pass,acct").statements[0]
        self.assertIsInstance(n1, BteqLogon)
        self.assertEqual(n1.password, "pass")

        n2 = bteq.parse(".LOGON user").statements[0]
        self.assertIsNone(n2.password)

        n3 = bteq.parse(".LOGON tdp/usr,p@ss'word;").statements[0]
        self.assertEqual(n3.password, "p@ss'word;")

        red = n1.redacted()
        self.assertEqual(red.password, "***")
        self.assertNotIn("pass", red.raw_target)

        short_pw = bteq.parse(".LOGON tdp/user,p").statements[0].redacted()
        self.assertIn("user,***", short_pw.raw_target)
        self.assertNotIn("/p", short_pw.raw_target)

        substring = bteq.parse(".LOGON tdp/pass,pass,acct").statements[0].redacted()
        self.assertNotIn(",pass,", substring.raw_target)

        self.assertIn("password='***'", repr(n1))
        self.assertNotIn(",pass,", repr(n1))

    def test_on_sql_error_modes(self):
        bad = "SELECT FROM;"
        with self.assertRaises(BteqParseError):
            bteq.parse(bad, on_sql_error="raise")

        script = bteq.parse(bad, on_sql_error="fallback")
        stmt = script.statements[0]
        self.assertIsNone(stmt.expr)
        self.assertIsNotNone(stmt.parse_error)

        host_var = bteq.parse(".IF &SYSRC = 0 THEN .GOTO ok").statements[0]
        self.assertIsInstance(host_var, BteqIf)

    def test_iter_sql_tables(self):
        source = """
SELECT * FROM top_table;
.IF 1=1 THEN
SELECT * FROM inner_branch;
.ELSE
SELECT * FROM else_branch;
.ENDIF
"""
        script = bteq.parse(source.strip())
        tables = {t.name for t in script.iter_sql() for t in t.find_all(exp.Table)}
        self.assertIn("top_table", tables)
        self.assertIn("inner_branch", tables)
        self.assertIn("else_branch", tables)

    def test_unknown_directive_fallback(self):
        node = bteq.parse(".HANG").statements[0]
        self.assertIsInstance(node, BteqCommand)
        self.assertEqual(node.name, "HANG")

    def test_optional_set_normalization(self):
        a = bteq.parse(".WIDTH 80").statements[0]
        b = bteq.parse(".SET WIDTH 80").statements[0]
        self.assertEqual(a.name, "WIDTH")
        self.assertFalse(a.explicit_set)
        self.assertTrue(b.explicit_set)

        heading = bteq.parse(".SET HEADING 'My Report Title'").statements[0]
        self.assertEqual(heading.args, ("My Report Title",))

        sess = bteq.parse(".SESSION CHARSET ASCII").statements[0]
        self.assertEqual(sess.name, "SESSION CHARSET")
        sess2 = bteq.parse(".SET SESSION CHARSET ASCII").statements[0]
        self.assertEqual(sess2.name, "SESSION CHARSET")

        el = bteq.parse(".ERRORLEVEL 3807 SEVERITY 0").statements[0]
        self.assertEqual(el.codes, (3807,))
        unknown = bteq.parse(".ERRORLEVEL UNKNOWN").statements[0]
        self.assertTrue(unknown.unknown)

    def test_resubmit_and_repeat(self):
        self.assertIsInstance(bteq.parse("=").statements[0], BteqResubmit)
        self.assertIsNone(bteq.parse("=").statements[0].count)
        r2 = bteq.parse("= 2").statements[0]
        self.assertIsInstance(r2, BteqResubmit)
        self.assertEqual(r2.count, 2)
        r3 = bteq.parse("=5").statements[0]
        self.assertIsInstance(r3, BteqResubmit)
        self.assertEqual(r3.count, 5)

        rep = bteq.parse(".REPEAT 3").statements[0]
        self.assertIsInstance(rep, BteqRepeat)
        self.assertEqual(rep.count, 3)

        lbl = bteq.parse(".LABEL done").statements[0]
        self.assertIsInstance(lbl, BteqLabel)

    def test_export_io_tokens(self):
        node = bteq.parse(".EXPORT REPORT 'out.txt'").statements[0]
        self.assertIsInstance(node, BteqExport)
        self.assertEqual(node.file, "out.txt")

        axsmod = bteq.parse(".EXPORT REPORT AXSMOD 'modname'").statements[0]
        self.assertEqual(dict(axsmod.options).get("AXSMOD"), "modname")

        spaced = bteq.parse(".EXPORT REPORT FILE = out.txt").statements[0]
        self.assertEqual(spaced.file, "out.txt")

    def test_logoff_not_merged_with_quit(self):
        script = bteq.parse(".LOGOFF; .QUIT 0")
        self.assertIsInstance(script.statements[0], BteqLogoff)
        self.assertIsInstance(script.statements[1], BteqQuit)

    def test_errorlevel_and_run_bad_operands(self):
        empty = bteq.parse(".ERRORLEVEL").statements[0]
        self.assertEqual(empty.codes, ())

        with self.assertRaises(BteqParseError):
            bteq.parse(".ERRORLEVEL (abc) SEVERITY 0")

        with self.assertRaises(BteqParseError):
            bteq.parse(".RUN FILE=x SKIP=abc")

    def test_mypy_clean(self):
        repo = Path(__file__).resolve().parents[2]
        result = subprocess.run(
            ["python3", "-m", "mypy", "--follow-imports=skip", "sqlglot/dialects/bteq.py"],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 and "No module named mypy" in result.stderr:
            self.skipTest("mypy not installed")
        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)

    def test_parse_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".bteq", delete=False) as f:
            f.write(".REMARK hello\n")
            path = Path(f.name)
        try:
            script = bteq.parse_file(path)
            self.assertEqual(len(script.statements), 1)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
