import unittest

from tests.dialects.teradata_corpus_data import load_corpus
from tests.dialects.teradata_structured import TeradataStructuredTestsMixin


def _make_corpus_test(case_id: str, sql: str, skip_reason: str | None):
    if skip_reason:

        @unittest.skip(skip_reason)
        def test_not_teradata(self) -> None:
            pass

        test_not_teradata.__name__ = f"test_corpus_{case_id}"
        return test_not_teradata

    def test(self) -> None:
        expression = self.parse_teradata(sql)
        self.assert_structured_ast(expression)
        self.assert_roundtrip(sql, expression)

    test.__name__ = f"test_corpus_{case_id}"
    return test


_CORPUS = load_corpus()


def _register_corpus_tests(
    testcase_cls: type[unittest.TestCase], start: int, end: int
) -> None:
    for case_id, sql, skip_reason in _CORPUS:
        number = int(case_id)
        if start <= number <= end:
            name = f"test_corpus_{case_id}"
            setattr(testcase_cls, name, _make_corpus_test(case_id, sql, skip_reason))


class TestTeradataCorpus0001_0050(TeradataStructuredTestsMixin, unittest.TestCase):
    pass


class TestTeradataCorpus0051_0100(TeradataStructuredTestsMixin, unittest.TestCase):
    pass


class TestTeradataCorpus0101_0150(TeradataStructuredTestsMixin, unittest.TestCase):
    pass


class TestTeradataCorpus0151_0200(TeradataStructuredTestsMixin, unittest.TestCase):
    pass


class TestTeradataCorpus0201_0250(TeradataStructuredTestsMixin, unittest.TestCase):
    pass


class TestTeradataCorpus0961_1000(TeradataStructuredTestsMixin, unittest.TestCase):
    pass


_register_corpus_tests(TestTeradataCorpus0001_0050, 1, 50)
_register_corpus_tests(TestTeradataCorpus0051_0100, 51, 100)
_register_corpus_tests(TestTeradataCorpus0101_0150, 101, 150)
_register_corpus_tests(TestTeradataCorpus0151_0200, 151, 200)
_register_corpus_tests(TestTeradataCorpus0201_0250, 201, 250)
_register_corpus_tests(TestTeradataCorpus0961_1000, 961, 1000)