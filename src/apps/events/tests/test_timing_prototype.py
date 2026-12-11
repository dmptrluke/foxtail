from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from functools import reduce
from operator import or_
from zoneinfo import ZoneInfo

from django.db.models import Case, DateTimeField, ExpressionWrapper, F, Func, Q, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

import pytest

from ..models import Event
from .factories import EventFactory

pytestmark = pytest.mark.django_db
NZ_TZ = ZoneInfo('Pacific/Auckland')


class EventPhase(StrEnum):
    UPCOMING = 'upcoming'
    ONGOING = 'ongoing'
    ENDED = 'ended'


def filter_phases(qs, phases, started, ended):
    conditions = {
        EventPhase.UPCOMING: ~started,
        EventPhase.ONGOING: started & ~ended,
        EventPhase.ENDED: ended,
    }
    if not phases:
        return qs.none()
    return qs.filter(reduce(or_, (conditions[phase] for phase in phases)))


def option_a(qs, *phases, at):
    current = at.astimezone(NZ_TZ)
    today, clock = current.date(), current.time()
    qs = qs.alias(_last_day=Coalesce('end', 'start'))
    started = Q(start__lt=today) | (Q(start=today) & (Q(start_time__isnull=True) | Q(start_time__lte=clock)))
    ended = Q(_last_day__lt=today) | (
        Q(_last_day=today) & Q(end_time__isnull=False) & Q(end_time__lte=clock)
    )
    return filter_phases(qs, phases, started, ended)


def in_event_timezone(expression):
    return Func(Value(NZ_TZ.key), expression, function='timezone', output_field=DateTimeField())


def option_b_boundaries(qs):
    return qs.alias(
        _starts_at=in_event_timezone(
            ExpressionWrapper(F('start') + Coalesce('start_time', Value(time.min)), output_field=DateTimeField())
        ),
        _ends_at=in_event_timezone(
            Case(
                When(
                    end_time__isnull=True,
                    then=ExpressionWrapper(
                        Coalesce('end', 'start') + Value(timedelta(days=1)), output_field=DateTimeField()
                    ),
                ),
                default=ExpressionWrapper(Coalesce('end', 'start') + F('end_time'), output_field=DateTimeField()),
                output_field=DateTimeField(),
            )
        ),
    )


def option_b(qs, *phases, at):
    qs = option_b_boundaries(qs)
    return filter_phases(qs, phases, Q(_starts_at__lte=at), Q(_ends_at__lte=at))


def boundaries(event):
    last_day = event.end or event.start
    start = datetime.combine(event.start, event.start_time or time.min, NZ_TZ)
    if event.end_time is None:
        end = datetime.combine(last_day + timedelta(days=1), time.min, NZ_TZ)
    else:
        end = datetime.combine(last_day, event.end_time, NZ_TZ)
    return start.astimezone(UTC), end.astimezone(UTC)


def phase_at(start, end, at):
    if at < start:
        return EventPhase.UPCOMING
    if at < end:
        return EventPhase.ONGOING
    return EventPhase.ENDED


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
        (date(2027, 4, 4), time(1, 30), None, time(3, 30)),
        (date(2027, 9, 26), None, None, None),
        (date(2027, 9, 26), time(1, 30), None, time(3, 30)),
    ],
)
def test_query_options_match_python(start, start_time, end, end_time):
    event = EventFactory(start=start, start_time=start_time, end=end, end_time=end_time)
    qs = Event.objects.filter(pk=event.pk)
    starts_at, ends_at = boundaries(event)
    actual = (
        option_b_boundaries(qs)
        .annotate(actual_start=F('_starts_at'), actual_end=F('_ends_at'))
        .values_list('actual_start', 'actual_end')
        .get()
    )
    assert actual == (starts_at, ends_at)

    tick = timedelta(microseconds=1)
    instants = {
        starts_at - tick,
        starts_at,
        starts_at + tick,
        ends_at - tick,
        ends_at,
        ends_at + tick,
        starts_at + (ends_at - starts_at) / 2,
    }
    if start == date(2027, 4, 4):
        instants.update(
            datetime.combine(start, time(2, 30), NZ_TZ).replace(fold=fold).astimezone(UTC) for fold in (0, 1)
        )
    if start == date(2027, 9, 26):
        instants.update(
            datetime.combine(start, clock, NZ_TZ).astimezone(UTC) for clock in (time(1, 59, 59), time(3))
        )

    with timezone.override('America/Los_Angeles'):
        for at in instants:
            expected = phase_at(starts_at, ends_at, at)
            for option in (option_a, option_b):
                for phase in EventPhase:
                    assert option(qs, phase, at=at).exists() == (phase == expected), (option.__name__, at, phase)
                assert option(qs, EventPhase.UPCOMING, EventPhase.ONGOING, at=at).exists() == (
                    expected != EventPhase.ENDED
                )


def test_multi_phase_filter():
    day = date(2027, 2, 12)
    at = datetime.combine(day, time(12), NZ_TZ).astimezone(UTC)
    events = [
        EventFactory(start=day, start_time=time(14)),
        EventFactory(start=day, start_time=time(10), end_time=time(14)),
        EventFactory(start=day, start_time=time(8), end_time=time(10)),
    ]
    qs = Event.objects.filter(pk__in=[event.pk for event in events])
    for mask in range(8):
        phases = tuple(phase for i, phase in enumerate(EventPhase) if mask & (1 << i))
        expected = {event.pk for event, phase in zip(events, EventPhase, strict=True) if phase in phases}
        for option in (option_a, option_b):
            assert set(option(qs, *phases, at=at).values_list('pk', flat=True)) == expected
