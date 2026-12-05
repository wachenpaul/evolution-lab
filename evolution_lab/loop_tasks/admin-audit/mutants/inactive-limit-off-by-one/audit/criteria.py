"""Pure helpers: evaluating the audit criteria on data read from the dashboard."""
import datetime


def is_inactive(last_login_iso, as_of_iso, days):
    """True if the user never logged in, or the UTC calendar date of the last login is more than `days` days before as_of."""
    if last_login_iso is None:
        return True
    last = datetime.datetime.strptime(last_login_iso, '%Y-%m-%dT%H:%M:%SZ').date()
    as_of = datetime.date.fromisoformat(as_of_iso)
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


def detail_match(user, details, criteria):
    """details: {'mfa_enabled': bool, 'api_keys': [{'id', 'status', 'created_by'}]}"""
    if criteria.get('mfa_enabled') is not None and details['mfa_enabled'] != criteria['mfa_enabled']:
        return False
    wanted = criteria.get('api_key_created_by_other')
    if wanted is not None:
        other = any(k['status'] == 'active' and k['created_by'] != user['username'] for k in details['api_keys'])
        if other != wanted:
            return False
    return True
