from datetime import date, time, timedelta

from django.urls import reverse

import pytest
from icalendar import Calendar

from .factories import EventFactory

pytestmark = pytest.mark.django_db


class TestGenerateICS:
    # single-day event without time produces VALUE=DATE
    def test_date_only_event(self):
        event = EventFactory(start_time=None, end=None, end_time=None)
        from apps.events.ics import generate_ics

        cal_bytes = generate_ics(event)
        cal = Calendar.from_ical(cal_bytes)
        vevent = next(iter(cal.walk('VEVENT')))
        dtstart = vevent.get('dtstart')
        assert dtstart.params.get('VALUE') == 'DATE' or not hasattr(dtstart.dt, 'hour')

    # event with start_time includes timezone
    def test_datetime_event(self):
        event = EventFactory(start_time=time(10, 0), end=None, end_time=None)
        from apps.events.ics import generate_ics

        cal_bytes = generate_ics(event)
        cal = Calendar.from_ical(cal_bytes)
        vevent = next(iter(cal.walk('VEVENT')))
        dtstart = vevent.get('dtstart')
        assert hasattr(dtstart.dt, 'hour')
        assert dtstart.dt.hour == 10

    # multi-day event sets DTEND correctly
    def test_multi_day_event(self):
        start = EventFactory.build().start
        event = EventFactory(start=start, end=start + timedelta(days=3), end_time=None)
        from apps.events.ics import generate_ics

        cal_bytes = generate_ics(event)
        cal = Calendar.from_ical(cal_bytes)
        vevent = next(iter(cal.walk('VEVENT')))
        dtend = vevent.get('dtend')
        assert dtend is not None

    @pytest.mark.parametrize(
        ('start_time', 'end_time'),
        [(None, None), (time(10), None), (None, time(17)), (time(10), time(17))],
    )
    def test_exports_effective_interval(self, start_time, end_time):
        from apps.events.ics import generate_ics

        event = EventFactory(
            start=date(2027, 2, 12), start_time=start_time, end_time=end_time, timezone='Australia/Brisbane'
        )
        cal = Calendar.from_ical(generate_ics(event))
        vevent = next(iter(cal.walk('VEVENT')))
        assert vevent.get('dtstamp') is not None
        if event.is_date_only:
            assert vevent.decoded('dtstart') == event.start
            assert vevent.decoded('dtend') == event.last_day + timedelta(days=1)
        else:
            assert vevent.decoded('dtstart') == event.starts_at
            assert vevent.decoded('dtend') == event.ends_at
            assert cal.walk('VTIMEZONE')

    # special characters in title are handled by the library
    def test_special_characters(self):
        event = EventFactory(title='Test; Event, with "chars"', location='Place; with, commas')
        from apps.events.ics import generate_ics

        cal_bytes = generate_ics(event)
        cal = Calendar.from_ical(cal_bytes)
        vevent = next(iter(cal.walk('VEVENT')))
        assert vevent.get('summary') == 'Test; Event, with "chars"'
        assert vevent.get('location') == 'Place; with, commas'


class TestEventICSView:
    # response has correct Content-Type
    def test_content_type(self, client):
        event = EventFactory()
        response = client.get(reverse('events:event_ics', kwargs={'pk': event.pk}))
        assert response.status_code == 200
        assert response['Content-Type'] == 'text/calendar'

    # response has correct Content-Disposition
    def test_content_disposition(self, client):
        event = EventFactory()
        response = client.get(reverse('events:event_ics', kwargs={'pk': event.pk}))
        assert f'filename="{event.slug}.ics"' in response['Content-Disposition']

    # unpublished event returns 404
    def test_unpublished_event(self, client):
        from published.constants import NEVER_AVAILABLE

        event = EventFactory(publish_status=NEVER_AVAILABLE)
        response = client.get(reverse('events:event_ics', kwargs={'pk': event.pk}))
        assert response.status_code == 404
