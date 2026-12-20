"""UTC storage and organization-local presentation of timestamps.

All database timestamps are naive datetimes in UTC. Report boundaries are
computed in the organization time zone and converted back to UTC. The REST
layer always emits RFC 3339 strings carrying the organization offset.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

UTC = timezone.utc


@lru_cache(maxsize=8)
def zone(tz: str):
    """Resolve an IANA zone, with a fixed-offset fallback for slim Windows."""
    try:
        return ZoneInfo(tz)
    except Exception:  # noqa: BLE001 - missing tzdata must not take the API down
        if tz in {"Asia/Shanghai", "Asia/Chongqing"}:
            return timezone(timedelta(hours=8))
        return UTC


def now_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def as_utc(value: datetime) -> datetime:
    """Normalize any datetime to naive UTC with second precision."""
    if value.tzinfo is None:
        return value.replace(microsecond=0)
    return value.astimezone(UTC).replace(tzinfo=None, microsecond=0)


def parse_ts(value: str | datetime | None, tz: str = "Asia/Shanghai") -> datetime | None:
    """Parse RFC 3339 (or a naive local timestamp) into naive UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=ZoneInfo(tz))
        return as_utc(value)
    text = str(value).strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone(tz))
    return as_utc(parsed)


def local(value: datetime, tz: str) -> datetime:
    return value.replace(tzinfo=UTC).astimezone(zone(tz))


def iso(value: datetime | None, tz: str) -> str | None:
    if value is None:
        return None
    return local(value, tz).isoformat(timespec="seconds")


def day_str(value: datetime, tz: str) -> str:
    return local(value, tz).date().isoformat()


def day_start(day: date, tz: str) -> datetime:
    return as_utc(datetime.combine(day, time.min, tzinfo=zone(tz)))


def parse_day(value: str, tz: str) -> datetime:
    text = str(value).strip()
    if "T" in text or " " in text:
        parsed = parse_ts(text, tz)
        if parsed is None:
            raise ValueError(f"invalid day: {value}")
        return parsed
    return day_start(date.fromisoformat(text), tz)


def period_bounds(
    from_value: str | None,
    to_value: str | None,
    tz: str,
    default_days: int = 7,
    max_days: int = 366,
) -> tuple[datetime, datetime]:
    """Resolve [from, to). Defaults to the last N local days including today."""
    if from_value is None and to_value is None:
        today = local(now_utc(), tz).date()
        start = day_start(today - timedelta(days=default_days - 1), tz)
        end = day_start(today + timedelta(days=1), tz)
        return start, end
    if from_value and to_value:
        start = parse_day(from_value, tz)
        end = parse_day(to_value, tz)
        if end <= start:
            raise ValueError("`to` must be after `from`")
        if end - start > timedelta(days=max_days):
            raise ValueError(f"period is limited to {max_days} days")
        return start, end
    if from_value:
        start = parse_day(from_value, tz)
        end = day_start(local(now_utc(), tz).date() + timedelta(days=1), tz)
        if end <= start:
            raise ValueError("`to` must be after `from`")
        return start, end
    # Only `to` was supplied: take the same number of days as the default.
    end = parse_day(to_value, tz)  # type: ignore[arg-type]
    return end - timedelta(days=default_days), end


def report_period_bounds(
    period_mode: str | None,
    from_value: str | None,
    to_value: str | None,
    tz: str,
    *,
    default_days: int = 7,
    max_days: int = 366,
    moment: datetime | None = None,
) -> tuple[datetime, datetime]:
    """Resolve explicit or named natural report periods in the organization tz."""
    mode = (period_mode or "period").strip().lower()
    if mode == "custom" and (not from_value or not to_value):
        raise ValueError("custom period requires both from and to")
    if from_value is not None or to_value is not None or mode == "period":
        return period_bounds(
            from_value,
            to_value,
            tz,
            default_days=default_days,
            max_days=max_days,
        )
    today = local(moment or now_utc(), tz).date()
    if mode == "natural_week":
        start_day = today - timedelta(days=today.weekday())
        end_day = start_day + timedelta(days=7)
    elif mode == "natural_month":
        start_day = today.replace(day=1)
        if start_day.month == 12:
            end_day = date(start_day.year + 1, 1, 1)
        else:
            end_day = date(start_day.year, start_day.month + 1, 1)
    elif mode == "natural_quarter":
        quarter_month = ((today.month - 1) // 3) * 3 + 1
        start_day = date(today.year, quarter_month, 1)
        next_month = quarter_month + 3
        if next_month > 12:
            end_day = date(today.year + 1, next_month - 12, 1)
        else:
            end_day = date(today.year, next_month, 1)
    elif mode == "natural_year":
        start_day = date(today.year, 1, 1)
        end_day = date(today.year + 1, 1, 1)
    else:
        raise ValueError("unsupported period_mode")
    return day_start(start_day, tz), day_start(end_day, tz)


def previous_period(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    span = end - start
    return start - span, start


def iter_days(start: datetime, end: datetime, tz: str):
    """Yield every local calendar day in [start, end)."""
    cursor = local(start, tz).date()
    last = local(end, tz).date()
    while cursor < last:
        yield cursor
        cursor += timedelta(days=1)


def in_range(value: datetime | None, start: datetime, end: datetime) -> bool:
    if value is None:
        return False
    return start <= value < end


def overlaps(
    start: datetime,
    end: datetime | None,
    other_start: datetime,
    other_end: datetime | None,
) -> bool:
    effective_end = end or datetime.max
    effective_other_end = other_end or datetime.max
    return start < effective_other_end and other_start < effective_end
