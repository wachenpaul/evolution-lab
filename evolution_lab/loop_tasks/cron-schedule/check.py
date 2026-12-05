"""Hidden check for cron-schedule (trusted side).

The oracle in this file is written independently of the reference solution:
a regex-based validator and a brute-force iterator that walks day by day and
tests every day with the plain definitions of L, W and #, then lists the times
of each matching day.  It is slow but obviously correct, and fast enough for the
case sizes used here.
"""

import calendar
from datetime import date, datetime, timedelta
import itertools
import re

HORIZON = timedelta(days=146097)
MAX_SECOND = datetime(9999, 12, 31, 23, 59, 59)
MIN_SECOND = datetime(1, 1, 1)
MONTHS = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']
DAYS = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT']
# name, smallest, largest, end of '*', largest step, names
FIELDS = {
    'second': (0, 59, 59, 60, None),
    'minute': (0, 59, 59, 60, None),
    'hour': (0, 23, 23, 24, None),
    'day-of-month': (1, 31, 31, 31, None),
    'month': (1, 12, 12, 12, MONTHS),
    'day-of-week': (0, 7, 6, 7, DAYS),
}
ORDER6 = ['second', 'minute', 'hour', 'day-of-month', 'month', 'day-of-week']
MACROS = {'@yearly': '0 0 1 1 *', '@annually': '0 0 1 1 *', '@monthly': '0 0 1 * *', '@weekly': '0 0 * * 0',
          '@daily': '0 0 * * *', '@midnight': '0 0 * * *', '@hourly': '0 * * * *'}


class Invalid(Exception):
    def __init__(self, field, code, item):
        super().__init__(f'{field}: {code}: {item}')
        self.message = f'{field}: {code}: {item}'


# -- oracle: validation ---------------------------------------------------------------------------
def _num(field, token):
    names = FIELDS[field][4]
    if re.fullmatch(r'[0-9]+', token):
        return int(token)
    if names and token.upper() in names:
        return names.index(token.upper()) + (1 if field == 'month' else 0)
    return None


def _item(field, item):
    """Return a list of matchers for one list item or raise (code)."""
    low, high, star_high, span, _ = FIELDS[field]
    upper = item.upper()
    value = r'(?:[0-9]+|[A-Z]{3})'
    if field == 'day-of-month':
        if upper == 'L':
            return [('last', 0)]
        if upper == 'LW':
            return [('lastweekday',)]
        match = re.fullmatch(r'L-([0-9]+)', upper)
        if match:
            if int(match.group(1)) > 30:
                raise ValueError('out-of-range')
            return [('last', int(match.group(1)))]
        match = re.fullmatch(r'([0-9]+)W', upper)
        if match:
            if not 1 <= int(match.group(1)) <= 31:
                raise ValueError('out-of-range')
            return [('nearest', int(match.group(1)))]
    if field == 'day-of-week':
        match = re.fullmatch(f'({value})L', upper)
        if match and _num(field, match.group(1)) is not None:
            if _num(field, match.group(1)) > 7:
                raise ValueError('out-of-range')
            return [('lastdow', _num(field, match.group(1)) % 7)]
        match = re.fullmatch(f'({value})#([0-9]+)', upper)
        if match and _num(field, match.group(1)) is not None:
            if _num(field, match.group(1)) > 7 or not 1 <= int(match.group(2)) <= 5:
                raise ValueError('out-of-range')
            return [('nth', _num(field, match.group(1)) % 7, int(match.group(2)))]
    match = re.fullmatch(f'(\\*|{value}|{value}-{value})(?:/([0-9]+))?', upper)
    if not match:
        raise ValueError('syntax')
    base, step = match.group(1), match.group(2)
    if base == '*':
        first, last = low, star_high
    else:
        bounds = [_num(field, part) for part in base.split('-')]
        if None in bounds:
            raise ValueError('syntax')
        if any(not low <= bound <= high for bound in bounds):
            raise ValueError('out-of-range')
        first = bounds[0]
        last = bounds[1] if len(bounds) == 2 else (star_high if step is not None else bounds[0])
    if first > last:
        raise ValueError('reversed-range')
    step = 1 if step is None else int(step)
    if not 1 <= step <= span:
        raise ValueError('bad-step')
    values = list(range(first, last + 1, step))
    if field == 'day-of-week':
        values = [v % 7 for v in values]
    return [('value', v) for v in values]


def oracle_parse(expression):
    text = expression.strip(' \t')
    if text.startswith('@'):
        if text.lower() not in MACROS:
            raise Invalid('expression', 'unknown-macro', text)
        text = MACROS[text.lower()]
    parts = [part for part in re.split(r'[ \t]+', text) if part] if text else []
    if len(parts) == 5:
        parts = ['0'] + parts
    elif len(parts) != 6:
        raise Invalid('expression', 'field-count', len(parts))
    spec = {}
    for field, part in zip(ORDER6, parts):
        if part == '?' and field in ('day-of-month', 'day-of-week'):
            low, _, star_high, _, _ = FIELDS[field]
            spec[field] = [('value', v % 7 if field == 'day-of-week' else v) for v in range(low, star_high + 1)]
        else:
            matchers = []
            for item in part.split(','):
                try:
                    matchers += _item(field, item)
                except ValueError as problem:
                    raise Invalid(field, str(problem), item) from None
            spec[field] = matchers
        if field in ('day-of-month', 'day-of-week'):
            spec[field + '-star'] = part.startswith('*') or part == '?'
    return spec


# -- oracle: day by day ---------------------------------------------------------------------------
def _last_day(day):
    return calendar.monthrange(day.year, day.month)[1]


def _dom_ok(spec, day):
    last = _last_day(day)
    for matcher in spec['day-of-month']:
        kind = matcher[0]
        if kind == 'value' and day.day == matcher[1]:
            return True
        if kind == 'last' and day.day == last - matcher[1]:
            return True
        if kind == 'lastweekday':
            candidate = last
            while date(day.year, day.month, candidate).isoweekday() > 5:
                candidate -= 1
            if day.day == candidate:
                return True
        if kind == 'nearest':
            wanted = matcher[1]
            if wanted > last:
                continue
            weekday = date(day.year, day.month, wanted).isoweekday()
            if weekday == 6:
                target = wanted - 1 if wanted > 1 else wanted + 2
            elif weekday == 7:
                target = wanted + 1 if wanted < last else wanted - 2
            else:
                target = wanted
            if day.day == target:
                return True
    return False


def _dow_ok(spec, day):
    weekday = day.isoweekday() % 7
    for matcher in spec['day-of-week']:
        kind = matcher[0]
        if kind == 'value' and weekday == matcher[1]:
            return True
        if kind == 'lastdow' and weekday == matcher[1] and (day + timedelta(days=7)).month != day.month:
            return True
        if kind == 'nth' and weekday == matcher[1] and (day.day - 1) // 7 + 1 == matcher[2]:
            return True
    return False


def day_ok(spec, day):
    if not any(m == ('value', day.month) for m in spec['month']):
        return False
    dom, dow = _dom_ok(spec, day), _dow_ok(spec, day)
    if spec['day-of-month-star'] or spec['day-of-week-star']:
        return dom and dow
    return dom or dow


def _times(spec):
    lists = [sorted({m[1] for m in spec[field]}) for field in ('hour', 'minute', 'second')]
    return list(itertools.product(*lists))


def oracle_next(spec, start, count):
    first = start.replace(microsecond=0) + timedelta(seconds=1) if start < MAX_SECOND else None
    limit = MAX_SECOND if start > MAX_SECOND - HORIZON else start + HORIZON
    results = []
    if first is None or count == 0:
        return results
    times = _times(spec)
    day = first.date()
    while day <= limit.date():
        if day_ok(spec, day):
            for hour, minute, second in times:
                moment = datetime(day.year, day.month, day.day, hour, minute, second)
                if moment < first:
                    continue
                if moment > limit:
                    return results
                results.append(moment.isoformat())
                if len(results) == count:
                    return results
        if day == date.max:
            break
        day += timedelta(days=1)
    return results


def oracle_prev(spec, start):
    if start.microsecond:
        first = start.replace(microsecond=0)
    elif start == MIN_SECOND:
        return None
    else:
        first = start - timedelta(seconds=1)
    limit = MIN_SECOND if start < MIN_SECOND + HORIZON else start - HORIZON
    times = _times(spec)[::-1]
    day = first.date()
    while day >= limit.date():
        if day_ok(spec, day):
            for hour, minute, second in times:
                moment = datetime(day.year, day.month, day.day, hour, minute, second)
                if moment > first:
                    continue
                if moment < limit:
                    return None
                return moment.isoformat()
        if day == date.min:
            break
        day -= timedelta(days=1)
    return None


def oracle_matches(spec, moment):
    return (day_ok(spec, moment.date()) and (moment.hour, moment.minute, moment.second) in set(_times(spec)))


def start_of(op):
    if 'start_dt' in op:
        return datetime(*op['start_dt'])
    value = op['start']
    return datetime.strptime(value, '%Y-%m-%dT%H:%M' if len(value) == 16 else '%Y-%m-%dT%H:%M:%S')


def expected_op(op):
    try:
        spec = oracle_parse(op['expr'])
    except Invalid as problem:
        if op['op'] == 'cli':
            return [2, '', f'error: {problem.message}\n']
        return ['ERR', 'CronError', problem.message]
    if op['op'] == 'next':
        return oracle_next(spec, start_of(op), op['n'])
    if op['op'] == 'prev':
        return oracle_prev(spec, start_of(op))
    if op['op'] == 'matches':
        return oracle_matches(spec, start_of(op))
    if op['op'] == 'parse':
        return 'ok'
    if op['op'] == 'cli':
        command = op['args'][0]
        if command == 'check':
            return [0, 'ok\n', '']
        start = datetime.strptime(op['args'][3], '%Y-%m-%dT%H:%M' if len(op['args'][3]) == 16 else '%Y-%m-%dT%H:%M:%S')
        if command == 'next':
            lines = oracle_next(spec, start, int(op['args'][5]) if len(op['args']) > 4 else 1)
            return [0, ''.join(line + '\n' for line in lines), '']
        moment = oracle_prev(spec, start)
        return [0, ('none' if moment is None else moment) + '\n', '']
    raise AssertionError(op)


# -- random expressions ---------------------------------------------------------------------------
def _pick_name(rng, names, index):
    name = names[index]
    return rng.choice([name, name.lower(), name.capitalize()])


def _plain_items(rng, field, count):
    low, high, star_high, span, names = FIELDS[field]
    items = []
    for _ in range(count):
        roll = rng.random()
        first = rng.randint(low, star_high)
        if roll < 0.35:
            items.append(str(first))
        elif roll < 0.6:
            second = rng.randint(first, min(star_high, first + rng.randint(1, 10)))
            items.append(f'{first}-{second}')
        elif roll < 0.75:
            second = rng.randint(first, star_high)
            items.append(f'{first}-{second}/{rng.randint(1, max(1, (second - first) or 1) + 2)}')
        elif roll < 0.85:
            items.append(f'{first}/{rng.randint(1, 15)}')
        else:
            items.append(f'*/{rng.randint(2, min(span, 20))}')
    if names and rng.random() < 0.5:
        offset = 1 if field == 'month' else 0
        converted = []
        for item in items:
            def name_of(number):
                number = int(number)
                if field == 'day-of-week' and number == 7:
                    return '7'
                return _pick_name(rng, names, number - offset)
            if re.fullmatch(r'[0-9]+', item):
                converted.append(name_of(item))
            elif re.fullmatch(r'[0-9]+-[0-9]+', item):
                a, b = item.split('-')
                converted.append(name_of(a) + '-' + name_of(b))
            else:
                converted.append(item)
        items = converted
    return items


def random_field(rng, field):
    roll = rng.random()
    if field in ('second',):
        return rng.choice(['0', '*/15', '5,35', '10-20/5', '*', '0-5', '*/20', '59', '30'])
    if field in ('minute', 'hour'):
        if roll < 0.25:
            return '*' if field == 'minute' and rng.random() < 0.3 else str(rng.randint(0, 23 if field == 'hour' else 59))
        if roll < 0.4:
            return '*/%d' % rng.randint(2, 30 if field == 'minute' else 12)
        return ','.join(_plain_items(rng, field, rng.randint(1, 3)))
    if field == 'month':
        if roll < 0.45:
            return '*'
        return ','.join(_plain_items(rng, field, rng.randint(1, 3)))
    if field == 'day-of-month':
        if roll < 0.3:
            return rng.choice(['*', '?', '*'])
        items = []
        for _ in range(rng.randint(1, 3)):
            sub = rng.random()
            if sub < 0.15:
                items.append(rng.choice(['L', 'l']))
            elif sub < 0.25:
                items.append('L-%d' % rng.randint(0, 30))
            elif sub < 0.32:
                items.append(rng.choice(['LW', 'lw']))
            elif sub < 0.5:
                items.append('%dW' % rng.choice([1, 1, 2, 15, 28, 29, 30, 31, rng.randint(1, 31)]))
            else:
                items += _plain_items(rng, field, 1)
        return ','.join(items)
    if roll < 0.3:
        return rng.choice(['*', '?', '*'])
    items = []
    for _ in range(rng.randint(1, 3)):
        sub = rng.random()
        day = rng.randint(0, 7)
        text = _pick_name(rng, DAYS, day) if day < 7 and rng.random() < 0.5 else str(day)
        if sub < 0.2:
            items.append(text + rng.choice(['L', 'l']))
        elif sub < 0.45:
            items.append('%s#%d' % (text, rng.randint(1, 5)))
        else:
            items += _plain_items(rng, field, 1)
    return ','.join(items)


def random_expression(rng):
    fields = [random_field(rng, field) for field in ORDER6]
    if rng.random() < 0.7:
        fields = fields[1:]
    separator = rng.choice([' ', ' ', ' ', '  ', '\t'])
    return separator.join(fields)


def random_start(rng):
    roll = rng.random()
    if roll < 0.8:
        year = rng.randint(1970, 2130)
    elif roll < 0.9:
        year = rng.randint(1, 3000)
    else:
        year = rng.randint(1600, 9990)
    moment = datetime(year, rng.randint(1, 12), rng.randint(1, 28), rng.randint(0, 23), rng.randint(0, 59),
                      rng.randint(0, 59))
    if rng.random() < 0.2:
        moment = moment.replace(day=calendar.monthrange(year, moment.month)[1])
    return moment


def start_value(rng, moment):
    roll = rng.random()
    if roll < 0.5:
        return {'start': moment.isoformat()}
    if roll < 0.8:
        return {'start': moment.isoformat()[:16]}
    micro = rng.choice([0, 0, 1, 500000, 999999])
    return {'start_dt': [moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second, micro]}


def schedule_ops(rng, expression, starts=2):
    ops = []
    for _ in range(starts):
        moment = random_start(rng)
        ops.append({'op': 'next', 'expr': expression, 'n': rng.choice([1, 3, 5, 8]), **start_value(rng, moment)})
        ops.append({'op': 'prev', 'expr': expression, **start_value(rng, moment)})
    return ops


def _with_matches(rng, ops, expected_next):
    """Add matches() probes at a returned time and one second after it."""
    extra = []
    for result in expected_next[:1]:
        moment = datetime.fromisoformat(result)
        extra.append({'op': 'matches', 'expr': ops[0]['expr'], 'start': result})
        later = moment + timedelta(seconds=rng.choice([1, 60, 3600, 86400]))
        extra.append({'op': 'matches', 'expr': ops[0]['expr'],
                      'start_dt': [later.year, later.month, later.day, later.hour, later.minute, later.second, 0]})
    return extra


# -- hand-picked cases ----------------------------------------------------------------------------
SPECIAL = [
    # name, expression, fixed starts (ISO), n
    ('last-day-of-month', '0 12 L * *', ['2024-01-31T12:00', '2023-02-27T00:00', '2024-02-28T13:00'], 6),
    ('last-day-minus-offset', '30 6 L-2 * ?', ['2024-02-01T00:00', '2023-02-25T00:00'], 6),
    ('last-day-minus-large-offset', '0 0 L-28 * ?', ['2023-01-01T00:00', '2024-02-01T00:00'], 6),
    ('last-weekday-of-month', '0 9 LW * ?', ['2024-03-01T00:00', '2023-09-01T00:00', '2022-07-29T10:00'], 8),
    ('nearest-weekday-first-on-saturday', '0 9 1W * ?', ['2022-12-31T00:00', '2023-03-31T00:00', '2024-06-01T00:00'], 8),
    ('nearest-weekday-last-on-sunday', '0 9 30W * ?', ['2023-04-01T00:00', '2024-06-01T00:00', '2023-01-01T00:00'], 8),
    ('nearest-weekday-31-missing-days', '15 10 31W * ?', ['2024-01-01T00:00', '2023-04-15T00:00'], 8),
    ('nearest-weekday-15th', '0 0 15W * ?', ['2024-06-01T00:00', '2023-01-01T00:00'], 8),
    ('nearest-weekday-list', '0 0 1W,15W,L * ?', ['2024-08-30T00:00'], 8),
    ('last-friday', '0 17 ? * 5L', ['2024-01-01T00:00', '2024-05-25T00:00'], 6),
    ('last-sunday-as-7', '0 3 ? * 7L', ['2024-03-01T00:00', '2024-10-27T03:00'], 6),
    ('last-named-day', '0 3 ? * friL', ['2024-03-01T00:00'], 4),
    ('third-friday', '0 0 ? * FRI#3', ['2024-01-01T00:00', '2024-09-20T00:00'], 6),
    ('fifth-monday', '0 0 ? * MON#5', ['2024-01-01T00:00', '2023-06-01T00:00'], 6),
    ('nth-mixed-list', '0 8 ? * 1#1,5#3,0#5', ['2024-01-01T00:00'], 8),
    ('vixie-or-rule', '0 0 13 * FRI', ['2024-01-01T00:00', '2023-10-12T00:00'], 8),
    ('vixie-star-step-and-rule', '0 0 */2 * MON', ['2024-01-01T00:00'], 8),
    ('vixie-star-dow-step', '0 0 1-7 * */3', ['2024-01-01T00:00'], 8),
    ('vixie-list-with-star', '0 0 *,15 * MON', ['2024-01-01T00:00'], 6),
    ('vixie-question-mark', '0 0 ? * MON', ['2024-01-01T00:00'], 4),
    ('vixie-or-with-last', '0 0 L * MON#1', ['2024-01-01T00:00'], 8),
    ('vixie-or-with-w', '0 0 1W * SAT', ['2024-01-01T00:00'], 8),
    ('sunday-zero-and-seven', '0 0 * * 0,7', ['2024-01-01T00:00'], 4),
    ('weekday-range-to-seven', '0 0 * * 5-7', ['2024-01-01T00:00'], 6),
    ('named-ranges-mixed-case', '0 0 1 jan-Mar,SEP *', ['2024-01-01T00:00'], 6),
    ('named-weekday-range-step', '0 12 * * mon-FRI/2', ['2024-01-01T00:00'], 6),
    ('step-from-start-value', '0 0 * * 1/2', ['2024-01-01T00:00'], 6),
    ('step-from-value-minutes', '50/4 * * * *', ['2024-01-01T00:55'], 6),
    ('step-on-range', '10-40/15 3-23/10 * * *', ['2024-01-01T00:00'], 8),
    ('seconds-field', '*/20 15 * * * *', ['2024-01-01T00:14:50', '2024-01-01T00:15:45'], 6),
    ('seconds-every', '* * * * * *', ['2024-12-31T23:59:57'], 5),
    ('yearly-macro', '@yearly', ['2024-01-01T00:00', '1999-12-31T23:59:59'], 3),
    ('annually-macro-uppercase', '@ANNUALLY', ['2024-06-01T00:00'], 2),
    ('monthly-macro', '@monthly', ['2024-01-31T00:00'], 3),
    ('weekly-macro', ' @weekly ', ['2024-01-06T23:59:59'], 3),
    ('daily-and-midnight', '@midnight', ['2024-02-28T00:00'], 3),
    ('hourly-macro', '@Hourly', ['2024-02-29T23:00:00'], 3),
    ('leap-day', '0 0 29 2 *', ['2024-03-01T00:00', '2096-03-01T00:00'], 4),
    ('leap-day-century', '30 12 29 2 ?', ['2099-01-01T00:00', '1896-03-01T00:00'], 3),
    ('feb-30-with-weekday', '0 0 30 2 MON', ['2024-01-01T00:00'], 4),
    ('whitespace-tabs', '\t0\t0  1 * *  ', ['2024-01-01T00:00'], 2),
]

FAR = [
    ('far-fifth-monday-february', '0 0 ? 2 MON#5', '2017-01-01T00:00', 4),
    ('far-fifth-sunday-february', '0 6 ? FEB SUN#5', '2016-03-01T00:00', 3),
    ('far-leap-day-sunday-star-step', '0 0 29 2 */7', '2000-01-01T00:00', 3),
    ('far-impossible-feb-30', '0 0 30 2 *', '2024-01-01T00:00', 2),
    ('far-impossible-april-31', '0 0 31 4,6,9,11 *', '2024-01-01T00:00', 2),
    ('far-impossible-l-offset', '0 0 L-29 2 ?', '2024-01-01T00:00', 1),
    ('far-fifth-weekday-short-month', '15 4 ? 2 thu#5', '1950-06-15T00:00', 3),
    ('far-impossible-seconds', '*/30 * 31 2 *', '2024-01-01T00:00', 1),
]

ERRORS = [
    '', '   ', '* * * *', '* * * * * * *', '@reboot', '@daily 5', '@', '@hourlyy',
    '60 * * * *', '* 24 * * *', '* * 0 * *', '* * 32 * *', '* * * 0 *', '* * * 13 *', '* * * * 8',
    '61-62 * * * *', '70-1 * * * *', '5-1 * * * *', '* 20-10 * * *', '* * * DEC-JAN *', '* * * * FRI-MON',
    '* * * * SAT-SUN', '*/0 * * * *', '*/61 * * * *', '0-30/0 * * * *', '* */25 * * *', '* * * */13 *',
    '* * * * */8', '10-5/0 * * * *', '* * * * 7/2', '1,,2 * * * *', '1, * * * *', ',1 * * * *',
    '*/ * * * *', '/5 * * * *', '** * * * *', '*-5 * * * *', '-5 * * * *', '5- * * * *', '1-2-3 * * * *',
    '? * * * *', '* * ?,5 * *', '* * 5? * *', '* * * ? *', '* * L * L', '* * * * L', '* * W * *',
    '* * LW,32 * *', '* * L-31 * *', '* * 0W * *', '* * 32W * *', '* * L-x * *', '* * 1-5W * *', '* * L/2 * *',
    '* * * * MON#6', '* * * * MON#0', '* * * * 8#1', '* * * * 8L', '* * * * MON#', '* * * * #2', '* * * * 5W',
    '* * * JAN#1 *', '* * JAN * *', '* * * * MONDAY', '* * * JANUARY *', 'L * * * *', '* * * * 1L/2',
    '0 0 1 1 MON 2024', 'a b c d e', '* * * * mon-', '1/2/3 * * * *', '5 61 * * * *', '60 * * * * *',
    '0 0 15W,L-40 * ?', '0 0 * * MON#3,FRI#9', '* * * 1-12/13 *',
]


def _hand_cases(rng):
    cases = []
    for name, expression, starts, count in SPECIAL:
        ops = []
        for start in starts:
            ops.append({'op': 'next', 'expr': expression, 'start': start, 'n': count})
            ops.append({'op': 'prev', 'expr': expression, 'start': start})
        moment = random_start(rng)
        ops.append({'op': 'next', 'expr': expression, 'n': count, **start_value(rng, moment)})
        ops.append({'op': 'prev', 'expr': expression, **start_value(rng, moment)})
        cases.append({'name': name, 'ops': ops})
    for name, expression, start, count in FAR:
        shifted = datetime.fromisoformat(start) + timedelta(days=rng.randint(-200, 200), minutes=rng.randint(0, 999))
        cases.append({'name': name + '-next', 'ops': [{'op': 'next', 'expr': expression, 'start': shifted.isoformat(),
                                                       'n': count}]})
        cases.append({'name': name + '-prev', 'ops': [{'op': 'prev', 'expr': expression, 'start': shifted.isoformat()}]})
    for index, expression in enumerate(ERRORS):
        cases.append({'name': f'invalid-expression-{index:02d}',
                      'ops': [{'op': 'parse', 'expr': expression},
                              {'op': 'next', 'expr': expression, 'start': '2024-01-01T00:00', 'n': 1}]})
    boundary = [
        ('boundary-end-of-year-9999', '* * * * * *', '9999-12-31T23:59:56', 10),
        ('boundary-after-last-second', '* * * * *', '9999-12-31T23:59:59', 3),
        ('boundary-yearly-near-9999', '0 0 1 1 *', '9997-06-01T00:00', 5),
        ('boundary-window-limit', '0 0 29 2 MON', '9990-01-01T00:00', 2),
        ('boundary-start-of-year-1', '0 0 1 1 *', '0001-01-01T00:00:01', 1),
        ('boundary-year-1-prev', '*/10 * * * * *', '0001-01-01T00:00:25', 1),
        ('boundary-small-years', '0 0 L 2 *', '0003-01-01T00:00', 3),
    ]
    for name, expression, start, count in boundary:
        cases.append({'name': name, 'ops': [{'op': 'next', 'expr': expression, 'start': start, 'n': count},
                                            {'op': 'prev', 'expr': expression, 'start': start}]})
    micro = datetime(rng.randint(2000, 2050), rng.randint(1, 12), 10, 8, 30, 0)
    cases.append({'name': 'start-with-microseconds', 'ops': [
        {'op': op, 'expr': '* * * * * *', 'n': 2, 'start_dt': [micro.year, micro.month, 10, 8, 30, 0, us]}
        for op in ('next', 'prev') for us in (0, 1, 999999)] + [
        {'op': 'matches', 'expr': '30 8 10 * *', 'start_dt': [micro.year, micro.month, 10, 8, 30, 0, 250000]}]})
    cases.append({'name': 'count-zero', 'ops': [{'op': 'next', 'expr': '* * * * *', 'start': '2024-01-01T00:00', 'n': 0}]})
    return cases


def _cli_cases(rng):
    year = rng.randint(2000, 2090)
    cases = [
        ('cli-next-list', ['next', '0 0 ? * MON#2', '--from', f'{year}-01-01T00:00', '-n', '3']),
        ('cli-next-default-count', ['next', '*/5 * * * * *', '--from', f'{year}-05-05T05:05:05']),
        ('cli-prev', ['prev', '0 0 LW * ?', '--from', f'{year}-03-15T12:00']),
        ('cli-prev-none', ['prev', '0 0 31 2 *', '--from', f'{year}-03-15T12:00']),
        ('cli-check-ok', ['check', '@weekly']),
        ('cli-check-error', ['check', '0 0 L-31 * *']),
        ('cli-next-error', ['next', '* * * * * * *', '--from', f'{year}-01-01T00:00', '-n', '2']),
    ]
    return [{'name': name, 'ops': [{'op': 'cli', 'expr': args[1], 'args': args}]} for name, args in cases]


CORRUPTIONS = ['61', '0-60', '30-10', '*/0', '*/99', '5/0', 'x', '1-', ',', '1,,2', '?', 'L', '1#2', 'W', '3-2/1',
               'MON', 'JAN', '*-1', '**', '/2', '2/', '0x1', '1.5', '#', '-1']


def _corrupted_cases(rng, count):
    cases = []
    while len(cases) < count:
        fields = re.split(r'[ \t]+', random_expression(rng))
        index = rng.randrange(len(fields))
        items = fields[index].split(',')
        items[rng.randrange(len(items))] = rng.choice(CORRUPTIONS)
        fields[index] = ','.join(items)
        expression = ' '.join(fields)
        try:
            oracle_parse(expression)
        except Invalid:
            cases.append({'name': f'corrupted-expression-{len(cases):02d}', 'ops': [{'op': 'parse', 'expr': expression}]})
    return cases


def _random_cases(rng, count):
    cases = []
    while len(cases) < count:
        expression = random_expression(rng)
        try:
            oracle_parse(expression)
        except Invalid:
            if len(cases) % 4 == 0:
                cases.append({'name': f'random-invalid-{len(cases):03d}', 'ops': [{'op': 'parse', 'expr': expression}]})
            continue
        ops = schedule_ops(rng, expression)
        first = expected_op(ops[0])
        ops += _with_matches(rng, ops, first)
        cases.append({'name': f'random-schedule-{len(cases):03d}', 'ops': ops})
    return cases


RANDOM_CASES = 160


def build(rng):
    cases = _hand_cases(rng) + _cli_cases(rng) + _corrupted_cases(rng, 30) + _random_cases(rng, RANDOM_CASES)
    expected = {case['name']: [expected_op(op) for op in case['ops']] for case in cases}
    return cases, expected, {}


def compare(case, observation, expected):
    if not isinstance(observation, dict):
        return 'harness: malformed observation'
    if 'import_error' in observation:
        return 'import: ' + str(observation['import_error'])[:200]
    results = observation.get('results')
    if not isinstance(results, list) or len(results) != len(expected):
        return 'harness: wrong number of results'
    for index, (op, got, want) in enumerate(zip(case['ops'], results, expected)):
        if got == want:
            continue
        kind = op['op']
        if isinstance(want, list) and want[:2] == ['ERR', 'CronError']:
            if isinstance(got, list) and got[:2] == ['ERR', 'CronError']:
                return f'validation: wrong error message {got[2]!r:.80} (operation {index + 1})'
            return f'validation: invalid expression not rejected with CronError (operation {index + 1})'
        if isinstance(got, list) and got[:1] == ['ERR']:
            return f'{kind}: raised {got[1]} {str(got[2:])[:120]} (operation {index + 1})'
        return f'{kind}: wrong result in operation {index + 1}, got {got!r:.150}'
    return None
