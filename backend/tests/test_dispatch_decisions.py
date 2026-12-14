"""Status decisions per outcome: retries are bounded and only for safe failures."""

import pytest

from app.gateways.kannel import DispatchOutcome as O
from app.services import dispatch_service as ds


@pytest.mark.parametrize(
    ("outcome", "attempt", "max_", "status", "retry"),
    [
        (O.SENT, 1, 5, "SENT", False),
        (O.FAILED_PERMANENT, 1, 5, "DEAD", False),
        (O.FAILED_TRANSIENT, 1, 5, "RETRYING", True),
        (O.FAILED_TRANSIENT, 4, 5, "RETRYING", True),
        (O.FAILED_TRANSIENT, 5, 5, "DEAD", False),  # retries exhausted
        (O.FAILED_TRANSIENT, 9, 5, "DEAD", False),
        (O.FAILED_UNCONFIRMED, 1, 5, "FAILED_UNCONFIRMED", False),  # never back to QUEUED/RETRYING
    ],
)
def test_decide_status(outcome, attempt, max_, status, retry):
    new_status, delay = ds.decide_status(outcome, attempt, max_)
    assert new_status == status
    assert (delay is not None) is retry


def test_backoff_is_exponential_and_bounded():
    delays = [ds.retry_backoff_seconds(n) for n in range(1, 12)]
    assert delays[:4] == [30, 60, 120, 240]
    assert max(delays) == ds.settings.retry_max_backoff_seconds
    assert delays == sorted(delays)


def test_ambiguous_never_counts_as_retryable():
    for attempt in range(1, 10):
        assert ds.decide_status(O.FAILED_UNCONFIRMED, attempt, 99)[0] == "FAILED_UNCONFIRMED"


def test_terminal_and_pending_sets_partition_statuses():
    allowed = {"CREATED", "QUEUED", "SUBMITTING", "SENT", "FAILED", "RETRYING", "DEAD", "FAILED_UNCONFIRMED",
               "CANCELLED", "SUPPRESSED"}
    pending, terminal = set(ds.NON_TERMINAL_MESSAGE_STATUSES), set(ds.TERMINAL_MESSAGE_STATUSES)
    assert not pending & terminal
    assert pending | terminal | {"FAILED"} == allowed  # FAILED is a legacy, unused status
