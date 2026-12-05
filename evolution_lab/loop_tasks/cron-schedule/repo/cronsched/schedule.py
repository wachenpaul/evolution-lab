"""Finding matching times (first draft: checks every minute)."""

from datetime import datetime, timedelta

from .parser import Schedule, parse


def to_datetime(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def _schedule(expression):
    return expression if isinstance(expression, Schedule) else parse(expression)


def matches(expression, moment):
    schedule = _schedule(expression)
    moment = to_datetime(moment)
    weekday = (moment.weekday() + 1) % 7
    return (moment.minute in schedule.minutes.values and moment.hour in schedule.hours.values
            and moment.day in schedule.dom.values and moment.month in schedule.months.values
            and weekday in schedule.dow.values and moment.second == 0)


def next_times(expression, start, n=1):
    schedule = _schedule(expression)
    moment = to_datetime(start).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = moment + timedelta(days=31)  # TODO: the real search window is 400 years
    result = []
    while len(result) < n and moment <= limit:
        if matches(schedule, moment):
            result.append(moment.isoformat())
        moment += timedelta(minutes=1)
    return result


def prev_time(expression, start):
    raise NotImplementedError('prev_time is not implemented yet')
