from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import User
from apps.accounts.permissions import Capability, require_capability
from apps.core.listing import apply_search, paginate
from apps.organization.models import Sector

from . import services
from .forms import TicketForm
from .models import BOARD_COLUMNS, OPEN_STATUSES, Ticket, TicketPriority, TicketStatus

SEARCH_FIELDS = [
    "number",
    "title",
    "description",
    "requester__full_name",
    "sector__name",
    "sector__acronym",
    "equipment__asset_tag",
    "equipment__serial_number",
]
NOTE_REQUIRED = {
    TicketStatus.WAITING: "O que o chamado está aguardando?",
    TicketStatus.RESOLVED: "Qual foi a solução aplicada?",
    TicketStatus.CANCELED: "Por que o chamado foi cancelado?",
}


def _base_queryset():
    return Ticket.objects.select_related("sector", "requester", "assignee", "equipment")


def _filters(request, queryset):
    f = {k: request.GET.get(k, "") for k in ("q", "responsavel", "setor", "prioridade")}
    queryset = apply_search(queryset, f["q"], SEARCH_FIELDS)
    if f["responsavel"] == "meus":
        queryset = queryset.filter(assignee=request.user)
    elif f["responsavel"] == "sem":
        queryset = queryset.filter(assignee__isnull=True)
    elif f["responsavel"].isdigit():
        queryset = queryset.filter(assignee_id=int(f["responsavel"]))
    if f["setor"].isdigit():
        queryset = queryset.filter(sector_id=int(f["setor"]))
    if f["prioridade"].isdigit():
        queryset = queryset.filter(priority=int(f["prioridade"]))
    return queryset, f


def _filter_context(request, f):
    return {
        "f": f,
        "technicians": services.technicians(),
        "sectors": Sector.objects.filter(Q(active=True) | Q(tickets__isnull=False)).distinct().order_by("name"),
        "priorities": TicketPriority.choices,
    }


@require_GET
@require_capability(Capability.TICKETS_VIEW)
def board(request):
    days = request.GET.get("resolvidos", "7")
    days = int(days) if days.isdigit() and 0 < int(days) <= 90 else 7
    queryset, f = _filters(request, _base_queryset())
    since = timezone.now() - timedelta(days=days)
    tickets = list(
        queryset.filter(Q(status__in=OPEN_STATUSES) | Q(status=TicketStatus.RESOLVED, resolved_at__gte=since))
    )
    columns = [
        {
            "status": s,
            "label": s.label,
            "tickets": [t for t in tickets if t.status == s],
            "note": NOTE_REQUIRED.get(s, ""),
        }
        for s in BOARD_COLUMNS
    ]
    for column in columns:
        if column["status"] == TicketStatus.RESOLVED:
            column["tickets"].sort(key=lambda t: t.resolved_at, reverse=True)
    return render(
        request,
        "helpdesk/board.html",
        {
            "columns": columns,
            "days": days,
            "can_operate": services.can_operate(request.user),
            **_filter_context(request, f),
        },
    )


@require_GET
@require_capability(Capability.TICKETS_VIEW)
def ticket_list(request):
    queryset, f = _filters(request, _base_queryset())
    status = request.GET.get("situacao", "")
    if status == "abertos":
        queryset = queryset.filter(status__in=OPEN_STATUSES)
    elif status in TicketStatus.values:
        queryset = queryset.filter(status=status)
    counts = dict(Ticket.objects.values_list("status").annotate(n=Count("id")))
    page, querystring = paginate(request, queryset.order_by("-created_at"))
    return render(
        request,
        "helpdesk/list.html",
        {
            "page": page,
            "querystring": querystring,
            "status": status,
            "statuses": TicketStatus.choices,
            "counts": counts,
            **_filter_context(request, f),
        },
    )


def _form_data(form):
    data = {k: form.cleaned_data.get(k) for k in services.EDIT_FIELDS}
    data["description"] = data["description"] or ""
    data["requester_contact"] = data["requester_contact"] or ""
    return data


@require_http_methods(["GET", "POST"])
@require_capability(Capability.TICKETS_OPERATE)
def ticket_create(request):
    technicians = services.technicians()
    initial = {"equipment_code": request.GET.get("equipamento", "")[:255]}
    form = TicketForm(request.POST or None, technicians=technicians, initial=initial)
    if request.method == "POST" and form.is_valid():
        assignee_id = form.cleaned_data.get("assignee")
        assignee = next((u for u in technicians if u.pk == assignee_id), None)
        try:
            ticket = services.open_ticket(actor=request.user, data=_form_data(form), assignee=assignee)
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            messages.success(request, f"Chamado {ticket.number} aberto.")
            if request.POST.get("abrir"):
                return redirect(ticket)
            return redirect("helpdesk:board")
    return render(request, "helpdesk/form.html", {"form": form, "ticket": None})


@require_http_methods(["GET", "POST"])
@require_capability(Capability.TICKETS_OPERATE)
def ticket_update(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    initial = {
        "title": ticket.title,
        "description": ticket.description,
        "category": ticket.category,
        "priority": ticket.priority,
        "requester": ticket.requester_id,
        "requester_contact": ticket.requester_contact,
        "sector": ticket.sector_id,
        "equipment_code": (ticket.equipment.serial_number or ticket.equipment.asset_tag or ticket.equipment.lessor_code)
        if ticket.equipment
        else "",
    }
    form = TicketForm(request.POST or None, initial=initial, with_assignee=False)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_ticket(actor=request.user, ticket=ticket, data=_form_data(form))
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            messages.success(request, "Chamado atualizado.")
            return redirect(ticket)
    return render(request, "helpdesk/form.html", {"form": form, "ticket": ticket})


@require_GET
@require_capability(Capability.TICKETS_VIEW)
def ticket_detail(request, pk):
    ticket = get_object_or_404(_base_queryset().select_related("opened_by"), pk=pk)
    events = ticket.events.select_related("user")
    return render(
        request,
        "helpdesk/detail.html",
        {
            "ticket": ticket,
            "events": events,
            "can_operate": services.can_operate(request.user),
            "technicians": services.technicians(),
            "next_statuses": [
                {"status": s, "label": s.label, "note": NOTE_REQUIRED.get(s, "")}
                for s in [*BOARD_COLUMNS, TicketStatus.CANCELED]
                if s != ticket.status
            ],
            "other_open": ticket.equipment.tickets.exclude(pk=ticket.pk).filter(status__in=OPEN_STATUSES)
            if ticket.equipment
            else [],
        },
    )


def _wants_json(request) -> bool:
    return request.headers.get("Accept", "").startswith("application/json")


@require_POST
@require_capability(Capability.TICKETS_OPERATE)
def ticket_move(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    try:
        ticket = services.change_status(
            actor=request.user, ticket=ticket, status=request.POST.get("status", ""), note=request.POST.get("nota", "")
        )
    except ValidationError as exc:
        if _wants_json(request):
            return JsonResponse({"ok": False, "error": " ".join(exc.messages)}, status=400)
        messages.error(request, " ".join(exc.messages))
    else:
        if _wants_json(request):
            return JsonResponse(
                {
                    "ok": True,
                    "status": ticket.status,
                    "label": ticket.get_status_display(),
                    "assignee": ticket.assignee.full_name if ticket.assignee else "",
                }
            )
        messages.success(request, f"{ticket.number}: {ticket.get_status_display()}.")
    return redirect(request.POST.get("voltar") == "quadro" and "helpdesk:board" or ticket)


@require_POST
@require_capability(Capability.TICKETS_OPERATE)
def ticket_assign(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    value = request.POST.get("responsavel", "")
    if value == "eu":
        assignee = request.user
    elif value.isdigit():
        assignee = get_object_or_404(User, pk=int(value))
    else:
        assignee = None
    try:
        services.assign(actor=request.user, ticket=ticket, assignee=assignee)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, "Responsável atualizado.")
    return redirect(ticket)


@require_POST
@require_capability(Capability.TICKETS_OPERATE)
def ticket_comment(request, pk):
    ticket = get_object_or_404(Ticket, pk=pk)
    try:
        services.comment(actor=request.user, ticket=ticket, text=request.POST.get("texto", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(f"{ticket.get_absolute_url()}#historico")
