import contextlib, io, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; SCRIPTS=ROOT/'plugins/astra-lean/skills/astra-lean/scripts'
sys.path.insert(0,str(SCRIPTS))
import run_capture
class CaptureTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.log=Path(self.tmp.name)/'raw.log'
    def test_nonzero_and_raw(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code=run_capture.run_capture(self.log,[sys.executable,'-c',"import sys; print('ok'); print('ERROR original',file=sys.stderr); sys.exit(7)"])
        self.assertEqual(code,7);self.assertIn('COMMAND EXIT STATUS: 7',out.getvalue());self.assertIn(b'ERROR original',self.log.read_bytes())
    def test_no_overwrite(self):
        self.log.write_bytes(b'old');with_error=False
        with self.assertRaises(FileExistsError):run_capture.run_capture(self.log,[sys.executable,'-c','raise SystemExit(0)'])
        self.assertEqual(self.log.read_bytes(),b'old')
    def test_cli_preview_and_arguments(self):
        r=subprocess.run([sys.executable,str(SCRIPTS/'run_capture.py'),'--log',str(self.log),'--',sys.executable,'-c',"import sys; print(sys.argv[1]); sys.exit(4)",'argument with spaces'],capture_output=True)
        self.assertEqual(r.returncode,4);self.assertIn(b'argument with spaces',self.log.read_bytes());self.assertIn(b'PREVIEW ONLY',r.stdout)
    def test_start_error(self):
        with contextlib.redirect_stderr(io.StringIO()):self.assertEqual(run_capture.run_capture(self.log,[str(self.log.parent/'absent-executable')]),127)
