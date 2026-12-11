import html
import logging
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import reduce
from operator import or_
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Case, Count, ExpressionWrapper, F, Func, Q, Value, When
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.html import strip_tags
from django.utils.text import Truncator
from django.utils.timezone import localtime, now

from imagefield.fields import ImageField as ProcessedImageField
from markdownfield.models import MarkdownField, RenderedMarkdownField
from markdownfield.validators import VALIDATOR_CLASSY
from published.models import PublishedModel
from taggit.managers import TaggableManager

from apps.core.choices import AgeRequirement, ColorScheme
from apps.core.fields import AutoSlugField
from apps.images.upload import scramble_upload
from apps.images.validators import file_size_validator

logger = logging.getLogger(__name__)

CURRENCY_CHOICES = [
    ('NZD', 'NZD'),
    ('AUD', 'AUD'),
    ('USD', 'USD'),
]


class EventPhase(StrEnum):
    UPCOMING = 'upcoming'
    ONGOING = 'ongoing'
    ENDED = 'ended'


class EventTimezone(models.TextChoices):
    AUCKLAND = 'Pacific/Auckland', 'New Zealand'
    CHATHAM = 'Pacific/Chatham', 'Chatham Islands'
    SYDNEY = 'Australia/Sydney', 'Sydney / Canberra'
    MELBOURNE = 'Australia/Melbourne', 'Melbourne'
    BRISBANE = 'Australia/Brisbane', 'Brisbane'
    ADELAIDE = 'Australia/Adelaide', 'Adelaide'
    PERTH = 'Australia/Perth', 'Perth'
    DARWIN = 'Australia/Darwin', 'Darwin'
    HOBART = 'Australia/Hobart', 'Hobart'


def _local_datetime(day, clock, zone):
    value = datetime.combine(day, clock, tzinfo=ZoneInfo(zone))
    # Match PostgreSQL for legacy DST boundaries; validation rejects new ambiguous or imaginary times.
    alternative = value.replace(fold=1)
    return alternative if alternative.utcoffset() < value.utcoffset() else value


def _in_event_timezone(expression):
    return Func(F('timezone'), expression, function='timezone', output_field=models.DateTimeField())


def _start_expression():
    return _in_event_timezone(
        ExpressionWrapper(F('start') + Coalesce('start_time', Value(time.min)), output_field=models.DateTimeField())
    )


def _end_expression():
    last_day = Coalesce('end', 'start')
    return _in_event_timezone(
        Case(
            When(
                end_time__isnull=True,
                then=ExpressionWrapper(last_day + Value(timedelta(days=1)), output_field=models.DateTimeField()),
            ),
            default=ExpressionWrapper(last_day + F('end_time'), output_field=models.DateTimeField()),
            output_field=models.DateTimeField(),
        )
    )


class EventQuerySet(models.QuerySet):
    def update_coordinates(self, pk, address, coords):
        return self.filter(pk=pk, address=address).update(
            latitude=coords[0],
            longitude=coords[1],
        )

    def with_relations(self):
        """Select the event's organisation and series"""
        return self.select_related('organisation', 'series')

    def link_fields(self):
        """Select only the fields needed to render an event link (title, URL, date)."""
        return self.only('title', 'slug', 'start', 'publish_status', 'live_as_of')

    def with_phase(self, *phases, at=None):
        """Filter events by their phase at a particular instant."""
        at = now() if at is None else at
        if at.utcoffset() is None:
            raise ValueError('Reference time must be timezone-aware.')
        if not phases:
            return self.none()

        qs = self.alias(_starts_at=_start_expression(), _ends_at=_end_expression())
        started = Q(_starts_at__lte=at)
        ended = Q(_ends_at__lte=at)
        conditions = {
            EventPhase.UPCOMING: ~started & ~ended,
            EventPhase.ONGOING: started & ~ended,
            EventPhase.ENDED: ended,
        }
        return qs.filter(reduce(or_, (conditions[phase] for phase in phases)))

    def order_by_start(self, *fields, descending=False):
        """Order chronologically, optionally within existing groups."""
        start = _start_expression()
        return self.order_by(*fields, start.desc() if descending else start.asc(), 'pk')

    def for_homepage(self):
        """Select fields and prefetch interests for homepage event cards."""
        from django.db.models import Prefetch

        return self.only(
            'title',
            'slug',
            'start',
            'start_time',
            'end',
            'end_time',
            'timezone',
            'location',
            'description_rendered',
            'publish_status',
            'live_as_of',
        ).prefetch_related(
            Prefetch('interests', queryset=EventInterest.objects.with_user_display()),
        )


class Event(PublishedModel):
    title = models.CharField(max_length=100, help_text='100 characters or fewer.')
    slug = AutoSlugField(populate_from='title', unique_for_year='start')
    tags = TaggableManager(blank=True)

    description = MarkdownField(rendered_field='description_rendered', validator=VALIDATOR_CLASSY)
    description_rendered = RenderedMarkdownField()
    url = models.URLField(blank=True)

    organisation = models.ForeignKey('organisations.Organisation', on_delete=models.PROTECT, related_name='events')
    series = models.ForeignKey(
        'organisations.EventSeries', on_delete=models.SET_NULL, null=True, blank=True, related_name='events'
    )

    location = models.CharField(max_length=200)
    address = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    timezone = models.CharField(
        max_length=64,
        choices=EventTimezone.choices,
        default=EventTimezone.AUCKLAND,
        help_text='Dates and times are local to the event.',
    )
    start = models.DateField()
    start_time = models.TimeField(null=True, blank=True, help_text='Time is optional.')
    end = models.DateField(null=True, blank=True, help_text='End date and time are optional.')
    end_time = models.TimeField(null=True, blank=True, help_text='End date and time are optional.')

    age_requirement = models.CharField(max_length=3, choices=AgeRequirement.choices, blank=True)
    color_scheme = models.CharField(
        max_length=8,
        choices=ColorScheme.choices,
        blank=True,
        help_text='Override the color palette on this event page. Leave blank to use the visitor or site preference.',
    )

    image = ProcessedImageField(
        upload_to=scramble_upload('events'), blank=True, auto_add_fields=True, validators=[file_size_validator()]
    )

    created = models.DateTimeField(auto_now_add=True, verbose_name='date created')
    modified = models.DateTimeField(auto_now=True, verbose_name='date modified')

    objects = EventQuerySet.as_manager()

    class Meta:
        ordering = [_start_expression().asc(), 'pk']

    def clean(self):
        super().clean()
        errors = {}
        if self.start and self.end and self.end < self.start:
            errors['end'] = 'End date cannot be before start date.'
        if self.timezone not in EventTimezone.values:
            errors['timezone'] = 'Select a valid event timezone.'
        elif self.start:
            for field, clock, boundary in (
                ('start_time', self.start_time, self.starts_at),
                ('end_time', self.end_time, self.ends_at),
            ):
                if clock is not None and boundary.replace(fold=0).utcoffset() != boundary.replace(fold=1).utcoffset():
                    errors[field] = 'This time is ambiguous or does not exist due to daylight saving.'
            if not errors and self.ends_at.astimezone(UTC) <= self.starts_at.astimezone(UTC):
                errors['end_time'] = 'The event must end after it starts.'
        if self.series_id:
            try:
                series_org_id = self.series.organisation_id
            except ObjectDoesNotExist:
                errors['series'] = 'Select a valid series.'
            else:
                if self.organisation_id and series_org_id != self.organisation_id:
                    errors['series'] = 'The series must belong to the event organisation.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('events:detail', kwargs={'year': self.start.year, 'slug': self.slug})

    @property
    def last_day(self):
        return self.end or self.start

    @property
    def starts_at(self):
        return _local_datetime(self.start, self.start_time or time.min, self.timezone)

    @property
    def ends_at(self):
        if self.end_time is None:
            return _local_datetime(self.last_day + timedelta(days=1), time.min, self.timezone)
        return _local_datetime(self.last_day, self.end_time, self.timezone)

    @property
    def is_date_only(self):
        return self.start_time is None and self.end_time is None

    def phase_at(self, at=None):
        at = now() if at is None else at
        if at.utcoffset() is None:
            raise ValueError('Reference time must be timezone-aware.')
        at = at.astimezone(UTC)
        if at >= self.ends_at.astimezone(UTC):
            return EventPhase.ENDED
        if at < self.starts_at.astimezone(UTC):
            return EventPhase.UPCOMING
        return EventPhase.ONGOING

    @property
    def phase(self):
        return self.phase_at()

    @property
    def is_upcoming(self):
        return self.phase == EventPhase.UPCOMING

    @property
    def is_ongoing(self):
        return self.phase == EventPhase.ONGOING

    @property
    def is_ended(self):
        return self.phase == EventPhase.ENDED

    @property
    def days_until_start(self):
        at = now()
        if self.phase_at(at) != EventPhase.UPCOMING:
            return None
        return (self.start - at.astimezone(ZoneInfo(self.timezone)).date()).days

    @cached_property
    def structured_data(self):
        url = settings.SITE_URL + self.get_absolute_url()
        data = {
            '@type': 'Event',
            '@id': url,
            'name': self.title,
            'description': self.description
            or Truncator(html.unescape(strip_tags(self.description_rendered))).chars(200),
            'startDate': self.starts_at if self.start_time is not None else self.start,
            'url': url,
            'mainEntityOfPage': url,
            'keywords': [tag.name for tag in self.tags.all()],
        }

        if self.end_time is not None:
            data['endDate'] = self.ends_at
        elif self.end:
            data['endDate'] = self.end

        if self.location:
            place = {
                '@type': 'Place',
                'name': self.location,
                'address': self.address or self.location,
            }
            if self.latitude and self.longitude:
                place['geo'] = {
                    '@type': 'GeoCoordinates',
                    'latitude': float(self.latitude),
                    'longitude': float(self.longitude),
                }
            data['location'] = place

        if self.image:
            try:
                image_url = self.image.card_2x
                if not image_url.startswith('http'):
                    image_url = settings.SITE_URL + image_url
                data['image'] = {
                    '@type': 'ImageObject',
                    'url': image_url,
                    'width': 1200,
                    'height': 630,
                }
            except Exception:
                logger.exception('Missing image for event %s', self.pk)

        org = self.organisation
        org_url = settings.SITE_URL + org.get_absolute_url()
        data['organizer'] = {'@type': 'Organization', '@id': org_url, 'name': org.name, 'url': org_url}

        offers = [tier.structured_data for tier in self.ticket_tiers.all() if tier.include_in_structured_data]
        if offers:
            data['offers'] = offers

        return data


class EventTicketTier(models.Model):
    event = models.ForeignKey('events.Event', on_delete=models.CASCADE, related_name='ticket_tiers')
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal('0.00'))])
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default='NZD')
    available_from = models.DateTimeField(blank=True, null=True)
    available_until = models.DateTimeField(blank=True, null=True)
    is_sold_out = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name='events_tickettier_price_gte_0'),
        ]

    def __str__(self):
        return f'{self.event} - {self.name}'

    def clean(self):
        super().clean()
        if self.available_from and self.available_until and self.available_until < self.available_from:
            raise ValidationError({'available_until': 'Available until cannot be before available from.'})

    @property
    def formatted_price(self):
        """Return the price with currency disambiguation."""
        if self.price == Decimal('0.00'):
            return 'Free'
        return f'{self.currency} {self.price:.2f}'

    @property
    def status_label(self):
        """Return the public availability label for this ticket tier."""
        current_time = now()
        if self.available_from and self.available_from > current_time:
            return f'Opens {date_format(localtime(self.available_from), "M j, Y")}'
        if self.available_until and self.available_until < current_time:
            return 'Closed'
        if self.is_sold_out:
            return 'Sold out'
        return ''

    @property
    def structured_data(self):
        url = self.event.url or settings.SITE_URL + self.event.get_absolute_url()
        data = {
            '@type': 'Offer',
            'name': self.name,
            'price': str(self.price),
            'priceCurrency': self.currency,
            'url': url,
        }
        if self.available_from:
            data['validFrom'] = self.available_from
        if self.available_until:
            data['validThrough'] = self.available_until
        if self.status_label in {'Closed', 'Sold out'}:
            data['availability'] = 'https://schema.org/SoldOut'
        return data

    @property
    def include_in_structured_data(self):
        """Return True when the tier should be represented as an Event offer."""
        if self.available_until and self.available_until < now():
            return False
        return True


class EventInterestQuerySet(models.QuerySet):
    def status_counts(self):
        """Return {status: count} for all interest statuses"""
        return {r['status']: r['n'] for r in self.values('status').annotate(n=Count('pk'))}

    def with_user_display(self):
        """Load users for avatar rendering, ordering uploaded pictures first"""
        return (
            self.select_related('user')
            .only(
                'id',
                'event_id',
                'status',
                'user__id',
                'user__username',
                'user__avatar',
                'user__avatar_width',
                'user__avatar_height',
                'user__avatar_ppoi',
            )
            .alias(avatar_priority=Case(When(user__avatar='', then=Value(1)), default=Value(0)))
            .order_by('avatar_priority', 'pk')
        )


class EventInterest(models.Model):
    INTERESTED = 'interested'
    GOING = 'going'
    STATUS_CHOICES = [
        (INTERESTED, 'Interested'),
        (GOING, 'Going'),
    ]

    event = models.ForeignKey('events.Event', on_delete=models.CASCADE, related_name='interests')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='event_interests')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=INTERESTED)
    created = models.DateTimeField(auto_now_add=True)

    objects = EventInterestQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['event', 'user'], name='events_eventinterest_event_user_uniq'),
        ]

    def __str__(self):
        return f'{self.user} - {self.event} ({self.status})'
