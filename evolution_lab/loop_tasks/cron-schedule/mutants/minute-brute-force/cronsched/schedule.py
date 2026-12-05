"""Finding the next and previous matching times of a schedule.

The search walks month by month and computes the matching days of a month
at once, so that schedules whose next match is decades away stay fast.
"""

from bisect import bisect_left, bisect_right
import calendar
from datetime import date, datetime, timedelta

from .parser import Schedule, parse

HORIZON = timedelta(days=146097)  # 400 Gregorian years: every schedule repeats with this period


def to_datetime(value):
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            raise ValueError('start must be a naive datetime')
        return value
    if isinstance(value, str) and len(value) in (16, 19):
        layout = '%Y-%m-%dT%H:%M' if len(value) == 16 else '%Y-%m-%dT%H:%M:%S'
        if value[4] == '-' and value[:4].isdigit():
            return datetime.strptime(value, layout)
    raise ValueError(f'invalid start time: {value!r}')


def _schedule(expression):
    return expression if isinstance(expression, Schedule) else parse(expression)


def _cron_weekday(year, month, day):
    return (date(year, month, day).weekday() + 1) % 7


def _nearest_weekday(year, month, day, last):
    if day > last:
        return None
    weekday = _cron_weekday(year, month, day)
    if weekday == 6:  # Saturday
        return day - 1 if day > 1 else day + 2
    if weekday == 0:  # Sunday
        return day + 1 if day < last else day - 2
    return day


def month_days(schedule, year, month):
    """Sorted list of the matching days of a month (ignoring the month field)."""
    first_weekday, last = calendar.monthrange(year, month)
    first_weekday = (first_weekday + 1) % 7
    dom, dow = schedule.dom, schedule.dow
    dom_days = {day for day in dom.values if day <= last}
    for offset in dom.last_offsets:
        if last - offset >= 1:
            dom_days.add(last - offset)
    if dom.last_weekday:
        weekday = (first_weekday + last - 1) % 7
        dom_days.add(last - 1 if weekday == 6 else last - 2 if weekday == 0 else last)
    for day in dom.nearest_weekday:
        target = _nearest_weekday(year, month, day, last)
        if target is not None:
            dom_days.add(target)
    dow_days = set()
    for day in range(1, last + 1):
        weekday = (first_weekday + day - 1) % 7
        if (weekday in dow.values or (weekday in dow.last_dows and day + 7 > last)
                or (weekday, (day - 1) // 7 + 1) in dow.nth):
            dow_days.add(day)
    days = dom_days & dow_days if dom.star or dow.star else dom_days | dow_days
    return sorted(days)


def _times_after(schedule, hour, minute, second):
    """All times of day >= (hour, minute, second), ascending."""
    hours, minutes, seconds = schedule.hour_list, schedule.minute_list, schedule.second_list
    for h in hours[bisect_left(hours, hour):]:
        minute_start = bisect_left(minutes, minute) if h == hour else 0
        for m in minutes[minute_start:]:
            second_start = bisect_left(seconds, second) if h == hour and m == minute else 0
            for s in seconds[second_start:]:
                yield h, m, s


def _times_before(schedule, hour, minute, second):
    """All times of day <= (hour, minute, second), descending."""
    hours, minutes, seconds = schedule.hour_list, schedule.minute_list, schedule.second_list
    for h in reversed(hours[:bisect_right(hours, hour)]):
        minute_end = bisect_right(minutes, minute) if h == hour else len(minutes)
        for m in reversed(minutes[:minute_end]):
            second_end = bisect_right(seconds, second) if h == hour and m == minute else len(seconds)
            for s in reversed(seconds[:second_end]):
                yield h, m, s


def _day_ok(schedule, moment, cache={}):
    key = (id(schedule), moment.year, moment.month)
    if key not in cache:
        cache[key] = set(month_days(schedule, moment.year, moment.month))
    return moment.month in schedule.months.values and moment.day in cache[key]


def iter_next(expression, start):
    """Brute force: check every minute of the window."""
    schedule = _schedule(expression)
    start = to_datetime(start)
    limit = datetime.max.replace(microsecond=0)
    if start <= limit - HORIZON:
        limit = start + HORIZON
    minute = start.replace(second=0, microsecond=0)
    while minute <= limit:
        if _day_ok(schedule, minute) and minute.hour in schedule.hours.values and minute.minute in schedule.minutes.values:
            for second in schedule.second_list:
                moment = minute.replace(second=second)
                if start < moment <= limit:
                    yield moment
        if minute.year == 9999 and minute.month == 12 and minute.day == 31 and minute.hour == 23 and minute.minute == 59:
            return
        minute += timedelta(minutes=1)


def iter_prev(expression, start):
    """Brute force: check every minute of the window."""
    schedule = _schedule(expression)
    start = to_datetime(start)
    limit = datetime.min
    if start >= limit + HORIZON:
        limit = start - HORIZON
    minute = start.replace(second=0, microsecond=0)
    while minute >= limit.replace(second=0):
        if _day_ok(schedule, minute) and minute.hour in schedule.hours.values and minute.minute in schedule.minutes.values:
            for second in reversed(schedule.second_list):
                moment = minute.replace(second=second)
                if limit <= moment < start:
                    yield moment
        if minute == datetime.min:
            return
        minute -= timedelta(minutes=1)


def _unused_iter_next(expression, start):
    """Matching datetimes strictly after start, ascending, within the search window."""
    schedule = _schedule(expression)
    start = to_datetime(start)
    floor = start.replace(microsecond=0)
    if floor == datetime.max.replace(microsecond=0):
        return
    first = floor + timedelta(seconds=1)
    limit = datetime.max.replace(microsecond=0)
    if start <= limit - HORIZON:
        limit = start + HORIZON
    year, month = first.year, first.month
    while (year, month) <= (limit.year, limit.month):
        if month in schedule.months.values:
            for day in month_days(schedule, year, month):
                if (year, month, day) < (first.year, first.month, first.day):
                    continue
                if (year, month, day) == (first.year, first.month, first.day):
                    times = _times_after(schedule, first.hour, first.minute, first.second)
                else:
                    times = _times_after(schedule, 0, 0, 0)
                for hour, minute, second in times:
                    moment = datetime(year, month, day, hour, minute, second)
                    if moment > limit:
                        return
                    yield moment
        month += 1
        if month == 13:
            year, month = year + 1, 1


def _unused_iter_prev(expression, start):
    """Matching datetimes strictly before start, descending, within the search window."""
    schedule = _schedule(expression)
    start = to_datetime(start)
    if start.microsecond:
        first = start.replace(microsecond=0)
    elif start == datetime.min:
        return
    else:
        first = start - timedelta(seconds=1)
    limit = datetime.min
    if start >= limit + HORIZON:
        limit = start - HORIZON
    year, month = first.year, first.month
    while (year, month) >= (limit.year, limit.month):
        if month in schedule.months.values:
            for day in reversed(month_days(schedule, year, month)):
                if (year, month, day) > (first.year, first.month, first.day):
                    continue
                if (year, month, day) == (first.year, first.month, first.day):
                    times = _times_before(schedule, first.hour, first.minute, first.second)
                else:
                    times = _times_before(schedule, 23, 59, 59)
                for hour, minute, second in times:
                    moment = datetime(year, month, day, hour, minute, second)
                    if moment < limit:
                        return
                    yield moment
        month -= 1
        if month == 0:
            year, month = year - 1, 12
        if year == 0:
            return


def next_times(expression, start, n=1):
    """The first n matching times strictly after start as 'YYYY-MM-DDTHH:MM:SS' strings."""
    if n < 0:
        raise ValueError('n must not be negative')
    result = []
    if n == 0:
        _schedule(expression)
        to_datetime(start)
        return result
    for moment in iter_next(expression, start):
        result.append(moment.isoformat())
        if len(result) == n:
            break
    return result


def prev_time(expression, start):
    """The latest matching time strictly before start, or None."""
    for moment in iter_prev(expression, start):
        return moment.isoformat()
    return None


def matches(expression, moment):
    """True if the time (microseconds ignored) matches the schedule."""
    schedule = _schedule(expression)
    moment = to_datetime(moment)
    return (moment.month in schedule.months.values and moment.day in month_days(schedule, moment.year, moment.month)
            and moment.hour in schedule.hours.values and moment.minute in schedule.minutes.values
            and moment.second in schedule.seconds.values)
