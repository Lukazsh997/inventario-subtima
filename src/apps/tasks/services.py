"""Casos de uso da caixa de tarefas.

Regra de acesso: cada usuário só enxerga e altera as próprias tarefas; quem tem
TASKS_ALL (administrador/coordenador) enxerga e altera as de todos e pode criar
tarefas para qualquer usuário. Tudo fica no histórico da tarefa e na auditoria.
"""

from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.permissions import Capability, ensure_capability, has_capability
from apps.audit import services as audit
from apps.audit.models import AuditAction

from .models import Task, TaskAttachment, TaskPriority, TaskStatus, TaskUpdate, TaskUpdateKind

EDIT_FIELDS = ["title", "description", "topic", "status", "priority", "due_date", "owner"]
MAX_FILE_MB = 15
MAX_FILES_PER_UPLOAD = 10
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
ALLOWED_EXT = IMAGE_EXT | {
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".odt",
    ".ods",
    ".odp",
    ".txt",
    ".csv",
    ".rtf",
    ".zip",
    ".7z",
    ".rar",
    ".eml",
    ".msg",
    ".heic",
}
# Assinaturas mínimas para conferir que a "foto" é mesmo uma imagem.
_IMAGE_MAGIC = {
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".gif": [b"GIF87a", b"GIF89a"],
    ".webp": [b"RIFF"],
}


def sees_all(user) -> bool:
    return has_capability(user, Capability.TASKS_ALL)


def visible_tasks(user):
    ensure_capability(user, Capability.TASKS_OWN)
    queryset = Task.objects.select_related("owner", "created_by")
    return queryset if sees_all(user) else queryset.filter(owner=user)


def get_task(user, pk) -> Task:
    """A tarefa, se o usuário puder vê-la; senão 404 (não revela que existe)."""
    from django.http import Http404

    task = visible_tasks(user).filter(pk=pk).first()
    if task is None:
        raise Http404
    return task


def assignable_users(user):
    from apps.accounts.models import User

    if sees_all(user):
        return User.objects.filter(is_active=True).order_by("full_name")
    return User.objects.filter(pk=user.pk)


def _check_owner(actor, owner) -> None:
    if owner is None:
        raise ValidationError("Informe o responsável.")
    if owner.pk != actor.pk and not sees_all(actor):
        raise PermissionDenied("Você só pode criar e editar as suas tarefas.")
    if not owner.is_active:
        raise ValidationError("O responsável precisa ser um usuário ativo.")


def _ensure_can_edit(actor, task: Task) -> None:
    ensure_capability(actor, Capability.TASKS_OWN)
    if task.owner_id != actor.pk and not sees_all(actor):
        raise PermissionDenied("Você só pode alterar as suas tarefas.")


def _log(task, actor, kind, text):
    return TaskUpdate.objects.create(task=task, user=actor, kind=kind, text=text.strip()[:4000])


def _describe(field, value) -> str:
    if value in (None, ""):
        return "—"
    if field == "status":
        return TaskStatus(value).label
    if field == "priority":
        return TaskPriority(int(value)).label
    if field == "due_date":
        return value.strftime("%d/%m/%Y")
    if field == "owner":
        return value.full_name or value.username
    return str(value)


@transaction.atomic
def create_task(*, actor, title: str, owner=None, **fields) -> Task:
    ensure_capability(actor, Capability.TASKS_OWN)
    owner = owner or actor
    _check_owner(actor, owner)
    task = Task(owner=owner, created_by=actor, title=" ".join((title or "").split()))
    for key in ("description", "topic", "status", "priority", "due_date"):
        if fields.get(key) not in (None, ""):
            setattr(task, key, fields[key])
    task.topic = " ".join(task.topic.split())
    if task.status == TaskStatus.DONE:
        task.completed_at = timezone.now()
    task.full_clean(exclude=["owner", "created_by"])
    task.save()
    text = "Tarefa criada" + (f" por {actor.full_name} para {owner.full_name}" if owner.pk != actor.pk else "") + "."
    _log(task, actor, TaskUpdateKind.CREATED, text)
    audit.record(
        AuditAction.CREATE, user=actor, instance=task, changes=audit.diff({}, audit.snapshot(task, EDIT_FIELDS))
    )
    return task


@transaction.atomic
def update_task(*, actor, task: Task, data: dict) -> Task:
    """Altera um ou mais campos (edição inline ou formulário). Registra cada mudança no histórico."""
    _ensure_can_edit(actor, task)
    task = Task.objects.select_for_update().get(pk=task.pk)
    if "owner" in data:
        _check_owner(actor, data["owner"])
    before = {f: getattr(task, f) for f in EDIT_FIELDS}
    for field, value in data.items():
        if field not in EDIT_FIELDS:
            raise ValidationError(f"Campo inválido: {field}")
        setattr(task, field, value)
    task.title = " ".join((task.title or "").split())
    task.topic = " ".join((task.topic or "").split())
    if task.status == TaskStatus.DONE and before["status"] != TaskStatus.DONE:
        task.completed_at = timezone.now()
    elif task.status != TaskStatus.DONE:
        task.completed_at = None
    task.full_clean(exclude=["owner", "created_by"])
    changed = [f for f in EDIT_FIELDS if getattr(task, f) != before[f]]
    if not changed:
        return task
    task.save()
    lines = []
    for f in changed:
        label = Task._meta.get_field(f).verbose_name
        if f == "description":
            lines.append("Informações alteradas.")
        else:
            lines.append(f"{label.capitalize()}: {_describe(f, before[f])} → {_describe(f, getattr(task, f))}")
    _log(task, actor, TaskUpdateKind.CHANGE, "\n".join(lines))
    audit.record(
        AuditAction.UPDATE,
        user=actor,
        instance=task,
        changes=audit.diff(audit.snapshot_values(before, changed), audit.snapshot(task, changed)),
    )
    return task


@transaction.atomic
def set_archived(*, actor, task: Task, archived: bool) -> Task:
    _ensure_can_edit(actor, task)
    if task.archived == archived:
        return task
    task.archived = archived
    task.save(update_fields=["archived", "updated_at"])
    _log(task, actor, TaskUpdateKind.CHANGE, "Tarefa arquivada." if archived else "Tarefa desarquivada.")
    audit.record(AuditAction.DEACTIVATE if archived else AuditAction.REACTIVATE, user=actor, instance=task)
    return task


@transaction.atomic
def add_update(*, actor, task: Task, text: str) -> TaskUpdate:
    """Atualização (comentário). O dono e o coordenador podem escrever."""
    _ensure_can_edit(actor, task)
    if not (text or "").strip():
        raise ValidationError("Escreva a atualização.")
    return _log(task, actor, TaskUpdateKind.COMMENT, text)


def _validate_file(uploaded) -> tuple[str, bool]:
    name = Path(uploaded.name or "arquivo").name[:200]
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise ValidationError(f"{name}: tipo de arquivo não permitido.")
    if uploaded.size > MAX_FILE_MB * 1024 * 1024:
        raise ValidationError(f"{name}: maior que {MAX_FILE_MB} MB.")
    if uploaded.size == 0:
        raise ValidationError(f"{name}: arquivo vazio.")
    is_image = ext in IMAGE_EXT
    if is_image:
        head = uploaded.read(12)
        uploaded.seek(0)
        if not any(head.startswith(m) for m in _IMAGE_MAGIC[ext]):
            raise ValidationError(f"{name}: o conteúdo não é uma imagem válida.")
    return name, is_image


@transaction.atomic
def attach_files(*, actor, task: Task, files) -> list[TaskAttachment]:
    _ensure_can_edit(actor, task)
    files = list(files)
    if not files:
        raise ValidationError("Escolha pelo menos um arquivo.")
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise ValidationError(f"Envie no máximo {MAX_FILES_PER_UPLOAD} arquivos por vez.")
    checked = [(f, *_validate_file(f)) for f in files]  # valida todos antes de gravar qualquer um
    created = []
    for uploaded, name, is_image in checked:
        attachment = TaskAttachment(
            task=task, original_name=name, size=uploaded.size, is_image=is_image, uploaded_by=actor
        )
        attachment.file.save(name, uploaded, save=False)
        attachment.save()
        created.append(attachment)
    names = ", ".join(a.original_name for a in created)
    _log(task, actor, TaskUpdateKind.FILE, f"Anexado: {names}")
    audit.record(
        AuditAction.UPDATE,
        user=actor,
        instance=task,
        summary=f"Anexos em {task}"[:255],
        changes={"anexos": {"de": None, "para": names}},
    )
    return created


def remove_attachment(*, actor, attachment: TaskAttachment) -> None:
    task = attachment.task
    _ensure_can_edit(actor, task)
    with transaction.atomic():
        name, path = attachment.original_name, attachment.file.name
        TaskAttachment.objects.filter(pk=attachment.pk).delete()
        _log(task, actor, TaskUpdateKind.FILE, f"Removido: {name}")
        audit.record(AuditAction.UPDATE, user=actor, instance=task, changes={"anexos": {"de": name, "para": None}})
        storage = attachment.file.storage
        transaction.on_commit(lambda: storage.delete(path))
