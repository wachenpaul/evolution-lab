from audit.criteria import is_inactive, table_level_match


def test_never_logged_in_counts_as_inactive():
    assert is_inactive(None, '2026-03-01', 30)


def test_limit_is_exclusive():
    assert not is_inactive('2026-01-30T23:59:59Z', '2026-03-01', 30)
    assert is_inactive('2026-01-29T00:00:01Z', '2026-03-01', 30)


def test_calendar_days_in_utc():
    # 90 calendar days apart, although less than 90 * 24 hours
    assert not is_inactive('2025-12-01T23:59:59Z', '2026-03-01', 90)
    assert is_inactive('2025-11-30T23:59:59Z', '2026-03-01', 90)


def test_roles_and_statuses():
    user = {'role': 'editor', 'status': 'active', 'last_login': '2026-02-27T10:00:00Z'}
    assert table_level_match(user, {'roles': ['editor'], 'statuses': None, 'inactive_days': None}, '2026-03-01')
    assert not table_level_match(user, {'roles': ['admin'], 'statuses': None, 'inactive_days': None}, '2026-03-01')
