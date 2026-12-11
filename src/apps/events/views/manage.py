from django.contrib import messages
from django.db import transaction
from django.http import HttpResponseRedirect
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from csp_helpers.mixins import CSPViewMixin

from apps.core.mixins import PermissionMixin

from ..models import Event
from ..tasks import geocode_event


class EventManageListView(PermissionMixin, ListView):
    permission_required = 'events.manage_events'
    model = Event
    template_name = 'events/manage/event_list.html'
    context_object_name = 'events'
    paginate_by = 20

    def get_queryset(self):
        return Event.objects.prefetch_related('tags').order_by_start(descending=True)


class _EventFormMixin:
    """Share event and ticket-tier editing between create and update views"""

    ticket_formset_prefix = 'ticket_tiers'

    def get_ticket_formset(self):
        """Build the event's ticket-tier formset for the current request"""
        from ..forms import EventTicketTierFormSet

        instance = self.object if getattr(self, 'object', None) else None
        if self.request.method in {'POST', 'PUT'}:
            return EventTicketTierFormSet(self.request.POST, instance=instance, prefix=self.ticket_formset_prefix)
        return EventTicketTierFormSet(instance=instance, prefix=self.ticket_formset_prefix)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['ticket_formset'] = kwargs.get('ticket_formset') or self.get_ticket_formset()
        return context

    @transaction.atomic
    def _save_event(self, form, success_msg):
        """Save the event, tags, and ticket tiers in one transaction"""
        ticket_formset = self.get_ticket_formset()
        if not ticket_formset.is_valid():
            return self.form_invalid(form, ticket_formset=ticket_formset)

        self.object = form.save(commit=False)
        if 'address' in form.changed_data:
            # Clear stale coordinates until async geocode completes
            self.object.latitude = None
            self.object.longitude = None
        self.object.save()
        form.save_m2m()
        ticket_formset.instance = self.object
        ticket_formset.save()
        if self.object.address and 'address' in form.changed_data:
            transaction.on_commit(lambda: geocode_event(self.object.pk, self.object.address))
        messages.success(self.request, success_msg.format(title=self.object.title))
        return HttpResponseRedirect(reverse('events:event_edit', kwargs={'pk': self.object.pk}))

    def form_invalid(self, form, ticket_formset=None):
        return self.render_to_response(self.get_context_data(form=form, ticket_formset=ticket_formset))


class EventCreateView(_EventFormMixin, CSPViewMixin, PermissionMixin, CreateView):
    permission_required = 'events.manage_events'
    model = Event
    template_name = 'events/manage/event_edit.html'

    def get_form_class(self):
        from ..forms import EventForm

        return EventForm

    def form_valid(self, form):
        return self._save_event(form, 'Event "{title}" created.')


class EventUpdateView(_EventFormMixin, CSPViewMixin, PermissionMixin, UpdateView):
    permission_required = 'events.manage_events'
    model = Event
    template_name = 'events/manage/event_edit.html'

    def get_form_class(self):
        from ..forms import EventForm

        return EventForm

    def form_valid(self, form):
        return self._save_event(form, 'Event "{title}" saved.')


class EventDeleteView(PermissionMixin, DeleteView):
    permission_required = 'events.manage_events'
    model = Event
    template_name = 'events/manage/event_delete.html'
    success_url = reverse_lazy('events:manage_list')

    def form_valid(self, form):
        title = self.object.title
        result = super().form_valid(form)
        messages.success(self.request, f'Event "{title}" deleted.')
        return result
