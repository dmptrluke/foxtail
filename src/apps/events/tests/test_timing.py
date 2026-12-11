from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.utils import timezone

import pytest

from ..models import Event, EventPhase, EventTimezone
from .factories import EventFactory

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('zone', EventTimezone.values)
@pytest.mark.parametrize(
    ('start', 'start_time', 'end', 'end_time'),
    [
        (date(2027, 2, 12), None, None, None),
        (date(2027, 2, 12), time(10), None, None),
        (date(2027, 2, 12), None, None, time(14)),
        (date(2027, 2, 12), time(10), None, time(14)),
        (date(2027, 2, 12), time.min, None, time(14)),
        (date(2027, 2, 12), time(22), date(2027, 2, 13), time.min),
        (date(2027, 2, 12), None, date(2027, 2, 14), None),
        (date(2027, 2, 12), time(10), date(2027, 2, 14), None),
        (date(2027, 2, 12), None, date(2027, 2, 14), time(17)),
        (date(2027, 4, 4), None, None, None),
        (date(2027, 4, 4), time(1, 30), None, time(4, 30)),
        (date(2027, 9, 26), None, None, None),
        (date(2027, 9, 26), time(1, 30), None, time(4, 30)),
    ],
)
def test_phase_boundaries(zone, start, start_time, end, end_time):
    event = EventFactory(timezone=zone, start=start, start_time=start_time, end=end, end_time=end_time)
    tz = ZoneInfo(zone)
    expected_start = datetime.combine(start, start_time or time.min, tz).astimezone(UTC)
    final_day = end or start
    expected_end = datetime.combine(
        final_day + timedelta(days=1) if end_time is None else final_day,
        end_time or time.min,
        tz,
    ).astimezone(UTC)
    assert event.starts_at.astimezone(UTC) == expected_start
    assert event.ends_at.astimezone(UTC) == expected_end

    tick = timedelta(microseconds=1)
    cases = [
        (expected_start - tick, EventPhase.UPCOMING),
        (expected_start, EventPhase.ONGOING),
        (expected_end - tick, EventPhase.ONGOING),
        (expected_end, EventPhase.ENDED),
        (expected_end + tick, EventPhase.ENDED),
    ]
    qs = Event.objects.filter(pk=event.pk)
    with timezone.override('America/Los_Angeles'):
        for at, expected in cases:
            assert event.phase_at(at) == expected
            for phase in EventPhase:
                assert qs.with_phase(phase, at=at).exists() == (phase == expected)
            assert qs.with_phase(EventPhase.UPCOMING, EventPhase.ONGOING, at=at).exists() == (
                expected != EventPhase.ENDED
            )


def test_multi_phase_filter_and_order():
    day = date(2027, 2, 12)
    at = datetime.combine(day, time(12), ZoneInfo('Pacific/Auckland')).astimezone(UTC)
    events = [
        EventFactory(start=day, start_time=time(14)),
        EventFactory(start=day, start_time=time(10), end_time=time(14)),
        EventFactory(start=day, start_time=time(8), end_time=time(10)),
    ]
    qs = Event.objects.filter(pk__in=[event.pk for event in events])
    for mask in range(8):
        phases = tuple(phase for i, phase in enumerate(EventPhase) if mask & (1 << i))
        expected = {event.pk for event, phase in zip(events, EventPhase, strict=True) if phase in phases}
        assert set(qs.with_phase(*phases, at=at).values_list('pk', flat=True)) == expected

    perth = EventFactory(start=day, start_time=time(8), timezone=EventTimezone.PERTH)
    auckland = EventFactory(start=day, start_time=time(10), timezone=EventTimezone.AUCKLAND)
    qs = Event.objects.filter(pk__in=[perth.pk, auckland.pk])
    assert list(qs) == [auckland, perth]
    assert list(qs.order_by_start(descending=True)) == [perth, auckland]


@pytest.mark.parametrize(
    ('zone', 'day', 'clock'),
    [
        (EventTimezone.AUCKLAND, date(2027, 4, 4), time(2, 30)),
        (EventTimezone.AUCKLAND, date(2027, 9, 26), time(2, 30)),
        (EventTimezone.SYDNEY, date(2027, 4, 4), time(2, 30)),
        (EventTimezone.SYDNEY, date(2027, 10, 3), time(2, 30)),
        (EventTimezone.CHATHAM, date(2027, 4, 4), time(3)),
    ],
)
@pytest.mark.parametrize('field', ['start_time', 'end_time'])
def test_rejects_invalid_dst_boundary(zone, day, clock, field):
    event = EventFactory.build(timezone=zone, start=day, **{field: clock})
    with pytest.raises(ValidationError) as error:
        event.clean()
    assert field in error.value.message_dict


def test_non_dst_zone_accepts_same_clock():
    EventFactory.build(timezone=EventTimezone.BRISBANE, start=date(2027, 4, 4), start_time=time(2, 30)).clean()


@pytest.mark.parametrize('end_time', [time(9), time(10)])
def test_rejects_nonpositive_duration(end_time):
    event = EventFactory.build(start=date(2027, 2, 12), start_time=time(10), end_time=end_time)
    with pytest.raises(ValidationError, match='must end after'):
        event.clean()


def test_unsupported_timezone():
    event = EventFactory.build(timezone='Unknown/Place')
    with pytest.raises(ValidationError) as error:
        event.clean()
    assert 'timezone' in error.value.message_dict


@patch('apps.events.models.now')
def test_countdown_uses_event_timezone(mock_now):
    event = EventFactory.build(start=date(2027, 2, 12), start_time=time(10), timezone=EventTimezone.PERTH)
    mock_now.return_value = datetime(2027, 2, 11, 14, tzinfo=UTC)
    assert event.is_upcoming
    assert event.days_until_start == 1
    mock_now.return_value += timedelta(hours=2)
    assert event.days_until_start == 0
    mock_now.return_value = event.starts_at
    assert event.is_ongoing
    assert event.days_until_start is None
    mock_now.return_value = event.ends_at
    assert event.is_ended


def test_homepage_timing_fields_loaded(django_assert_num_queries):
    EventFactory()
    event = Event.objects.for_homepage().get()
    with django_assert_num_queries(0):
        assert event.is_upcoming
        assert event.days_until_start >= 0


@pytest.mark.parametrize(
    ('zone', 'day', 'clock'),
    [
        (EventTimezone.AUCKLAND, date(2027, 4, 4), time(2, 30)),
        (EventTimezone.AUCKLAND, date(2027, 9, 26), time(2, 30)),
        (EventTimezone.CHATHAM, date(2027, 4, 4), time(3, 30)),
        (EventTimezone.SYDNEY, date(2027, 4, 4), time(2, 30)),
    ],
)
def test_legacy_dst_boundary_matches_database(zone, day, clock):
    event = EventFactory(timezone=zone, start=day, end_time=clock)
    boundary = event.ends_at.astimezone(UTC)
    qs = Event.objects.filter(pk=event.pk)
    before = boundary - timedelta(microseconds=1)
    assert event.phase_at(before) == EventPhase.ONGOING
    assert qs.with_phase(EventPhase.ONGOING, at=before).exists()
    assert event.phase_at(boundary) == EventPhase.ENDED
    assert qs.with_phase(EventPhase.ENDED, at=boundary).exists()
