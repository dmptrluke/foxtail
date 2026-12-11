import os
import subprocess
import sys
from pathlib import Path

import pytest

from foxtail.sentry import before_send, before_send_span


@pytest.mark.parametrize(
    ('url', 'private'),
    [
        ('/accounts/login/', True),
        ('/accounts/verification/?code=test', True),
        ('/accounts/link-telegram/test-token/', True),
        ('/accounts/confirm-email/test-key/', True),
        ('/accounts/password/reset/key/test-key/', True),
        ('/identity/o/api/token', True),
        ('/openid/token', True),
        ('/admin/auth/', True),
        ('/telegram/webhook/', True),
        ('/go/123/', True),
        ('https://example.com/accounts/login/', True),
        ('/%61ccounts/login/', True),
        ('/contact/', False),
        ('/events/?page=2', False),
        ('/accounts-example/', False),
        (None, True),
    ],
)
def test_sentry_filtering(url, private):
    event = {
        'request': {
            'url': url,
            'query_string': 'page=2',
            'data': {
                'name': 'example',
                'csrfmiddlewaretoken': 'test',
                'cf-turnstile-response': 'test',
            },
        },
        'transaction': url,
    }
    request = before_send(event, {})['request']

    span = {
        'name': url,
        'attributes': {
            'url.full': url,
            'http.query': 'page=2',
        },
    }
    attributes = before_send_span(span, {})['attributes']

    if private:
        assert not request
        assert not attributes
        assert event['transaction'] == 'private request'
        assert span['name'] == 'private request'
    else:
        assert request['url'] == url
        assert request['query_string'] == 'page=2'
        assert request['data'] == {'name': 'example'}
        assert attributes['url.full'] == url
        assert attributes['http.query'] == 'page=2'


def test_sentry_initialisation():
    subprocess.run(
        [
            sys.executable,
            '-c',
            ('import django; import sentry_sdk; django.setup(); assert sentry_sdk.get_client().is_active()'),
        ],
        env={
            **os.environ,
            'PYTHONPATH': str(Path(__file__).resolve().parents[3]),
            'DJANGO_SETTINGS_MODULE': 'foxtail.settings',
            'SENTRY_DSN': 'http://test@127.0.0.1:1/1',
        },
        check=True,
        timeout=60,
    )
