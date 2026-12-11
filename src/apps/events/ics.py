import html
from datetime import timedelta

from django.conf import settings
from django.utils.html import strip_tags
from django.utils.timezone import now

from icalendar import Calendar
from icalendar import Event as IcsEvent


def generate_ics(event):
    """Generate RFC 5545 compliant ICS calendar data for an event"""
    cal = Calendar()
    cal.add('prodid', f'-//{settings.SITE_DOMAIN}//events//EN')
    cal.add('version', '2.0')

    ics_event = IcsEvent()
    ics_event.add('uid', f'event-{event.pk}@{settings.SITE_DOMAIN}')
    ics_event.add('summary', event.title)

    ics_event.add('dtstamp', now())
    if event.is_date_only:
        ics_event.add('dtstart', event.start)
        ics_event.add('dtend', event.last_day + timedelta(days=1))
    else:
        ics_event.add('dtstart', event.starts_at)
        ics_event.add('dtend', event.ends_at)

    if event.location:
        ics_event.add('location', event.location)
    if event.description_rendered:
        ics_event.add('description', html.unescape(strip_tags(event.description_rendered)))
    ics_event.add('url', f'{settings.SITE_URL}{event.get_absolute_url()}')

    cal.add_component(ics_event)
    cal.add_missing_timezones()
    return cal.to_ical()
