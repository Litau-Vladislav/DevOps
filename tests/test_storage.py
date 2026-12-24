import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from storage import read_result, result_paths, validate_quotes, write_result


class StorageTests(unittest.TestCase):
    def test_job_identifier_cannot_escape_results_directory(self):
        for invalid in ("../escape", "a/b", "", "x" * 65, "аbc", "abc\n"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    result_paths(Path("/results"), invalid)

    def test_valid_quotes_are_published_with_no_temporary_file(self):
        with TemporaryDirectory() as directory:
            path, temporary_path = result_paths(Path(directory), "fixture_01")
            temporary_path.write_text("незавершённая запись", encoding="utf-8")
            quotes = [{"text": "Цитата", "author": "Автор", "tags": ["Тег"]}]
            write_result(path, temporary_path, quotes)
            self.assertIn("Цитата".encode(), read_result(path))
            self.assertFalse(temporary_path.exists())

    def test_invalid_data_cannot_replace_a_good_result(self):
        with TemporaryDirectory() as directory:
            path, temporary_path = result_paths(Path(directory), "abc")
            write_result(path, temporary_path, [{"text": "Quote", "author": "Author", "tags": []}])
            before = read_result(path)

            with self.assertRaises(ValueError):
                write_result(path, temporary_path, [])
            self.assertEqual(read_result(path), before)
            self.assertFalse(temporary_path.exists())

    def test_validation_rejects_invalid_shapes(self):
        for invalid in (
            {},
            [{"text": "Quote", "author": "Author"}],
            [{"text": " ", "author": "Author", "tags": []}],
            [{"text": "Quote", "author": 42, "tags": []}],
            [{"text": "Quote", "author": "Author", "tags": "tag"}],
            [{"text": "Quote", "author": "Author", "tags": [42]}],
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    validate_quotes(invalid)


if __name__ == "__main__":
    unittest.main()
