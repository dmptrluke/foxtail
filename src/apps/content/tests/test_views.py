from datetime import timedelta

from django.test import RequestFactory
from django.utils import timezone

import pytest
from published.constants import NEVER_AVAILABLE

from apps.blog.models import Post
from apps.blog.tests.factories import PostFactory
from apps.events.models import Event
from apps.events.tests.factories import EventFactory, EventInterestFactory
from apps.organisations.tests.factories import OrganisationFactory

from ..models import Page
from ..views import IndexView, PageView

pytestmark = pytest.mark.django_db


class TestIndexView:
    """Test IndexView homepage context and structured data."""

    # published posts appear in context, hidden posts are excluded
    def test_post_list_excludes_hidden(self, post: Post, hidden_post: Post, request_factory: RequestFactory):
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert list(context['post_list']) == [post]

    # upcoming events appear in context
    def test_event_list_includes_future(self, event: Event, request_factory: RequestFactory):
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert list(context['event_list']) == [event]

    # past events are excluded from the homepage
    def test_event_list_excludes_past(self, past_event: Event, request_factory: RequestFactory):
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert list(context['event_list']) == []

    # multi-day event with past start but future end still appears (end >= today branch)
    def test_event_list_includes_ongoing(self, db, request_factory: RequestFactory):
        ongoing = EventFactory(
            start=timezone.now().date() - timedelta(days=2),
            end=timezone.now().date() + timedelta(days=2),
        )
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert ongoing in context['event_list']

    # homepage limits posts and events to 3 each
    def test_lists_capped_at_three(self, db, request_factory: RequestFactory):
        PostFactory.create_batch(5)
        EventFactory.create_batch(5)
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert len(context['post_list']) <= 3
        assert len(context['event_list']) <= 3

    # structured data contains required schema.org fields
    def test_structured_data(self, settings):
        view = IndexView()
        sd = view.get_structured_data()

        assert sd['@type'] == 'WebSite'
        assert sd['url'] == f'{settings.SITE_URL}/'
        assert 'name' in sd

    # featured_organisations in context, capped at 6
    def test_featured_organisations_capped(self, db, request_factory: RequestFactory):
        OrganisationFactory.create_batch(8, featured=True)
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert len(context['featured_organisations']) <= 6

    # days_until computed for next event
    def test_days_until_present(self, event: Event, request_factory: RequestFactory):
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert context['event_list'][0].days_until_start >= 0

    # no events: days_until absent
    def test_days_until_absent_no_events(self, db, request_factory: RequestFactory):
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert not context['event_list']

    # ongoing event shows active countdown state instead of negative days
    def test_ongoing_event_countdown_is_live(self, db, request_factory: RequestFactory):
        EventFactory(
            start=timezone.localdate() - timedelta(days=2),
            end=timezone.localdate() + timedelta(days=2),
        )
        view = IndexView()
        view.setup(request_factory.get('/'))
        context = view.get_context_data()

        assert context['event_list'][0].is_ongoing
        assert context['event_list'][0].days_until_start is None

    # authenticated user's ongoing interest event shows active countdown state
    def test_user_next_event_countdown_is_live(self, db, user, request_factory: RequestFactory):
        event = EventFactory(
            start=timezone.localdate() - timedelta(days=2),
            end=timezone.localdate() + timedelta(days=2),
        )
        EventInterestFactory(event=event, user=user)
        request = request_factory.get('/')
        request.user = user
        view = IndexView()
        view.setup(request)
        context = view.get_context_data()

        assert context['user_next_event'].is_ongoing
        assert context['user_next_event'].days_until_start is None

    def test_dashboard_excludes_unpublished_events(self, user, request_factory):
        event = EventFactory(publish_status=NEVER_AVAILABLE)
        EventInterestFactory(event=event, user=user)
        request = request_factory.get('/')
        request.user = user
        view = IndexView()
        view.setup(request)
        context = view.get_context_data()

        assert context['user_event_count'] == 0
        assert 'user_next_event' not in context

    # FurcoNZ banner is shown when utm_source is furconz
    def test_furconz_banner_flag_from_utm_source(self, db, request_factory: RequestFactory):
        request = request_factory.get('/?utm_source=furconz')

        view = IndexView()
        view.setup(request)
        context = view.get_context_data()

        assert context['show_furconz_welcome_banner'] is True

    # FurcoNZ banner is hidden when utm_source does not match
    def test_furconz_banner_hidden_without_matching_utm_source(self, db, request_factory: RequestFactory):
        request = request_factory.get('/?utm_source=example')

        view = IndexView()
        view.setup(request)
        context = view.get_context_data()

        assert context['show_furconz_welcome_banner'] is False


class TestPageView:
    """Test PageView detail context."""

    # page object is passed through to template context
    def test_context_contains_page(self, page: Page, request_factory: RequestFactory):
        view = PageView()
        view.object = page
        view.setup(request_factory.get(f'/{page.slug}/'))
        context = view.get_context_data()

        assert context['page'] == page
