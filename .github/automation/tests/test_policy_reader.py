"""Synthetic transport fixtures, never observed GitHub responses or live evidence."""
import copy
import importlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orchestrate
from test_orchestrate import FakeAPI, ReviewFake, BASE, HEAD

ROOT = 'https://api.github.com/repos/Harrison-S1/Harrison-S1.github.io'
PROTECTION = ROOT + '/branches/main/protection'
SCOPE = 'https://api.github.com/installation/repositories?per_page=100'
REPO = {'id': 504555593, 'full_name': 'Harrison-S1/Harrison-S1.github.io',
        'owner': {'id': 54186142, 'login': 'Harrison-S1'}}
def protection():
    return {'url': PROTECTION, 'required_status_checks': {'strict': True,
        'contexts': list(orchestrate.REQUIRED_JOBS),
        'checks': [{'context': n, 'app_id': 15368} for n in orchestrate.REQUIRED_JOBS]},
        'required_pull_request_reviews': {'required_approving_review_count': 1,
        'dismiss_stale_reviews': True, 'require_code_owner_reviews': True,
        'require_last_push_approval': True},
        'allow_force_pushes': {'enabled': False}, 'allow_deletions': {'enabled': False}}
class Response(io.BytesIO):
    def __init__(self, obj, status=200, headers=None, raw=None):
        super().__init__(json.dumps(obj).encode() if raw is None else raw)
        self.status = status
        self.headers = headers or {}
    def geturl(self):
        return getattr(self, 'url', PROTECTION)
class Transport:
    def __init__(self):
        self.calls = []
        self.obj = protection()
        self.bad = None
        self.override = None
        self.scope = {'total_count': 1, 'repositories': [REPO]}
    def open(self, req, timeout):
        self.calls.append(req)
        if self.bad:
            raise self.bad
        if self.override:
            return self.override(req)
        obj = self.scope if req.full_url == SCOPE else self.obj
        response = Response(copy.deepcopy(obj))
        response.url = req.full_url
        return response
class ReaderTests(unittest.TestCase):
    def module(self):
        try:
            return importlib.import_module('policy_reader')
        except ImportError:
            self.fail('missing complete policy-reader implementation')
    def reader(self):
        module = self.module()
        self.transport = Transport()
        self.context = patch.object(module, 'build_opener', return_value=self.transport)
        self.context.start()
        self.addCleanup(self.context.stop)
        return module.PolicyReader('policy-fixture', native_token='native-fixture', review_token='review-fixture')
    def test_complete_policy_at_real_transport_boundary(self):
        reader = self.reader()
        rule = reader.read()
        orchestrate.verify_protection({'baseRef': {'branchProtectionRule': rule}})
        self.assertEqual(rule['requiredApprovingReviewCount'], 1)
        self.assertEqual([r.full_url for r in self.transport.calls], [SCOPE, PROTECTION])
        for req in self.transport.calls:
            self.assertEqual(req.get_method(), 'GET')
            self.assertIsNone(req.data)
            self.assertEqual(req.get_header('Authorization'), 'Bearer policy-fixture')

    def test_rejects_duplicate_json_keys(self):
        reader = self.reader()
        self.transport.override = lambda req: Response(None, raw=b'{"total_count":2,"total_count":1,"repositories":[]}')
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            reader._get(self.module().PROTECTION)

    def mixed(self, reader):
        module = self.module()
        self.assertTrue(hasattr(module, 'PolicyStateMixin'), 'missing native/current-policy adapter')
        class Mixed(module.PolicyStateMixin, FakeAPI):
            def request(self, method, path, payload=None):
                self.last_query = payload
                if self.native_override is not None:
                    return copy.deepcopy(self.native_override)
                state = FakeAPI.review_state(self, 42)
                state.pop('baseRef')
                return {'data': {'repository': {'pullRequest': state}}}
        api = Mixed()
        api.policy_reader = reader
        api.native_override = None
        return api

    def test_current_policy_adapter_preserves_real_orchestration(self):
        api = self.mixed(self.reader())
        result = orchestrate.orchestrate(api, 7, 1, BASE, sleep=lambda _: None, review_api=ReviewFake(api))
        self.assertEqual(result['result'], 'merged')
        self.assertNotIn('branchProtectionRule', api.last_query['query'])
        self.assertEqual(len(self.transport.calls), 12)  # Three inspection phases, two reads each.

    def test_schema_gate_negatives(self):
        reader = self.reader()
        cases = []
        for key in ('required_status_checks', 'required_pull_request_reviews', 'allow_force_pushes', 'allow_deletions'):
            for value in (None, [], '', 0, False):
                obj = protection(); obj[key] = value; cases.append(obj)
            obj = protection(); del obj[key]; cases.append(obj)
        for key in ('strict', 'contexts', 'checks'):
            for value in (None, False, [], 0, 'true'):
                obj = protection(); obj['required_status_checks'][key] = value; cases.append(obj)
        for key in ('dismiss_stale_reviews', 'require_code_owner_reviews', 'require_last_push_approval', 'required_approving_review_count'):
            for value in (None, False, 0, '1', [], {}):
                obj = protection(); obj['required_pull_request_reviews'][key] = value; cases.append(obj)
        for key in ('allow_force_pushes', 'allow_deletions'):
            for value in (True, None, 0, 'false'):
                obj = protection(); obj[key]['enabled'] = value; cases.append(obj)
        for obj in cases:
            self.transport.obj = obj
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                reader.read()
        self.assertGreater(len(cases), 60)

    def test_both_issuers_missing_duplicates_and_wildcards(self):
        reader = self.reader()
        cases = []
        for index in range(2):
            for issuer in (None, -1, 1, True, '15368', 15368.0):
                obj = protection(); obj['required_status_checks']['checks'][index]['app_id'] = issuer; cases.append(obj)
            obj = protection(); obj['required_status_checks']['checks'].pop(index); cases.append(obj)
            obj = protection(); obj['required_status_checks']['contexts'].pop(index); cases.append(obj)
        obj = protection(); obj['required_status_checks']['checks'] *= 2; cases.append(obj)
        obj = protection(); obj['required_status_checks']['contexts'] *= 2; cases.append(obj)
        for obj in cases:
            self.transport.obj = obj
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                reader.read()

    def test_target_binding_and_singleton_scope(self):
        reader = self.reader()
        for scope in ({}, {'total_count': True, 'repositories': [REPO]},
                      {'total_count': 2, 'repositories': [REPO]},
                      {'total_count': 1, 'repositories': [REPO, REPO]},
                      {'total_count': 1, 'repositories': []},
                      {'total_count': 1, 'repositories': [{**REPO, 'id': 1}]},
                      {'total_count': 1, 'repositories': [{**REPO, 'owner': {'id': 1}}]}):
            self.transport.scope = scope
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                reader.read()
        self.transport.scope = {'total_count': 1, 'repositories': [REPO]}
        self.transport.obj['url'] = PROTECTION.replace('/main/', '/other/')
        with self.assertRaises(ValueError): reader.read()

    def test_http_unauthorized_has_no_retry_or_raw_error(self):
        from urllib.error import HTTPError
        reader = self.reader()
        for code in (401, 403, 404, 429, 500):
            self.transport.calls.clear()
            self.transport.bad = HTTPError(PROTECTION, code, 'SECRET-MARKER', {}, None)
            with self.subTest(code=code), self.assertRaises(ValueError) as result:
                reader.read()
            self.assertNotIn('SECRET-MARKER', str(result.exception))
            self.assertEqual(len(self.transport.calls), 1)
            self.assertTrue(self.transport.bad.closed, 'HTTP error resource must be closed without reading body')

    def test_pagination_partial_and_non200_rejected(self):
        reader = self.reader()
        for status, headers in ((206, {}), (200, {'Link': '<next>; rel="next"'}),
                                (200, {'Content-Range': 'items 0-1/2'}), (204, {})):
            self.transport.override = lambda req: Response({}, status=status, headers=headers)
            with self.subTest(status=status, headers=headers), self.assertRaises(ValueError):
                reader._get(self.module().PROTECTION)

    def test_malformed_null_partial_overflow_and_nonfinite(self):
        reader = self.reader()
        for raw in (b'', b'{', b'null', b'[]', b'{"x":NaN}', b'{"x":Infinity}', b'\xff', b' ' * 1_000_001):
            self.transport.override = lambda req: Response(None, raw=raw)
            with self.subTest(raw=raw[:30]), self.assertRaises(ValueError):
                reader._get(self.module().PROTECTION)
        self.transport.override = None
        for obj in ({}, {'errors': ['FORBIDDEN']}, {'required_status_checks': {}}):
            self.transport.obj = obj
            with self.subTest(obj=obj), self.assertRaises(ValueError): reader.read()

    def test_mutations_arbitrary_paths_and_redirects_forbidden(self):
        reader = self.reader()
        for path in ('/graphql', '/user', self.module().PROTECTION + '?page=2', '/repos/other/repo/branches/main/protection'):
            with self.subTest(path=path), self.assertRaises(ValueError): reader._get(path)
        self.assertEqual(self.transport.calls, [])
        with self.assertRaises(ValueError):
            self.module().NoRedirect().redirect_request(None, None, 302, '', {}, 'https://example.invalid')
        self.transport.override = lambda req: Response({})
        with self.assertRaises(ValueError): reader._get(self.module().SCOPE)

    def test_credential_separation_rejects_empty_equal_and_whitespace(self):
        for token, native, review in (('', 'n', 'r'), ('x', 'x', 'r'), ('p', 'x', 'x'),
                                     ('p', 'n', 'p'), ('p\n', 'n', 'r'), (None, 'n', 'r')):
            with self.subTest(tokens=(token, native, review)), self.assertRaises(ValueError):
                self.module().PolicyReader(token, native_token=native, review_token=review)

    def test_partial_native_error_and_null_schema_never_approve(self):
        api = self.mixed(self.reader())
        state = {'reviewDecision': 'APPROVED', 'mergeStateStatus': 'CLEAN', 'headRefOid': HEAD, 'baseRefOid': BASE}
        cases = [[], {}, {'data': None}, {'data': {'repository': None}},
                 {'data': {'repository': {'pullRequest': None}}},
                 {'data': {'repository': {'pullRequest': state}}, 'errors': [{'type': 'FORBIDDEN', 'message': 'SECRET-MARKER'}]}]
        for key, value in (('headRefOid', 'd'*40), ('baseRefOid', 'd'*40), ('reviewDecision', None), ('mergeStateStatus', None)):
            cases.append({'data': {'repository': {'pullRequest': {**state, key: value}}}})
        for obj in cases:
            api.native_override = obj
            with self.subTest(obj=obj), self.assertRaises(ValueError) as result:
                orchestrate.orchestrate(api, 7, 1, BASE, sleep=lambda _: None, review_api=ReviewFake(api))
            self.assertNotIn('SECRET-MARKER', str(result.exception))
            self.assertEqual(api.writes, [])

    def drifting(self, after):
        api = self.mixed(self.reader())
        original = self.transport.open
        count = 0
        def open_response(req, timeout):
            nonlocal count
            if req.full_url == PROTECTION:
                count += 1
                if count >= after:
                    self.transport.obj['enforce_admins'] = {'enabled': True}
            return original(req, timeout)
        self.transport.open = open_response
        return api

    def test_drift_within_policy_read_never_approves(self):
        api = self.drifting(2)
        with self.assertRaisesRegex(ValueError, 'changed within'):
            orchestrate.orchestrate(api, 7, 1, BASE, sleep=lambda _: None, review_api=ReviewFake(api))
        self.assertEqual(api.writes, [])

    def test_drift_after_review_never_merges(self):
        api = self.drifting(3)
        with self.assertRaisesRegex(ValueError, 'changed during approval'):
            orchestrate.orchestrate(api, 7, 1, BASE, sleep=lambda _: None, review_api=ReviewFake(api))
        self.assertEqual(len(api.writes), 1)
        self.assertTrue(api.writes[0][0].endswith('/reviews'))

    def test_head_base_main_drift_during_reader_never_approves(self):
        for target in ('head', 'base', 'main'):
            api = self.mixed(self.reader())
            original = api.get
            count = 0
            def get(path):
                nonlocal count
                if path == '/pulls/42':
                    count += 1
                    if count >= 3 and target != 'main':
                        api.data[path][target]['sha'] = 'd'*40
                if path == '/git/ref/heads/main' and count >= 3 and target == 'main':
                    return {'object': {'sha': 'd'*40}}
                return original(path)
            api.get = get
            with self.subTest(target=target), self.assertRaises(ValueError):
                orchestrate.orchestrate(api, 7, 1, BASE, sleep=lambda _: None, review_api=ReviewFake(api))
            self.assertEqual(api.writes, [])

    def test_concrete_client_real_native_serialization_and_token_routing(self):
        reader = self.reader()
        module = self.module()
        self.assertTrue(hasattr(module, 'PolicyGitHub'), 'missing concrete opt-in runtime client')
        native = FakeAPI()
        requests = []
        def native_open(req, timeout):
            requests.append(req)
            if req.full_url.endswith('/graphql'):
                state = native.review_state(42); state.pop('baseRef')
                return Response({'data': {'repository': {'pullRequest': state}}})
            return Response(native.get(req.full_url.removeprefix(ROOT)))
        with patch.object(orchestrate, 'urlopen', side_effect=native_open):
            api = module.PolicyGitHub('native-fixture', policy_reader=reader)
            state = api.review_state(42)
        orchestrate.verify_protection(state)
        self.assertEqual(state['headRefOid'], HEAD)
        for req in requests:
            self.assertEqual(req.get_header('Authorization'), 'Bearer native-fixture')
        query_request = next(r for r in requests if r.get_method() == 'POST')
        payload = json.loads(query_request.data)
        self.assertEqual(payload['variables'], {'number': 42})
        self.assertNotIn('branchProtectionRule', payload['query'])
        self.assertEqual(len(self.transport.calls), 4)
        for token in ('policy-fixture', 'review-fixture', 'unbound-native'):
            with self.subTest(token=token), self.assertRaises(ValueError):
                module.PolicyGitHub(token, policy_reader=reader)

    def test_drift_at_final_premerge_read_never_merges(self):
        api = self.drifting(5)
        with self.assertRaisesRegex(ValueError, 'changed before merge'):
            orchestrate.orchestrate(api, 7, 1, BASE, sleep=lambda _: None, review_api=ReviewFake(api))
        self.assertEqual(len(api.writes), 1)

    def test_readonly_probe_needs_no_review_credential(self):
        self.reader()  # Installs credential-free transport only.
        reader = self.module().PolicyReader('policy-fixture', native_token='native-fixture')
        rule = reader.read()
        orchestrate.verify_protection({'baseRef': {'branchProtectionRule': rule}})
        self.assertEqual(len(self.transport.calls), 2)

    def test_valid_policy_with_partial_error_marker_rejected(self):
        reader = self.reader()
        for key, value in (('errors', [{'type': 'FORBIDDEN'}]), ('truncated', True),
                           ('pageInfo', {'hasNextPage': True})):
            self.transport.obj = {**protection(), key: value}
            with self.subTest(key=key), self.assertRaises(ValueError): reader.read()

if __name__ == '__main__':
    unittest.main(verbosity=2)
