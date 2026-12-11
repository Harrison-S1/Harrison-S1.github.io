"""Source-only trusted Reader credential composition regression."""
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[3]


class ReaderWorkflowTests(unittest.TestCase):
    def test_fixed_reader_mint_and_distinct_identity_outputs(self):
        doc = yaml.safe_load((ROOT / '.github/workflows/blog-content-decision.yml').read_text())
        steps = doc['jobs']['decide']['steps']
        mint = next((s for s in steps if s.get('id') == 'policy-token'), None)
        if mint is None:
            self.fail('missing trusted separate Reader mint')
        self.assertEqual(mint['uses'], 'actions/create-github-app-token@fee1f7d63c2ff003460e3d139729b119787bc349')
        self.assertEqual(mint['with'], {'app-id': '5919329',
                         'private-key': '${{ secrets.BLOG_POLICY_READER_PRIVATE_KEY }}',
                         'owner': 'Harrison-S1', 'repositories': 'Harrison-S1.github.io',
                         'permission-administration': 'read', 'permission-metadata': 'read'})
        self.assertNotIn('continue-on-error', mint)
        run = next(s for s in steps if s.get('run') == 'python .github/automation/orchestrate.py')
        for key, value in {'GH_POLICY_TOKEN': '${{ steps.policy-token.outputs.token }}',
                           'POLICY_INSTALLATION_ID': '${{ steps.policy-token.outputs.installation-id }}',
                           'POLICY_APP_SLUG': '${{ steps.policy-token.outputs.app-slug }}'}.items():
            self.assertEqual(run['env'][key], value)
        self.assertEqual(steps[0]['with']['ref'], '${{ github.sha }}')
        self.assertIs(steps[0]['with']['persist-credentials'], False)
        self.assertFalse(any('artifact' in s.get('uses', '') or '/cache@' in s.get('uses', '') for s in steps))
        self.assertEqual([s['run'] for s in steps if 'run' in s], ['python .github/automation/orchestrate.py'])


if __name__ == '__main__':
    unittest.main()
