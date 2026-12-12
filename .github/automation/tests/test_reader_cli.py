"""Launch the real script entry point with synthetic offline HTTP boundaries."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
AUTOMATION = HERE.parent


class ReaderCLITests(unittest.TestCase):
    def run_cli(self, *, policy_failure=False):
        directory = Path(tempfile.mkdtemp(prefix='reader-real-cli-'))
        (directory / 'sitecustomize.py').write_text('from reader_cli_fixture import install\ninstall()\n')
        event = directory / 'event.json'
        event.write_text(json.dumps({'repository': {'full_name': 'Harrison-S1/Harrison-S1.github.io'},
                                     'workflow_run': {'id': 7, 'run_attempt': 1}}))
        # Deliberately do not inherit host credentials, Git config, or PYTHONPATH.
        env = {'PATH': os.defpath, 'PYTHONPATH': os.pathsep.join(map(str, (directory, HERE, AUTOMATION))),
               'GITHUB_EVENT_PATH': str(event), 'GITHUB_EVENT_NAME': 'workflow_run',
               'GITHUB_STEP_SUMMARY': str(directory / 'summary'), 'TRUSTED_BASE': 'a' * 40,
               'GH_TOKEN': 'synthetic-native', 'GH_REVIEW_TOKEN': 'synthetic-review',
               'GH_POLICY_TOKEN': 'synthetic-policy', 'REVIEW_INSTALLATION_ID': '179326232',
               'REVIEW_APP_SLUG': 'harrison-s1-blog-reviewer', 'POLICY_INSTALLATION_ID': '185728269',
               'POLICY_APP_SLUG': 'harrison-s1-blog-policy-reader', 'FIXTURE_CALLS': str(directory / 'calls')}
        if policy_failure:
            env['FIXTURE_POLICY_FAIL'] = '1'
        result = subprocess.run([sys.executable, '-B', str(AUTOMATION / 'orchestrate.py')],
                                cwd=directory, env=env, capture_output=True, text=True, timeout=30)
        calls = [json.loads(line) for line in (directory / 'calls').read_text().splitlines()]
        return result, calls, directory

    def test_real_cli_success_routes_all_three_roles_without_preimport(self):
        result, calls, directory = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['result'], 'manual-policy-required')
        self.assertIn('manual-policy-required', (directory / 'summary').read_text())
        policy_calls = [c for c in calls if c[2] == 'Bearer synthetic-policy']
        self.assertEqual(len(policy_calls), 12)
        self.assertTrue(all(c[0] == 'GET' and (c[1].endswith('/branches/main/protection') or
                         c[1].endswith('/installation/repositories?per_page=100')) for c in policy_calls))
        self.assertEqual([c[2] for c in calls if c[1].endswith('/graphql')], ['Bearer synthetic-native'] * 3)
        self.assertEqual([c[2] for c in calls if c[0] == 'POST' and c[1].endswith('/reviews')],
                         ['Bearer synthetic-review'])
        self.assertFalse(any(c[0] in ('PUT', 'DELETE') or c[1].endswith('/dispatches') for c in calls))

    def test_real_cli_policy_failure_never_falls_back_or_reviews(self):
        result, calls, directory = self.run_cli(policy_failure=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('policy read failed; no retry or credential fallback', result.stderr)
        self.assertNotIn('SYNTHETIC_PRIVATE_ERROR', result.stderr)
        self.assertFalse((directory / 'summary').exists())
        self.assertEqual(len([c for c in calls if c[1].endswith('/branches/main/protection')]), 1)
        self.assertFalse(any(c[0] != 'GET' for c in calls))


if __name__ == '__main__':
    unittest.main()
