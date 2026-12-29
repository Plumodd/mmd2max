from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mmd2max.pmx import PMXError, load_pmx
from tools import run_model

if __package__:
    from .pmx_fixture import pmx_bytes
else:
    from pmx_fixture import pmx_bytes


class ModelCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "合成.PMX"
        self.source.write_bytes(pmx_bytes())

    def test_only_pmx_discovered(self):
        old = self.root / "合成.pmd"
        old.write_bytes(b"Pmd\0")
        self.assertEqual(run_model.find_model(self.root), self.source)
        with self.assertRaisesRegex(PMXError, "PMD"):
            load_pmx(old)

    def test_flags_can_precede_model_and_parse_once(self):
        with patch.object(run_model.console, "adopt_utf8_console"), \
                patch.object(run_model.app_paths, "test_runs_dir", return_value=self.root), \
                patch.object(run_model.subprocess, "call", return_value=0) as invoke, \
                patch.object(run_model, "load_pmx", wraps=load_pmx) as load, \
                redirect_stdout(io.StringIO()):
            code = run_model.main(["tool", "--height", "150", str(self.root), "--physics",
                                   "--no-skin-enhance", "--drop-guides"])
        self.assertEqual(code, 0)
        load.assert_called_once()
        self.assertIn("--physics", invoke.call_args.args[0])
        self.assertIn("--gen-only", invoke.call_args.args[0])
        self.assertTrue((self.root / "合成" / "合成_weights.tsv").is_file())

    def test_invalid_options_fail_before_writing(self):
        with patch.object(run_model.console, "adopt_utf8_console"), redirect_stderr(io.StringIO()):
            for args in (["--height", "nan"], ["--height", "0"], ["--min-weight", "-1"],
                         ["--clavicle-trim", "inf"], ["--min-weight"], ["--unknown"]):
                with self.subTest(args=args), self.assertRaises(SystemExit) as ctx:
                    run_model.main(["tool", str(self.source), *args])
                self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(list(self.root.iterdir()), [self.source])
