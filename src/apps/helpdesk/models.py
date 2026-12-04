"""Chamados da equipe de TI: quadro Kanban, responsável e histórico imutável."""

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.models import TimeStampedModel


class TicketStatus(models.TextChoices):
    NEW = "novo", "Novo"
    IN_PROGRESS = "atendimento", "Em atendimento"
    WAITING = "aguardando", "Aguardando"
    RESOLVED = "resolvido", "Resolvido"
    CANCELED = "cancelado", "Cancelado"


#: Colunas do quadro, na ordem. Cancelados ficam fora do quadro (só na lista).
BOARD_COLUMNS = [TicketStatus.NEW, TicketStatus.IN_PROGRESS, TicketStatus.WAITING, TicketStatus.RESOLVED]
OPEN_STATUSES = [TicketStatus.NEW, TicketStatus.IN_PROGRESS, TicketStatus.WAITING]


class TicketPriority(models.IntegerChoices):
    LOW = 1, "Baixa"
    NORMAL = 2, "Normal"
    HIGH = 3, "Alta"
    URGENT = 4, "Urgente"


class TicketCategory(models.TextChoices):
    HARDWARE = "hardware", "Computador / hardware"
    PRINTER = "impressora", "Impressora"
    NETWORK = "rede", "Rede / internet"
    SOFTWARE = "software", "Sistema / software"
    ACCOUNT = "acesso", "Acesso / senha / e-mail"
    PHONE = "telefonia", "Telefonia"
    OTHER = "outro", "Outro"


class Ticket(TimeStampedModel):
    number = models.CharField("número", max_length=20, unique=True, editable=False)
    title = models.CharField("assunto", max_length=200)
    description = models.TextField("descrição", blank=True)
    category = models.CharField(
        "categoria", max_length=16, choices=TicketCategory.choices, default=TicketCategory.OTHER
    )
    priority = models.PositiveSmallIntegerField(
        "prioridade", choices=TicketPriority.choices, default=TicketPriority.NORMAL
    )
    status = models.CharField("situação", max_length=16, choices=TicketStatus.choices, default=TicketStatus.NEW)
    sector = models.ForeignKey(
        "organization.Sector", verbose_name="setor", on_delete=models.PROTECT, related_name="tickets"
    )
    requester = models.ForeignKey(
        "organization.Recipient",
        verbose_name="solicitante",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tickets",
    )
    requester_contact = models.CharField("contato do solicitante", max_length=120, blank=True)
    equipment = models.ForeignKey(
        "catalog.Equipment",
        verbose_name="equipamento",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tickets",
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="responsável",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="assigned_tickets",
    )
    opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="aberto por", on_delete=models.PROTECT, related_name="opened_tickets"
    )
    waiting_reason = models.CharField("aguardando", max_length=200, blank=True)
    resolution = models.TextField("solução aplicada", blank=True)
    started_at = models.DateTimeField("início do atendimento", null=True, blank=True)
    resolved_at = models.DateTimeField("resolvido em", null=True, blank=True)

    class Meta:
        ordering = ["-priority", "created_at"]
        verbose_name = "chamado"
        verbose_name_plural = "chamados"
        indexes = [models.Index(fields=["status", "-priority", "created_at"], name="ticket_board_idx")]

    def __str__(self) -> str:
        return f"{self.number} — {self.title}"

    def get_absolute_url(self) -> str:
        return reverse("helpdesk:detail", args=[self.pk])

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    @property
    def age_days(self) -> int:
        end = self.resolved_at or timezone.now()
        return (end - self.created_at).days

    @property
    def age_label(self) -> str:
        days = self.age_days
        if days == 0:
            hours = int((timezone.now() - self.created_at).total_seconds() // 3600)
            return "agora" if hours == 0 else f"há {hours} h"
        return "há 1 dia" if days == 1 else f"há {days} dias"


class TicketEventKind(models.TextChoices):
    CREATED = "criado", "Abertura"
    STATUS = "situacao", "Mudança de situação"
    ASSIGNED = "responsavel", "Responsável"
    UPDATED = "edicao", "Edição"
    COMMENT = "comentario", "Comentário"


class TicketEvent(models.Model):
    """Linha do tempo do chamado. Somente inserção: o banco rejeita UPDATE e DELETE."""

    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="events")
    created_at = models.DateTimeField("data/hora", auto_now_add=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=TicketEventKind.choices)
    from_status = models.CharField(max_length=16, choices=TicketStatus.choices, blank=True)
    to_status = models.CharField(max_length=16, choices=TicketStatus.choices, blank=True)
    text = models.TextField(blank=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"{self.ticket.number} · {self.get_kind_display()}"
