"""Casos de uso dos chamados (permissão, histórico e auditoria em cada operação)."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.permissions import Capability, ensure_capability, has_capability
from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core.numbering import next_number

from .models import OPEN_STATUSES, Ticket, TicketEvent, TicketEventKind, TicketStatus

EDIT_FIELDS = ["title", "description", "category", "priority", "sector", "requester", "requester_contact", "equipment"]
AUDIT_FIELDS = [*EDIT_FIELDS, "status", "assignee"]


def technicians():
    """Usuários que podem ser responsáveis por chamados."""
    from apps.accounts.models import User

    return [u for u in User.objects.filter(is_active=True).order_by("full_name") if can_operate(u)]


def can_operate(user) -> bool:
    return has_capability(user, Capability.TICKETS_OPERATE)


def _event(ticket, actor, kind, text="", from_status="", to_status=""):
    return TicketEvent.objects.create(
        ticket=ticket, user=actor, kind=kind, text=text.strip(), from_status=from_status, to_status=to_status
    )


def _check(data: dict) -> None:
    requester, sector = data.get("requester"), data.get("sector")
    if requester is not None and sector is not None and requester.sector_id != sector.pk:
        raise ValidationError("O solicitante pertence a outro setor. Confira o setor do chamado.")


@transaction.atomic
def open_ticket(*, actor, data: dict, assignee=None) -> Ticket:
    ensure_capability(actor, Capability.TICKETS_OPERATE)
    _check(data)
    ticket = Ticket(opened_by=actor, number=next_number("CH"))
    for field in EDIT_FIELDS:
        if field in data:
            setattr(ticket, field, data[field])
    if ticket.sector_id is None:
        raise ValidationError("Informe o setor do chamado.")
    ticket.title = " ".join(ticket.title.split())
    if assignee is not None:
        _ensure_assignable(assignee)
        ticket.assignee = assignee
    ticket.full_clean(exclude=["number", "opened_by"])
    ticket.save()
    _event(ticket, actor, TicketEventKind.CREATED, ticket.description[:500])
    audit.record(
        AuditAction.CREATE, user=actor, instance=ticket, changes=audit.diff({}, audit.snapshot(ticket, AUDIT_FIELDS))
    )
    return ticket


@transaction.atomic
def update_ticket(*, actor, ticket: Ticket, data: dict) -> Ticket:
    ensure_capability(actor, Capability.TICKETS_OPERATE)
    ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
    _check(data)
    before = audit.snapshot(ticket, EDIT_FIELDS)
    for field in EDIT_FIELDS:
        if field in data:
            setattr(ticket, field, data[field])
    ticket.title = " ".join(ticket.title.split())
    ticket.full_clean(exclude=["number", "opened_by"])
    changes = audit.diff(before, audit.snapshot(ticket, EDIT_FIELDS))
    if changes:
        ticket.save()
        labels = ", ".join(str(Ticket._meta.get_field(f).verbose_name) for f in changes)
        _event(ticket, actor, TicketEventKind.UPDATED, f"Alterado: {labels}.")
        audit.record(AuditAction.UPDATE, user=actor, instance=ticket, changes=changes)
    return ticket


def _ensure_assignable(user) -> None:
    if user is not None and (not user.is_active or not can_operate(user)):
        raise ValidationError("O responsável precisa ser um usuário ativo da equipe técnica.")


@transaction.atomic
def assign(*, actor, ticket: Ticket, assignee) -> Ticket:
    ensure_capability(actor, Capability.TICKETS_OPERATE)
    ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
    _ensure_assignable(assignee)
    if ticket.assignee_id == (assignee.pk if assignee else None):
        return ticket
    before = audit.snapshot(ticket, ["assignee"])
    ticket.assignee = assignee
    ticket.save(update_fields=["assignee", "updated_at"])
    _event(ticket, actor, TicketEventKind.ASSIGNED, f"Responsável: {assignee.full_name if assignee else 'ninguém'}.")
    audit.record(
        AuditAction.UPDATE,
        user=actor,
        instance=ticket,
        changes=audit.diff(before, audit.snapshot(ticket, ["assignee"])),
    )
    return ticket


@transaction.atomic
def change_status(*, actor, ticket: Ticket, status: str, note: str = "") -> Ticket:
    """Move o chamado entre colunas. Resolver exige a solução; aguardar exige o motivo."""
    ensure_capability(actor, Capability.TICKETS_OPERATE)
    if status not in TicketStatus.values:
        raise ValidationError("Situação inválida.")
    ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
    if ticket.status == status:
        return ticket
    note = (note or "").strip()
    previous = ticket.status
    now = timezone.now()
    if status == TicketStatus.RESOLVED:
        if not note:
            raise ValidationError("Descreva a solução aplicada para resolver o chamado.")
        ticket.resolution, ticket.resolved_at = note, now
    elif status == TicketStatus.WAITING:
        if not note:
            raise ValidationError("Informe o que o chamado está aguardando (peça, usuário, fornecedor…).")
        ticket.waiting_reason = note[:200]
    elif status == TicketStatus.CANCELED and not note:
        raise ValidationError("Informe o motivo do cancelamento.")
    if status in OPEN_STATUSES:
        ticket.resolved_at = None
    if status != TicketStatus.WAITING:
        ticket.waiting_reason = ""
    if status == TicketStatus.IN_PROGRESS:
        ticket.started_at = ticket.started_at or now
        if ticket.assignee_id is None:  # quem pega o chamado vira o responsável
            ticket.assignee = actor
    ticket.status = status
    ticket.save()
    _event(ticket, actor, TicketEventKind.STATUS, note, from_status=previous, to_status=status)
    audit.record(AuditAction.UPDATE, user=actor, instance=ticket, changes={"status": {"de": previous, "para": status}})
    return ticket


@transaction.atomic
def comment(*, actor, ticket: Ticket, text: str) -> TicketEvent:
    ensure_capability(actor, Capability.TICKETS_OPERATE)
    if not text.strip():
        raise ValidationError("Escreva o comentário.")
    return _event(ticket, actor, TicketEventKind.COMMENT, text[:4000])
