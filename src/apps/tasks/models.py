"""Caixa de tarefas: cada usuário controla as próprias tarefas; o administrador vê as de todos."""

import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.models import TimeStampedModel


class TaskStatus(models.TextChoices):
    TODO = "a_fazer", "A fazer"
    WORKING = "andamento", "Em andamento"
    STUCK = "parado", "Parado"
    DONE = "concluido", "Concluído"


OPEN_STATUSES = [TaskStatus.TODO, TaskStatus.WORKING, TaskStatus.STUCK]


class TaskPriority(models.IntegerChoices):
    LOW = 1, "Baixa"
    MEDIUM = 2, "Média"
    HIGH = 3, "Alta"
    CRITICAL = 4, "Crítica"


class Task(TimeStampedModel):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="responsável", on_delete=models.PROTECT, related_name="tasks"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="criada por", on_delete=models.PROTECT, related_name="+"
    )
    title = models.CharField("tarefa", max_length=200)
    description = models.TextField("informações", blank=True)
    topic = models.CharField("projeto / assunto", max_length=80, blank=True)
    status = models.CharField("status", max_length=12, choices=TaskStatus.choices, default=TaskStatus.TODO)
    priority = models.PositiveSmallIntegerField("prioridade", choices=TaskPriority.choices, default=TaskPriority.MEDIUM)
    due_date = models.DateField("prazo", null=True, blank=True)
    completed_at = models.DateTimeField("concluída em", null=True, blank=True)
    archived = models.BooleanField("arquivada", default=False)

    class Meta:
        ordering = ["due_date", "-priority", "created_at"]
        verbose_name = "tarefa"
        verbose_name_plural = "tarefas"
        indexes = [models.Index(fields=["owner", "archived", "status"], name="task_owner_idx")]

    def __str__(self) -> str:
        return self.title

    def get_absolute_url(self) -> str:
        return reverse("tasks:detail", args=[self.pk])

    @property
    def is_done(self) -> bool:
        return self.status == TaskStatus.DONE

    @property
    def deadline_state(self) -> str:
        """atrasada | hoje | semana | futura | sem_prazo | concluida — usado na cor do prazo e nos grupos."""
        if self.is_done:
            return "concluida"
        if self.due_date is None:
            return "sem_prazo"
        today = timezone.localdate()
        if self.due_date < today:
            return "atrasada"
        if self.due_date == today:
            return "hoje"
        if self.due_date <= today + timedelta(days=7):
            return "semana"
        return "futura"


DEADLINE_GROUPS = [
    ("atrasada", "Atrasadas"),
    ("hoje", "Para hoje"),
    ("semana", "Próximos 7 dias"),
    ("futura", "Mais adiante"),
    ("sem_prazo", "Sem prazo"),
    ("concluida", "Concluídas"),
]


def _upload_to(instance, filename: str) -> str:
    ext = Path(filename).suffix.lower()[:10]
    today = timezone.localdate()
    return f"tarefas/{today:%Y/%m}/{uuid.uuid4().hex}{ext}"


class TaskAttachment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="attachments")
    file = models.FileField(upload_to=_upload_to, max_length=200)
    original_name = models.CharField("nome do arquivo", max_length=200)
    size = models.PositiveIntegerField("tamanho (bytes)")
    is_image = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField("enviado em", auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.original_name


class TaskUpdateKind(models.TextChoices):
    CREATED = "criada", "Criação"
    CHANGE = "alteracao", "Alteração"
    COMMENT = "comentario", "Atualização"
    FILE = "arquivo", "Arquivo"


class TaskUpdate(models.Model):
    """Atualizações e histórico da tarefa. Somente inserção: o banco rejeita UPDATE e DELETE."""

    task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name="updates")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12, choices=TaskUpdateKind.choices)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.task_id} · {self.get_kind_display()}"
