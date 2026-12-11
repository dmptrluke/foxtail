from urllib.parse import unquote, urlsplit

PRIVATE_PATHS = (
    '/accounts',
    '/identity/o',
    '/openid',
    '/admin',
    '/telegram/webhook',
    '/go',
)


def is_private_url(url):
    if not isinstance(url, str):
        return True

    try:
        path = unquote(urlsplit(url).path, errors='strict')
    except ValueError:
        return True

    return not path.startswith('/') or any(path == prefix or path.startswith(f'{prefix}/') for prefix in PRIVATE_PATHS)


def _is_private_name(name):
    return isinstance(name, str) and name.startswith(('/', 'http://', 'https://')) and is_private_url(name)


def before_send(event, hint):
    request = event.get('request', {})
    private = bool(request) and is_private_url(request.get('url'))

    if private:
        for field in ('url', 'query_string', 'data'):
            request.pop(field, None)
    elif isinstance(request.get('data'), dict):
        request['data'].pop('csrfmiddlewaretoken', None)
        request['data'].pop('cf-turnstile-response', None)
    else:
        request.pop('data', None)

    if (
        'transaction' in event
        and event.get('transaction_info', {}).get('source') != 'route'
        and (private or _is_private_name(event.get('transaction')))
    ):
        event['transaction'] = 'private request'

    event.get('_meta', {}).pop('request', None)
    event.get('_meta', {}).pop('transaction', None)

    return event


def before_send_span(span, hint):
    attributes = span.get('attributes', {})
    url_fields = ('url.full', 'url.path')

    private = any(is_private_url(attributes[key]) for key in url_fields if key in attributes)
    if private or _is_private_name(span.get('name')):
        for key in (*url_fields, 'http.query', 'url.query'):
            attributes.pop(key, None)

        span['name'] = attributes.get('http.route') or 'private request'

    return span
