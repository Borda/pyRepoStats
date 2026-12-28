"""Period arithmetic and daily download totals (contract: periods, zero versus unpublished)."""

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from repo_stats.metrics.common import Frequency


def completed_period(today: date, frequency: Frequency) -> tuple[date, date]:
    """Return the latest completed UTC period as inclusive start and end dates.

    A week runs Monday to Sunday, a month is a calendar month and a day is one UTC date.

    Examples:
        >>> completed_period(date(2026, 9, 3), Frequency.WEEK)
        (datetime.date(2026, 8, 24), datetime.date(2026, 8, 30))
        >>> completed_period(date(2026, 9, 3), Frequency.MONTH)
        (datetime.date(2026, 8, 1), datetime.date(2026, 8, 31))
        >>> completed_period(date(2026, 9, 3), Frequency.DAY)
        (datetime.date(2026, 9, 2), datetime.date(2026, 9, 2))
    """
    if frequency is Frequency.DAY:
        end = today - timedelta(days=1)
        return end, end
    if frequency is Frequency.WEEK:
        end = today - timedelta(days=today.weekday() + 1)
        return end - timedelta(days=6), end
    end = today.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


def is_period(start: date, end: date, frequency: Frequency) -> bool:
    """Tell whether ``start`` to ``end`` is exactly one period of ``frequency``.

    Examples:
        >>> is_period(date(2026, 8, 24), date(2026, 8, 30), Frequency.WEEK)
        True
        >>> is_period(date(2026, 8, 25), date(2026, 8, 31), Frequency.WEEK)
        False
    """
    if frequency is Frequency.DAY:
        return start == end
    if frequency is Frequency.WEEK:
        return start.weekday() == 0 and (end - start).days == 6  # a difference never leaves the calendar
    return start.day == 1 and end.day == calendar.monthrange(start.year, start.month)[1] and end.replace(day=1) == start


@dataclass(frozen=True)
class DailyDownloads:
    """Daily download counts of one PyPI Stats response together with the span the response covers.

    PyPI Stats omits days with zero downloads, so the span from the first to the last row is the coverage: a day
    inside it without a row is zero, a day after the last row is not published yet, a day before the first row is
    outside the response.
    """

    counts: Mapping[date, int]

    def total(self, start: date, end: date) -> int | None:
        """Sum the downloads of one period, or return ``None`` when the response cannot prove the total.

        Args:
            start: First day of the period.
            end: Last day of the period.

        Returns:
            The sum when the whole period lies inside the coverage, else ``None`` (a partial sum is never returned).

        Examples:
            >>> data = DailyDownloads({date(2026, 1, 1): 5, date(2026, 1, 3): 7})
            >>> data.total(date(2026, 1, 1), date(2026, 1, 3))
            12
            >>> data.total(date(2025, 12, 31), date(2026, 1, 3)) is None
            True
            >>> data.total(date(2026, 1, 1), date(2026, 1, 4)) is None
            True
            >>> DailyDownloads({}).total(date(2026, 1, 1), date(2026, 1, 1)) is None
            True
        """
        if not self.counts or start < min(self.counts) or end > max(self.counts):
            return None
        return sum(self.counts.get(start + timedelta(days=i), 0) for i in range((end - start).days + 1))

    def missing_reason(self, start: date, end: date) -> str:
        """Say why one period has no usable total, for the warning of a run.

        Args:
            start: First day of the period.
            end: Last day of the period.

        Examples:
            >>> data = DailyDownloads({date(2026, 1, 2): 5, date(2026, 1, 3): 7})
            >>> data.missing_reason(date(2026, 1, 2), date(2026, 1, 4))
            'PyPI Stats has published days only up to 2026-01-03'
            >>> data.missing_reason(date(2026, 1, 1), date(2026, 1, 3))
            'the PyPI Stats response starts on 2026-01-02, after the period began'
        """
        if not self.counts:
            return "the PyPI Stats response has no daily rows"
        if end > max(self.counts):
            return f"PyPI Stats has published days only up to {max(self.counts).isoformat()}"
        if start < min(self.counts):
            return f"the PyPI Stats response starts on {min(self.counts).isoformat()}, after the period began"
        return "the total is above the supported bound"
