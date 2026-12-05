import datetime
import os
import subprocess
import sys

import pytest

import cronsched

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_every_quarter_hour():
    assert cronsched.next_times('*/15 * * * *', '2024-01-01T00:00', 3) == [
        '2024-01-01T00:15:00', '2024-01-01T00:30:00', '2024-01-01T00:45:00']


def test_weekday_names_and_ranges():
    assert cronsched.next_times('0 9 * * MON-FRI', '2024-01-05T10:00', 2) == [
        '2024-01-08T09:00:00', '2024-01-09T09:00:00']


def test_previous_time():
    assert cronsched.prev_time('0 0 1 * *', '2024-03-15T12:00') == '2024-03-01T00:00:00'


def test_last_day_of_month():
    assert cronsched.next_times('0 0 L * *', '2024-02-01T00:00', 2) == ['2024-02-29T00:00:00', '2024-03-31T00:00:00']


def test_third_friday():
    assert cronsched.next_times('0 0 ? * FRI#3', '2024-01-01T00:00', 1) == ['2024-01-19T00:00:00']


def test_seconds_field_and_datetime_start():
    start = datetime.datetime(2024, 1, 1, 0, 0, 30)
    assert cronsched.next_times('30 * * * * *', start, 2) == ['2024-01-01T00:01:30', '2024-01-01T00:02:30']


def test_macro():
    assert cronsched.next_times('@weekly', '2024-01-01T00:00', 1) == ['2024-01-07T00:00:00']


@pytest.mark.parametrize('expression, message', [
    ('61 * * * *', 'minute: out-of-range: 61'),
    ('* * * *', 'expression: field-count: 4'),
    ('0 0 5-1 * *', 'day-of-month: reversed-range: 5-1'),
])
def test_error_messages(expression, message):
    with pytest.raises(cronsched.CronError) as caught:
        cronsched.parse(expression)
    assert str(caught.value) == message
    assert isinstance(caught.value, ValueError)


def test_cli_next():
    result = subprocess.run([sys.executable, '-m', 'cronsched', 'next', '0 12 * * *', '--from', '2024-01-01T13:00',
                             '-n', '2'], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0
    assert result.stdout == '2024-01-02T12:00:00\n2024-01-03T12:00:00\n'


def test_cli_error():
    result = subprocess.run([sys.executable, '-m', 'cronsched', 'check', '* * * * 8'],
                            capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 2
    assert result.stdout == ''
    assert result.stderr == 'error: day-of-week: out-of-range: 8\n'
