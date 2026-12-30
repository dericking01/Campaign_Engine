from app.services import table_stats


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _DB:
    def __init__(self, rows, fail_on=None):
        self.rows, self.fail_on, self.sql, self.commits, self.rollbacks = rows, fail_on, [], 0, 0

    def execute(self, stmt, params=None):
        s = str(stmt)
        self.sql.append(s)
        if self.fail_on and self.fail_on in s:
            raise RuntimeError("lock timeout")
        return _Result(self.rows)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


ROWS = [
    {"relname": "cooldown_state", "n_live_tup": 1_300_000, "n_mod_since_analyze": 9_000_000},  # bulk delete
    {"relname": "contact_frequency", "n_live_tup": 2_200_000, "n_mod_since_analyze": 100_000},  # 4.5 %: fresh
    {"relname": "dnd_records", "n_live_tup": 50_000, "n_mod_since_analyze": 10_000},  # small change
]


def test_only_tables_past_the_threshold_are_stale():
    assert [t["relname"] for t in table_stats.stale_tables(_DB(ROWS))] == ["cooldown_state"]


def test_refresh_analyzes_stale_tables_only():
    db = _DB(ROWS)
    assert table_stats.refresh_if_stale(db) == ["cooldown_state"]
    analyzed = [s for s in db.sql if s.startswith("ANALYZE")]
    assert analyzed == ["ANALYZE campaign.cooldown_state"]


def test_analyze_failure_is_never_fatal():
    db = _DB(ROWS, fail_on="ANALYZE")
    assert table_stats.refresh_if_stale(db) == []
    assert db.rollbacks == 1


def test_unknown_table_names_are_never_interpolated():
    db = _DB([{"relname": "x; DROP TABLE y", "n_live_tup": 1, "n_mod_since_analyze": 10**7}])
    assert table_stats.refresh_if_stale(db) == []
    assert not any(s.startswith("ANALYZE") for s in db.sql)
