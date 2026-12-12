"""Synthetic subprocess HTTP ports. Used ONLY by test_reader_cli via sitecustomize.

Importing this module must not pre-import orchestrate or policy_reader: that would
hide a circular-import defect in the actual `python orchestrate.py` entry point.
No real network is available through either urllib entry point after install().
"""
import io
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit, parse_qs
import urllib.request
from test_orchestrate import FakeAPI, ReviewFake, PREFIX

REPO = {'id': 504555593, 'full_name': 'Harrison-S1/Harrison-S1.github.io',
        'owner': {'id': 54186142, 'login': 'Harrison-S1'}}
NAMES = ['Site / frozen build', 'Automation / offline adversarial tests']


class Response(io.BytesIO):
    status = 200
    headers = {}

    def __init__(self, obj, url):
        super().__init__(json.dumps(obj).encode())
        self.url = url

    def geturl(self):
        return self.url


def install():
    assert 'orchestrate' not in sys.modules and 'policy_reader' not in sys.modules
    fake = FakeAPI()
    fake.approved = False  # Exercise manual-policy return, never a synthetic merge.
    scope = {'total_count': 1, 'repositories': [REPO]}
    protection = {'url': 'https://api.github.com' + PREFIX + '/branches/main/protection',
                  'required_status_checks': {'strict': True, 'contexts': NAMES,
                      'checks': [{'context': n, 'app_id': 15368} for n in NAMES]},
                  'required_pull_request_reviews': {'required_approving_review_count': 1,
                      'dismiss_stale_reviews': True, 'require_code_owner_reviews': True,
                      'require_last_push_approval': True},
                  'allow_force_pushes': {'enabled': False}, 'allow_deletions': {'enabled': False}}

    def transport(req, timeout):
        parsed = urlsplit(req.full_url)
        assert parsed.scheme == 'https' and parsed.netloc == 'api.github.com'
        method, token = req.get_method(), req.get_header('Authorization')
        path = parsed.path
        with open(os.environ['FIXTURE_CALLS'], 'a') as stream:
            stream.write(json.dumps([method, req.full_url, token]) + '\n')
        if token == 'Bearer synthetic-policy':
            assert method == 'GET'
            if path == '/installation/repositories':
                obj = scope
            else:
                assert path == PREFIX + '/branches/main/protection'
                if os.environ.get('FIXTURE_POLICY_FAIL'):
                    from email.message import Message
                    from urllib.error import HTTPError
                    raise HTTPError(req.full_url, 403, 'SYNTHETIC_PRIVATE_ERROR', Message(), io.BytesIO())
                obj = protection
        elif token == 'Bearer synthetic-review':
            if path == '/installation/repositories':
                obj = scope
            elif path == PREFIX:
                obj = REPO
            elif method == 'POST':
                assert path == PREFIX + '/pulls/42/reviews'
                obj = fake.write(method, '/pulls/42/reviews', json.loads(req.data))
            else:
                assert method == 'GET' and path == PREFIX + '/pulls/42/reviews/99'
                obj = fake.get('/pulls/42/reviews/99')
        else:
            assert token == 'Bearer synthetic-native'
            if path == '/graphql':
                body = json.loads(req.data)
                assert method == 'POST' and 'branchProtectionRule' not in body['query']
                obj = fake.review_state(42)
                del obj['baseRef']
                obj = {'data': {'repository': {'pullRequest': obj}}}
            else:
                assert method == 'GET' and path.startswith(PREFIX + '/')
                relative = path[len(PREFIX):]
                params = parse_qs(parsed.query)
                key = None
                if relative.endswith('/check-runs'):
                    key = 'check_runs'
                elif relative.endswith('/jobs'):
                    key = 'jobs'
                elif relative.endswith('/runs'):
                    key = 'workflow_runs'
                if 'event' in params:
                    relative += '?event=pull_request&head_sha=' + params['head_sha'][0]
                elif 'recursive' in params:
                    relative += '?recursive=1'
                obj = fake.get(relative)
                if key:
                    obj = {key: obj, 'total_count': len(obj)}
        return Response(obj, req.full_url)

    class Opener:
        open = staticmethod(transport)

    urllib.request.urlopen = transport
    urllib.request.build_opener = lambda *args: Opener()
