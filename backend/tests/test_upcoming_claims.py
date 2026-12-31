import re

from app.services import upcoming_claims as uc


def test_each_claim_uses_its_own_rule_parameters():
    sql = uc.held_sql(2, "EXCLUDE_SUBSCRIBED", None, [("EXCLUDE_SUBSCRIBED", None), ("TARGET_ACTIVE_SUBSCRIBERS", "AT_RISK")])
    for k in (0, 1):
        assert f":excluded_{k}" in sql and f":category_{k}" in sql and f":quota_{k}" in sql
    assert ":segment_1" in sql and ":segment_0" not in sql
    # the campaign's own rules keep the plain names
    assert re.search(r":excluded\b", sql) and re.search(r":category\b", sql)


def test_claims_are_chained_and_counted_separately():
    sql = uc.held_sql(3, "EXCLUDE_SUBSCRIBED", None, [("EXCLUDE_SUBSCRIBED", None)] * 3)
    p2 = sql[sql.index("p2 AS"):sql.index("own AS")]
    assert "FROM p0 WHERE" in p2 and "FROM p1 WHERE" in p2  # never re-picks an earlier claim's customers
    assert "ORDER BY x.customer_msisdn LIMIT :quota_2" in p2  # the audience job's own order
    assert all(f"AS h{k}" in sql for k in range(3))


def test_no_claims_means_no_query():
    class DB:
        def execute(self, *a, **k):
            raise AssertionError("no query expected")

    assert uc.zone_held(DB(), base_id=1, base_version_id=1, zone="Z", cycle=1, excluded=[], category="GENERAL",
                        policy="EXCLUDE_SUBSCRIBED", segment=None, claims=[]) == []
