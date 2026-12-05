"""Field definitions of cron expressions."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str
    low: int          # smallest allowed value
    high: int         # largest allowed value
    star_high: int    # end of the '*' range and of 'N/S'
    span: int         # largest allowed step
    names: tuple = ()  # names for the values starting at name_base
    name_base: int = 0


MONTH_NAMES = ('JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC')
DAY_NAMES = ('SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT')

SECOND = Field('second', 0, 59, 59, 60)
MINUTE = Field('minute', 0, 59, 59, 60)
HOUR = Field('hour', 0, 23, 23, 24)
DAY_OF_MONTH = Field('day-of-month', 1, 31, 31, 31)
MONTH = Field('month', 1, 12, 12, 12, MONTH_NAMES, 1)
DAY_OF_WEEK = Field('day-of-week', 0, 7, 6, 7, DAY_NAMES, 0)

FIVE = (MINUTE, HOUR, DAY_OF_MONTH, MONTH, DAY_OF_WEEK)
SIX = (SECOND, MINUTE, HOUR, DAY_OF_MONTH, MONTH, DAY_OF_WEEK)

MACROS = {
    '@yearly': '0 0 1 1 *',
    '@annually': '0 0 1 1 *',
    '@monthly': '0 0 1 * *',
    '@weekly': '0 0 * * 0',
    '@daily': '0 0 * * *',
    '@midnight': '0 0 * * *',
    '@hourly': '0 * * * *',
}
