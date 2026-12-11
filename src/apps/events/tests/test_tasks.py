from decimal import Decimal
from unittest.mock import patch

import pytest

from ..models import Event
from ..tasks import geocode_event

pytestmark = pytest.mark.django_db


class TestGeocodeEvent:
    # successful geocoding saves coordinates to the event
    @patch('apps.events.maptiler.geocode', return_value=(Decimal('-41.286460'), Decimal('174.776236')))
    def test_saves_coords_on_success(self, mock_geocode, event: Event, settings):
        settings.MAPTILER_API_KEY = 'test-key'
        event.address = '123 Main St, Wellington'
        event.save()
        geocode_event(event.pk, event.address)
        event.refresh_from_db()
        assert event.latitude == Decimal('-41.286460')
        assert event.longitude == Decimal('174.776236')
        mock_geocode.assert_called_once_with('123 Main St, Wellington', 'test-key')

    # failed geocoding does not overwrite existing coordinates
    @patch('apps.events.maptiler.geocode', return_value=None)
    def test_no_coords_on_failure(self, mock_geocode, event: Event, settings):
        settings.MAPTILER_API_KEY = 'test-key'
        event.address = 'Nowhere'
        event.latitude = Decimal('-36.0')
        event.longitude = Decimal('175.0')
        event.save()
        geocode_event(event.pk, event.address)
        mock_geocode.assert_called_once_with(event.address, 'test-key')
        event.refresh_from_db()
        assert event.latitude == Decimal('-36.0')
        assert event.longitude == Decimal('175.0')

    # missing API key skips geocoding entirely
    @patch('apps.events.maptiler.geocode')
    def test_skips_without_api_key(self, mock_geocode, event: Event, settings):
        settings.MAPTILER_API_KEY = ''
        event.address = '123 Main St'
        event.save()
        geocode_event(event.pk, event.address)
        mock_geocode.assert_not_called()

    # deleted event doesn't raise
    @patch('apps.events.maptiler.geocode')
    def test_handles_deleted_event(self, mock_geocode, settings):
        settings.MAPTILER_API_KEY = 'test-key'
        geocode_event(99999, '123 Main St')
        mock_geocode.assert_not_called()

    @patch('apps.events.maptiler.geocode')
    def test_skips_stale_address(self, mock_geocode, event: Event, settings):
        settings.MAPTILER_API_KEY = 'test-key'
        event.address = 'New address'
        event.save()
        geocode_event(event.pk, 'Old address')
        mock_geocode.assert_not_called()

    @patch('apps.events.maptiler.geocode')
    def test_discards_result_if_address_changes(self, mock_geocode, event: Event, settings):
        settings.MAPTILER_API_KEY = 'test-key'
        event.address = 'Old address'
        event.save()

        def change_address(*args):
            Event.objects.filter(pk=event.pk).update(
                address='New address', latitude=Decimal('-36.0'), longitude=Decimal('175.0')
            )
            return Decimal('-41.0'), Decimal('174.0')

        mock_geocode.side_effect = change_address
        geocode_event(event.pk, event.address)
        mock_geocode.assert_called_once_with('Old address', 'test-key')
        event.refresh_from_db()
        assert event.address == 'New address'
        assert event.latitude == Decimal('-36.0')
        assert event.longitude == Decimal('175.0')
