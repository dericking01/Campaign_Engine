import pytest

from app.maintenance import merge_bases


def test_refuses_when_merged_bases_are_still_used():
    plan = {"blocking_references": {"campaigns": 1}}
    with pytest.raises(SystemExit, match="still referenced"):
        merge_bases.apply(object(), 11, [10], "X", plan)
