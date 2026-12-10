import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CliEncodingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "source.ginger"

    def run_cli(self):
        return subprocess.run(
            [sys.executable, "-B", "-m", "ginger.cli", "run", str(self.path)],
            capture_output=True,
            encoding="utf-8",
        )

    def assert_decode_error(self, prefix, tail):
        self.path.write_bytes(prefix + tail)
        result = self.run_cli()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn(
            f"ginger: cannot decode UTF-8 source file {str(self.path)!r} "
            f"at byte offset {len(prefix)}:",
            result.stderr,
        )

    def test_invalid_resolve_reports_source_diagnostic(self):
        for source, diagnostic in (
            ("var x: Int = 1\nresolve x {}", "binding resolve"),
            ("resolve 1 { DivideByZero {} }", "target expression"),
        ):
            with self.subTest(source=source):
                self.path.write_text(source, encoding="utf-8")
                result = self.run_cli()
                self.assertEqual(result.returncode, 1)
                self.assertEqual(len(result.stderr.splitlines()), 1)
                self.assertIn(diagnostic, result.stderr)

    def test_surrogate_bytes(self):
        self.assert_decode_error(b'var x: String = "', b'\xed\xa0\x80"')

    def test_invalid_start_byte(self):
        self.assert_decode_error(b'var x: String = "', b'\xff"')

    def test_valid_prefix_is_not_executed(self):
        self.assert_decode_error(b"print<Int>(123)\n", b"\xff")

    def test_valid_unicode_source(self):
        self.path.write_text(
            'var message: String = "こんにちは🍮"\nprint<String>(message)\n',
            encoding="utf-8",
        )
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "こんにちは🍮\n")
        self.assertEqual(result.stderr, "")

    def test_offset_after_multibyte_characters(self):
        self.assert_decode_error('print<String>("こんにちは🍮")\n'.encode("utf-8"), b"\xff")

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError) as error:
            self.path.read_text(encoding="utf-8")
        result = self.run_cli()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, f"ginger: {error.exception}\n")
