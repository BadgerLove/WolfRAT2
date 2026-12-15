"""Shared test set-up.

safe_store keeps per-run state (which files failed to load, whether the owner
has been shown the message); every test starts from a fresh run so one test's
damaged file never holds another test's saves (review-1215 17-core pattern 1).
"""

import pytest

from wolfrat import safe_store


@pytest.fixture(autouse=True)
def _fresh_safe_store():
    safe_store.reset()
    yield
    safe_store.reset()
