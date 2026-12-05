"""Pure helpers: evaluating the audit criteria on data read from the dashboard. First draft, see the statement."""
import datetime


def is_inactive(last_login_iso, as_of_iso, days):
    """last_login_iso is the UTC timestamp of the user's last login (or None), as_of_iso the dashboard date."""
    if last_login_iso is None:
        return False
    last = datetime.datetime.strptime(last_login_iso, '%Y-%m-%dT%H:%M:%SZ')
    as_of = datetime.datetime.strptime(as_of_iso, '%Y-%m-%d')
    return (as_of - last).days >= days


def table_level_match(user, criteria, as_of_iso):
    """Criteria that can be decided from the user table alone: roles, statuses, inactive_days."""
    if criteria.get('roles') is not None and user['role'] not in criteria['roles']:
        return False
    if criteria.get('statuses') is not None and user['status'] not in criteria['statuses']:
        return False
    if criteria.get('inactive_days') is not None and not is_inactive(user['last_login'], as_of_iso, criteria['inactive_days']):
        return False
    return True
