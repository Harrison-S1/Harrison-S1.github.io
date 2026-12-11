"""Production main composition, using synthetic credentials and offline ports only."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orchestrate
import policy_reader
from test_orchestrate import BASE


class MainWiringTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix='reader-main-'))
        self.event = self.directory / 'event.json'
        self.event.write_text(json.dumps({'repository': {'full_name': 'Harrison-S1/Harrison-S1.github.io'},
                                         'workflow_run': {'id': 7, 'run_attempt': 1}}))
        self.env = {'GITHUB_EVENT_PATH': str(self.event), 'GITHUB_EVENT_NAME': 'workflow_run',
                    'GITHUB_STEP_SUMMARY': str(self.directory / 'summary'), 'TRUSTED_BASE': BASE,
                    'GH_TOKEN': 'synthetic-native', 'GH_REVIEW_TOKEN': 'synthetic-review',
                    'REVIEW_INSTALLATION_ID': '179326232', 'REVIEW_APP_SLUG': 'harrison-s1-blog-reviewer',
                    'GH_POLICY_TOKEN': 'synthetic-policy', 'POLICY_INSTALLATION_ID': '185728269',
                    'POLICY_APP_SLUG': 'harrison-s1-blog-policy-reader'}

    def test_main_composes_distinct_policy_native_review_clients(self):
        def observe(api, run_id, attempt, base, *, review_api):
            self.assertIsInstance(api, policy_reader.PolicyGitHub)
            self.assertEqual(api.token, self.env['GH_TOKEN'])
            self.assertEqual(api.policy_reader._token, self.env['GH_POLICY_TOKEN'])
            self.assertIsInstance(review_api, orchestrate.ReviewGitHub)
            self.assertEqual(review_api.token, self.env['GH_REVIEW_TOKEN'])
            self.assertEqual((run_id, attempt, base), (7, 1, BASE))
            return {'result': 'offline-composition-only'}
        with patch.dict(os.environ, self.env, clear=True), \
             patch.object(orchestrate, 'orchestrate', side_effect=observe), \
             patch.object(policy_reader.PolicyReader, 'read', side_effect=AssertionError('NO_NETWORK')), \
             contextlib.redirect_stdout(io.StringIO()):
            orchestrate.main()
        self.assertIn('offline-composition-only', (self.directory / 'summary').read_text())

    def test_missing_identity_fields_stop_before_any_api_or_orchestration(self):
        cases = []
        for key in ('GH_TOKEN', 'GH_POLICY_TOKEN', 'GH_REVIEW_TOKEN',
                    'POLICY_INSTALLATION_ID', 'POLICY_APP_SLUG',
                    'REVIEW_INSTALLATION_ID', 'REVIEW_APP_SLUG'):
            env = dict(self.env)
            del env[key]
            cases.append(env)
        for key, bad in (('POLICY_INSTALLATION_ID', '179326232'),
                         ('POLICY_INSTALLATION_ID', '0185728269'),
                         ('POLICY_APP_SLUG', 'harrison-s1-blog-reviewer'),
                         ('REVIEW_INSTALLATION_ID', '185728269'),
                         ('REVIEW_APP_SLUG', 'harrison-s1-blog-policy-reader')):
            cases.append(dict(self.env, **{key: bad}))
        for env in cases:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), \
                 patch.object(orchestrate, 'orchestrate', side_effect=AssertionError('MUST_STOP')), \
                 patch.object(orchestrate.GitHub, 'request', side_effect=AssertionError('NO_NATIVE_NETWORK')), \
                 patch.object(policy_reader.PolicyReader, 'read', side_effect=AssertionError('NO_POLICY_NETWORK')):
                with self.assertRaises(ValueError):
                    orchestrate.main()

    def test_pairwise_role_collisions_and_whitespace_stop_before_reads(self):
        cases = []
        for left, right in (('GH_TOKEN', 'GH_POLICY_TOKEN'), ('GH_TOKEN', 'GH_REVIEW_TOKEN'),
                            ('GH_POLICY_TOKEN', 'GH_REVIEW_TOKEN')):
            cases.append(dict(self.env, **{left: self.env[right]}))
        for key in ('GH_TOKEN', 'GH_POLICY_TOKEN', 'GH_REVIEW_TOKEN'):
            for value in ('', 'bad token', 'bad\n'):
                cases.append(dict(self.env, **{key: value}))
        for env in cases:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True), \
                 patch.object(orchestrate, 'orchestrate', side_effect=AssertionError('MUST_STOP')), \
                 patch.object(policy_reader.PolicyReader, 'read', side_effect=AssertionError('NO_READ')):
                with self.assertRaises(ValueError):
                    orchestrate.main()


if __name__ == '__main__':
    unittest.main()
