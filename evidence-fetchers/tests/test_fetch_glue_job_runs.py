"""fetch_glue_job_runs.py: the paths its --selftest cannot reach. The selftest itself needs boto3
and is run separately (`python3 fetch_glue_job_runs.py --selftest`)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / 'fetch_glue_job_runs.py'


class MissingBoto3Test(unittest.TestCase):
    def test_the_fault_reaches_stdout_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A boto3 that fails to import, first on the path.
            Path(tmp, 'boto3.py').write_text('raise ImportError("no boto3 here")\n')
            env = dict(os.environ, PYTHONPATH=tmp)
            proc = subprocess.run([sys.executable, str(SCRIPT), 'job', '2026-08-12'],
                                  capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        self.assertIs(payload['success'], False)
        self.assertIn('boto3', payload['error'])
        self.assertEqual(payload['fault_class'], 'CONFIG')


if __name__ == '__main__':
    unittest.main()
