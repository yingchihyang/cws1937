"""Single-process read-only reconciliation with injectable offline transport."""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import json
import time


@dataclass(frozen=True)
class ReadResponse:
    status: int
    observation: dict | None = None
    etag: str | None = None
    retry_after_seconds: int | None = None
    rate_remaining: int | None = None
    rate_reset_at: int | None = None


class FakeTransport:
    """Return scripted responses and record the GET inputs without network I/O."""

    def __init__(self, responses=()):
        self.responses = deque(responses)
        self.calls = []

    def get(self, resource, *, if_none_match):
        self.calls.append((resource, if_none_match))
        return self.responses.popleft()


class Gateway:
    """Cache per-resource observations and respect global server backoff."""

    def __init__(self, transport, *, clock=time.time):
        self.transport = transport
        self.clock = clock
        self._cache = {}
        self._requests = 0
        self._retry_at = None
        self._remaining = None
        self._reset_at = None

    def status(self):
        return {
            'request_count': self._requests,
            'transport': 'fake' if isinstance(self.transport, FakeTransport) else 'injected',
            'rate_remaining': self._remaining,
            'rate_reset_at': self._reset_at,
            'retry_at': self._retry_at,
        }

    def reconcile(self, resource):
        """Return the observation with an explicit freshness/result state."""
        now = self.clock()
        etag, cached = self._cache.get(resource, (None, None))
        if self._reset_at is not None and now >= self._reset_at:
            self._remaining = self._reset_at = None
        if self._retry_at is not None and now >= self._retry_at:
            self._retry_at = None
        if self._retry_at is not None or self._remaining == 0:
            return self._result('deferred', cached)

        self._requests += 1
        if self._remaining is not None:
            self._remaining -= 1
        response = self.transport.get(resource, if_none_match=etag)
        if response.rate_remaining is not None:
            self._remaining = response.rate_remaining
        if response.rate_reset_at is not None:
            self._reset_at = response.rate_reset_at
        if response.retry_after_seconds is not None:
            self._retry_at = self.clock() + response.retry_after_seconds
        elif response.status == 429 or (response.status == 403 and self._remaining == 0):
            self._retry_at = self.clock() + 60

        if response.status == 200 and isinstance(response.observation, dict):
            self._cache[resource] = (response.etag, deepcopy(response.observation))
            return self._result('refreshed', response.observation)
        if response.status == 304 and etag is not None:
            if response.etag is not None:
                self._cache[resource] = (response.etag, cached)
            return self._result('revalidated', cached)
        return self._result('response_error', cached, http_status=response.status)

    @staticmethod
    def _result(state, observation, **details):
        return {'state': state, 'observation': deepcopy(observation)} | details


def compare_canary(status_json, legacy):
    """Compare a canary snapshot with a synthetic, already-normalized legacy observation."""
    snapshot = json.loads(status_json)
    if legacy['provenance'] != 'synthetic':
        raise ValueError('expected a synthetic legacy observation')
    local = snapshot['task']
    if legacy['task_id'] != local['id']:
        raise ValueError('legacy observation is for a different task')
    same_head = local['head_sha'] is not None and local['head_sha'] == legacy['head_sha']
    review = snapshot['latest_review']
    local_review = None
    if same_head and review and review['head_sha'] == local['head_sha']:
        local_review = review['event_type']
    return {
        'schema_version': 1, 'provenance': 'synthetic', 'task_id': local['id'],
        'local_head_sha': local['head_sha'], 'legacy_head_sha': legacy['head_sha'],
        'same_head': same_head,
        'local_status': local['status'], 'legacy_status': legacy['status'],
        'status_matches': local['status'] == legacy['status'] if same_head else None,
        'local_review': local_review, 'legacy_review': legacy['review'],
        'review_matches': local_review == legacy['review'] if local_review is not None else None,
        'github': snapshot['github'],
    }
