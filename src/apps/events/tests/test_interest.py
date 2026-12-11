from datetime import timedelta

from django.urls import reverse
from django.utils.timezone import localdate

import pytest

from apps.events.models import EventInterest


@pytest.mark.django_db
class TestEventInterestToggle:
    """Test event interest toggle endpoint."""

    # posting with status=interested creates interest
    def test_set_interested(self, client, user, event):
        client.force_login(user)
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}),
            {'status': 'interested'},
            content_type='application/json',
        )
        assert response.status_code == 200
        data = response.json()
        assert data['status'] == 'interested'
        assert data['interested_count'] == 1
        assert data['going_count'] == 0
        assert EventInterest.objects.filter(event=event, user=user, status='interested').exists()

    # posting with status=going creates going record
    def test_set_going(self, client, user, event):
        client.force_login(user)
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': 'going'}, content_type='application/json'
        )
        data = response.json()
        assert data['status'] == 'going'
        assert data['interested_count'] == 0
        assert data['going_count'] == 1

    # posting with status=going upgrades from interested
    def test_upgrade_interested_to_going(self, client, user, event):
        client.force_login(user)
        EventInterest.objects.create(event=event, user=user, status='interested')
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': 'going'}, content_type='application/json'
        )
        data = response.json()
        assert data['status'] == 'going'
        assert EventInterest.objects.get(event=event, user=user).status == 'going'

    # posting an explicit null removes interest
    def test_remove_interest(self, client, user, event):
        client.force_login(user)
        EventInterest.objects.create(event=event, user=user)
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': None}, content_type='application/json'
        )
        data = response.json()
        assert data['status'] is None
        assert data['interested_count'] == 0
        assert not EventInterest.objects.filter(event=event, user=user).exists()

    @pytest.mark.parametrize('status', ['', False, True, 0, 1, [], {}, 'maybe'])
    def test_invalid_status_preserves_interest(self, client, user, event, status):
        client.force_login(user)
        interest = EventInterest.objects.create(event=event, user=user, status='going')
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': status}, content_type='application/json'
        )
        assert response.status_code == 400
        assert response.json()['error'] == 'Invalid status'
        interest.refresh_from_db()
        assert interest.status == 'going'

    @pytest.mark.parametrize(
        ('body', 'content_type', 'status_code'),
        [
            ('{}', 'application/json', 400),
            ('{"unknown": null}', 'application/json', 400),
            ('null', 'application/json', 400),
            ('[]', 'application/json', 400),
            ('false', 'application/json', 400),
            ('{"status":', 'application/json', 400),
            ('', 'application/json', 400),
            ('status=going', 'application/x-www-form-urlencoded', 415),
        ],
    )
    def test_invalid_request_preserves_interest(self, client, user, event, body, content_type, status_code):
        client.force_login(user)
        interest = EventInterest.objects.create(event=event, user=user, status='interested')
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}),
            body,
            content_type=content_type,
            CONTENT_TYPE=content_type,
        )
        assert response.status_code == status_code
        interest.refresh_from_db()
        assert interest.status == 'interested'

    def test_unknown_properties_ignored(self, client, user, event):
        client.force_login(user)
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}),
            {'status': 'going', 'unknown': {'value': True}},
            content_type='application/json',
        )
        assert response.status_code == 200
        assert EventInterest.objects.get(event=event, user=user).status == 'going'

    # anonymous users are rejected with 403
    def test_anonymous_forbidden(self, client, event):
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': None}, content_type='application/json'
        )
        assert response.status_code == 403

    # GET returns 405
    def test_get_not_allowed(self, client, user, event):
        client.force_login(user)
        response = client.get(reverse('events:interest', kwargs={'pk': event.pk}))
        assert response.status_code == 405

    # counts reflect multiple users with different statuses
    def test_mixed_status_counts(self, client, user, second_user, event):
        EventInterest.objects.create(event=event, user=second_user, status='interested')
        EventInterest.objects.create(event=event, user=user, status='going')
        client.force_login(user)
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': 'going'}, content_type='application/json'
        )
        data = response.json()
        assert data['interested_count'] == 1
        assert data['going_count'] == 1

    # unpublished events return 404
    def test_unpublished_event_returns_404(self, client, user, event):
        event.publish_status = 0  # NEVER_AVAILABLE
        event.save()
        client.force_login(user)
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': None}, content_type='application/json'
        )
        assert response.status_code == 404

    def test_ended_event_rejects_new_interest(self, client, user, event):
        event.start = localdate() - timedelta(days=2)
        event.save()
        client.force_login(user)
        response = client.post(
            reverse('events:interest', kwargs={'pk': event.pk}), {'status': 'going'}, content_type='application/json'
        )
        assert response.status_code == 400
        assert not EventInterest.objects.filter(event=event, user=user).exists()

    def test_ended_event_rejects_change_but_allows_removal(self, client, user, event):
        event.start = localdate() - timedelta(days=2)
        event.save()
        interest = EventInterest.objects.create(event=event, user=user, status='interested')
        client.force_login(user)
        url = reverse('events:interest', kwargs={'pk': event.pk})
        assert client.post(url, {'status': 'going'}, content_type='application/json').status_code == 400
        interest.refresh_from_db()
        assert interest.status == 'interested'
        assert client.post(url, {'status': None}, content_type='application/json').status_code == 200
        assert not EventInterest.objects.filter(pk=interest.pk).exists()
