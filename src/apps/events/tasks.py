import logging

from huey.contrib.djhuey import task

logger = logging.getLogger(__name__)


@task(retries=2, retry_delay=5)
def geocode_event(pk, address):
    """Geocode an event's address if it is still current."""
    from django.conf import settings

    from .maptiler import geocode
    from .models import Event

    api_key = settings.MAPTILER_API_KEY
    if not api_key or not address:
        return

    if not Event.objects.filter(pk=pk, address=address).exists():
        return

    coords = geocode(address, api_key)

    if not coords:
        logger.warning('Geocoding failed for Event pk=%s', pk)
        return

    if Event.objects.update_coordinates(pk, address, coords):
        logger.info('Geocoded Event pk=%s: %s, %s', pk, *coords)
    else:
        logger.info('Discarded stale geocoding result for Event pk=%s', pk)
