"""Separate current-policy REST reader; no mint, writes, fallback or CLI.

Deployment wiring/identity provisioning deliberately requires separate review
and Sam approval. This module never reads an environment or a credential file.
"""
import json
import re
from http.client import HTTPException, HTTPResponse
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import content_policy as policy
from orchestrate import ACTIONS_APP, REQUIRED_JOBS, GitHub
from review_identity import verify_repository

ORIGIN = 'https://api.github.com'
PREFIX = '/repos/' + policy.REPO
PROTECTION = PREFIX + '/branches/main/protection'
SCOPE = '/installation/repositories?per_page=100'
LIMIT = 1_000_000

# Bound framing separately from decoded JSON. Do not trust stdlib's permissive
# chunk decoder as evidence of CRLF/trailer completion (including at EOF).
FRAME_LINE_LIMIT = 8192
FRAME_LIMIT = 1_000_000
_TOKEN = rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_QUOTED = rb'"(?:[\t !\x23-\x5b\x5d-\x7e\x80-\xff]|\\[\t \x21-\x7e\x80-\xff])*"'
_CHUNK_LINE = re.compile(rb'([0-9A-Fa-f]+)(?:[ \t]*;[ \t]*' + _TOKEN +
                         rb'(?:[ \t]*=[ \t]*(?:' + _TOKEN + rb'|' + _QUOTED + rb'))?)*')
_TRAILER = re.compile(rb'(' + _TOKEN + rb'):[\t \x21-\x7e\x80-\xff]*')


def _read_chunked(response):
    """Strict bounded chunked transfer on the untouched HTTPResponse wire stream.

    Keep extensions and trailers, but require their grammar and every CRLF,
    including the final empty trailer line. No read until connection EOF is
    needed: completion is the terminal chunk/trailer boundary, not peer close.
    The surrounding response context closes the stream on success and failure.
    """
    policy.require(isinstance(response, HTTPResponse) and response.chunked and
                   response.chunk_left is None and response.fp is not None,
                   'policy chunk stream rejected')
    stream = response.fp
    metadata_left = FRAME_LIMIT

    def line():
        nonlocal metadata_left
        raw = stream.readline(min(FRAME_LINE_LIMIT, metadata_left) + 1)
        metadata_left -= len(raw)
        policy.require(len(raw) <= FRAME_LINE_LIMIT and metadata_left >= 0 and
                       raw.endswith(b'\r\n'), 'policy chunk framing rejected')
        return raw[:-2]

    def exact(size):
        parts = bytearray()
        while len(parts) < size:
            part = stream.read(size - len(parts))
            policy.require(bool(part), 'incomplete policy response rejected')
            parts.extend(part)
        return bytes(parts)

    body = bytearray()
    while True:
        match = _CHUNK_LINE.fullmatch(line())
        policy.require(match is not None, 'policy chunk framing rejected')
        size = int(match[1], 16)
        policy.require(size <= LIMIT - len(body), 'policy response byte limit')
        if size == 0:
            while True:
                trailer = line()
                if not trailer:
                    return bytes(body)
                field = _TRAILER.fullmatch(trailer)
                policy.require(field is not None and field[1].lower() not in
                               (b'content-length', b'transfer-encoding'),
                               'policy chunk trailer rejected')
        body.extend(exact(size))
        policy.require(exact(2) == b'\r\n', 'policy chunk framing rejected')
        metadata_left -= 2
        policy.require(metadata_left >= 0, 'policy chunk framing rejected')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('policy reader redirect forbidden')


class PolicyReader:
    """Use ONLY an independently provisioned target-only read installation token.

    Scope readback is token scope, not proof of full installation selection or
    App identity/grants. Trusted provisioning must attest those separately.
    """
    def __init__(self, token, *, native_token, review_token=None):
        # A read-only probe has no review token at all; routine wiring supplies
        # one explicitly so all three credentials are pairwise distinct.
        tokens = (token, native_token) + (() if review_token is None else (review_token,))
        policy.require(all(type(t) is str and t and not any(c.isspace() for c in t)
                           for t in tokens) and len(set(tokens)) == len(tokens),
                       'policy/native/review credentials must be separate')
        self._token = token
        self._native_token = native_token
        self._opener = build_opener(NoRedirect(), ProxyHandler({}))

    def _get(self, path):
        policy.require(path in (SCOPE, PROTECTION), 'policy endpoint forbidden')
        req = Request(ORIGIN + path, method='GET', headers={
            'Authorization': 'Bearer ' + self._token,
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'blog-policy-reader'})
        try:
            with self._opener.open(req, timeout=30) as response:
                policy.require(response.status == 200 and response.geturl() == ORIGIN + path,
                               'policy HTTP status/URL rejected')
                policy.require(not response.headers.get('Link') and
                               not response.headers.get('Content-Range'),
                               'policy pagination/partial response rejected')
                # HTTPResponse.read(amount) can silently return short EOF. Check
                # framing independently of JSON/schema validity, before parsing.
                def values(name):
                    if hasattr(response.headers, 'get_all'):
                        return response.headers.get_all(name, [])
                    value = response.headers.get(name)
                    return [] if value is None else [value]
                lengths = values('Content-Length')
                encodings = values('Transfer-Encoding')
                policy.require(len(lengths) <= 1 and len(encodings) <= 1 and
                               not (lengths and encodings), 'policy HTTP framing rejected')
                policy.require(not encodings or encodings[0].lower() == 'chunked',
                               'policy transfer encoding rejected')
                declared = None
                if lengths:
                    length = lengths[0]
                    policy.require(type(length) is str and
                                   0 < len(length) <= len(str(LIMIT)) and
                                   all('0' <= c <= '9' for c in length),
                                   'policy content length rejected')
                    declared = int(length)
                    policy.require(0 < declared <= LIMIT, 'policy response byte limit')
                raw = _read_chunked(response) if encodings else response.read(LIMIT + 1)
                policy.require(0 < len(raw) <= LIMIT, 'policy response byte limit')
                policy.require(declared is None or len(raw) == declared,
                               'incomplete policy response rejected')
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    policy.require(key not in result, 'duplicate policy JSON key')
                    result[key] = value
                return result
            def finite(value):
                raise ValueError('nonfinite policy JSON rejected')
            obj = json.loads(raw, object_pairs_hook=unique, parse_constant=finite)
            policy.require(type(obj) is dict, 'policy object required')
            policy.require(not any(k in obj for k in ('errors', 'truncated', 'pageInfo')),
                           'partial/paginated policy envelope forbidden')
            return obj
        except HTTPError as error:
            error.close()  # Never read or log the server's error body/reason.
            raise ValueError('policy read failed; no retry or credential fallback') from None
        except (HTTPException, URLError, OSError, UnicodeError, json.JSONDecodeError):
            # Raw exceptions may contain body, URL, headers or token. No echo.
            raise ValueError('policy read failed; no retry or credential fallback') from None

    def read(self):
        scope = self._get(SCOPE)
        policy.require(type(scope.get('total_count')) is int and scope['total_count'] == 1 and
                       type(scope.get('repositories')) is list and len(scope['repositories']) == 1,
                       'policy token scope must be singleton')
        verify_repository(scope['repositories'][0])
        raw = self._get(PROTECTION)
        policy.require(raw.get('url') == ORIGIN + PROTECTION, 'policy target URL changed')
        checks = raw.get('required_status_checks')
        reviews = raw.get('required_pull_request_reviews')
        policy.require(type(checks) is dict and type(reviews) is dict,
                       'complete status/review policy required')
        policy.require(checks.get('strict') is True, 'strict policy required')
        contexts, rows = checks.get('contexts'), checks.get('checks')
        policy.require(type(contexts) is list and all(type(c) is str and c for c in contexts) and
                       len(set(contexts)) == len(contexts) and type(rows) is list,
                       'complete unique check contexts required')
        policy.require(all(type(r) is dict and type(r.get('context')) is str and
                           type(r.get('app_id')) is int for r in rows), 'check issuer schema')
        policy.require(len({r['context'] for r in rows}) == len(rows) and
                       set(contexts) == {r['context'] for r in rows}, 'check lists disagree')
        for name in REQUIRED_JOBS:
            policy.require(name in contexts and
                           next(r['app_id'] for r in rows if r['context'] == name) == ACTIONS_APP,
                           'required context/issuer changed')
        count = reviews.get('required_approving_review_count')
        policy.require(type(count) is int and 1 <= count <= 6, 'approval count required')
        for key in ('dismiss_stale_reviews', 'require_code_owner_reviews', 'require_last_push_approval'):
            policy.require(reviews.get(key) is True, 'review safeguard changed')
        for key in ('allow_force_pushes', 'allow_deletions'):
            policy.require(type(raw.get(key)) is dict and raw[key].get('enabled') is False,
                           'force/deletion policy changed')
        return {
            'requiresStrictStatusChecks': True, 'requiresStatusChecks': True,
            'requiredStatusCheckContexts': contexts,
            'requiredStatusChecks': [{'context': r['context'], 'app': {'databaseId': r['app_id']}}
                                     for r in rows],
            'requiresApprovingReviews': True, 'requiredApprovingReviewCount': count,
            'dismissesStaleReviews': True, 'requiresCodeOwnerReviews': True,
            'requireLastPushApproval': True, 'allowsForcePushes': False, 'allowsDeletions': False,
            # Preserve ALL REST fields for existing pre/post-review equality guards.
            '_rest_policy': raw,
        }


class PolicyStateMixin:
    """Opt-in native-state adapter; existing orchestrator gates remain unchanged.

    Compose with GitHub only after trusted provisioning binds a PolicyReader.
    No implicit fallback to the original forbidden subtree or owner credential.
    """
    def review_state(self, number):
        policy.require(type(number) is int and number > 0, 'invalid policy PR number')
        reader = getattr(self, 'policy_reader', None)
        policy.require(isinstance(reader, PolicyReader), 'separate policy reader required')
        before = self.get(f'/pulls/{number}')
        policy.metadata(before)
        head, base = before['head']['sha'], before['base']['sha']
        policy.require(self.get('/git/ref/heads/main')['object']['sha'] == base,
                       'policy base/main changed')
        first = reader.read()
        query = '''query($number:Int!) {
          repository(owner:"Harrison-S1", name:"Harrison-S1.github.io") {
            pullRequest(number:$number) {
              reviewDecision mergeStateStatus headRefOid baseRefOid
            }
          }
        }'''
        response = self.request('POST', '/graphql', {'query': query, 'variables': {'number': number}})
        policy.require(type(response) is dict and 'errors' not in response,
                       'native policy state failed; partial data forbidden')
        data = response.get('data')
        policy.require(type(data) is dict and type(data.get('repository')) is dict,
                       'native policy repository missing')
        state = data['repository'].get('pullRequest')
        policy.require(type(state) is dict and
                       state.get('reviewDecision') in ('APPROVED', 'REVIEW_REQUIRED', 'CHANGES_REQUESTED') and
                       state.get('mergeStateStatus') in
                       ('CLEAN', 'BLOCKED', 'BEHIND', 'DIRTY', 'DRAFT', 'HAS_HOOKS', 'UNKNOWN', 'UNSTABLE') and
                       state.get('headRefOid') == head and state.get('baseRefOid') == base,
                       'native policy schema/head/base changed')
        second = reader.read()
        policy.require(first == second, 'policy changed within state read')
        after = self.get(f'/pulls/{number}')
        policy.metadata(after)
        policy.require(after['head']['sha'] == head and after['base']['sha'] == base and
                       self.get('/git/ref/heads/main')['object']['sha'] == base,
                       'policy PR/main changed during read')
        return {**state, 'baseRef': {'branchProtectionRule': first}}


class PolicyGitHub(PolicyStateMixin, GitHub):
    """Concrete opt-in native client; no implicit environment/provisioning path."""
    def __init__(self, token, *, policy_reader):
        policy.require(isinstance(policy_reader, PolicyReader) and
                       token == policy_reader._native_token and token != policy_reader._token,
                       'native client must match separately bound policy reader')
        super().__init__(token)
        self.policy_reader = policy_reader
