from django.conf import settings

from apps.accounts.permissions import Capability, capabilities_for


def app_context(request):
    user = getattr(request, "user", None)
    caps = capabilities_for(user)
    open_alerts = 0
    if Capability.INVENTORY_VIEW in caps:
        from apps.alerts.services import open_alert_count

        open_alerts = open_alert_count()
    new_tickets = 0
    if Capability.TICKETS_VIEW in caps:
        from apps.helpdesk.models import Ticket, TicketStatus

        new_tickets = Ticket.objects.filter(status=TicketStatus.NEW).count()
    my_due_tasks = 0
    if Capability.TASKS_OWN in caps:
        from django.utils import timezone

        from apps.tasks.models import OPEN_STATUSES, Task

        my_due_tasks = Task.objects.filter(
            owner=user, archived=False, status__in=OPEN_STATUSES, due_date__lte=timezone.localdate()
        ).count()
    return {
        "open_alerts": open_alerts,
        "my_due_tasks": my_due_tasks,
        "new_tickets": new_tickets,
        "ORG_NAME": settings.ORG_NAME,
        "ORG_UNIT_NAME": settings.ORG_UNIT_NAME,
        "APP_VERSION": settings.APP_VERSION,
        "caps": caps,
    }
