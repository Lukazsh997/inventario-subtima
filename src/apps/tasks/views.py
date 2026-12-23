import mimetypes
from datetime import datetime, timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import User
from apps.accounts.permissions import Capability, require_capability
from apps.core.listing import apply_search

from . import services
from .forms import TaskForm
from .models import DEADLINE_GROUPS, OPEN_STATUSES, Task, TaskAttachment, TaskPriority, TaskStatus, TaskUpdateKind

GROUPINGS = {"prazo": "Prazo", "status": "Status", "projeto": "Projeto", "responsavel": "Responsável"}
DONE_WINDOW_DAYS = 30


def _annotated(queryset):
    return queryset.annotate(
        n_files=Count("attachments", distinct=True),
        n_updates=Count("updates", filter=Q(updates__kind=TaskUpdateKind.COMMENT), distinct=True),
    )


def _filtered(request):
    """Tarefas visíveis ao usuário, com os filtros da tela. Retorna (queryset, filtros, usuário filtrado)."""
    user = request.user
    queryset = services.visible_tasks(user)
    f = {
        k: request.GET.get(k, "") for k in ("q", "status", "prioridade", "projeto", "usuario", "arquivadas", "agrupar")
    }
    selected_user = None
    if services.sees_all(user):
        if f["usuario"].isdigit():
            selected_user = get_object_or_404(User, pk=int(f["usuario"]))
            queryset = queryset.filter(owner=selected_user)
        elif f["usuario"] != "todos":
            queryset = queryset.filter(owner=user)
    queryset = queryset.filter(archived=f["arquivadas"] == "1")
    queryset = apply_search(queryset, f["q"], ["title", "description", "topic"])
    if f["status"] in TaskStatus.values:
        queryset = queryset.filter(status=f["status"])
    elif f["status"] == "abertas":
        queryset = queryset.filter(status__in=OPEN_STATUSES)
    if f["prioridade"].isdigit():
        queryset = queryset.filter(priority=int(f["prioridade"]))
    if f["projeto"]:
        queryset = queryset.filter(topic__iexact=f["projeto"])
    # Concluídas antigas saem da tela principal (continuam acessíveis pelo filtro de status).
    if f["status"] != TaskStatus.DONE:
        since = timezone.now() - timedelta(days=DONE_WINDOW_DAYS)
        queryset = queryset.exclude(status=TaskStatus.DONE, completed_at__lt=since)
    return _annotated(queryset), f, selected_user


def _summary(tasks):
    total = len(tasks) or 1
    return [
        {"status": s, "label": s.label, "n": n, "pct": round(n * 100 / total, 1)}
        for s in TaskStatus
        if (n := sum(1 for t in tasks if t.status == s))
    ]


def _group_key(task, grouping):
    if grouping == "status":
        return task.status
    if grouping == "projeto":
        return task.topic or ""
    if grouping == "responsavel":
        return task.owner_id
    return task.deadline_state


def _groups(tasks, grouping):
    if grouping == "status":
        order = [(s.value, s.label) for s in TaskStatus]
    elif grouping == "projeto":
        topics = sorted({t.topic for t in tasks if t.topic}, key=str.lower)
        order = [(t, t) for t in topics] + [("", "Sem projeto")]
    elif grouping == "responsavel":
        owners = sorted({t.owner for t in tasks}, key=lambda u: (u.full_name or u.username).lower())
        order = [(u.pk, u.full_name or u.username) for u in owners]
    else:
        order = DEADLINE_GROUPS
    groups = []
    for key, label in order:
        items = [t for t in tasks if _group_key(t, grouping) == key]
        if grouping == "prazo" and key == "concluida":
            items.sort(key=lambda t: t.completed_at or t.updated_at, reverse=True)
        if items or (grouping in ("prazo", "status") and key not in ("concluida", TaskStatus.DONE)):
            groups.append({"key": key, "label": label, "tasks": items, "summary": _summary(items)})
    return groups


def _common(request, f, selected_user):
    user = request.user
    topics = (
        services.visible_tasks(user)
        .filter(archived=False)
        .exclude(topic="")
        .values_list("topic", flat=True)
        .distinct()
        .order_by("topic")
    )
    return {
        "f": f,
        "sees_all": services.sees_all(user),
        "selected_user": selected_user,
        "users": services.assignable_users(user),
        "topics": list(topics)[:200],
        "statuses": TaskStatus.choices,
        "priorities": TaskPriority.choices,
        "today": timezone.localdate(),
        "groupings": GROUPINGS,
    }


@require_GET
@require_capability(Capability.TASKS_OWN)
def task_list(request):
    queryset, f, selected_user = _filtered(request)
    grouping = f["agrupar"] if f["agrupar"] in GROUPINGS else "prazo"
    if grouping == "responsavel" and not services.sees_all(request.user):
        grouping = "prazo"
    f["agrupar"] = grouping
    tasks = list(queryset)
    show_owner = services.sees_all(request.user) and f["usuario"] == "todos"
    return render(
        request,
        "tasks/list.html",
        {
            "groups": _groups(tasks, grouping),
            "total": len(tasks),
            "show_owner": show_owner,
            **_common(request, f, selected_user),
        },
    )


@require_GET
@require_capability(Capability.TASKS_OWN)
def task_board(request):
    queryset, f, selected_user = _filtered(request)
    tasks = list(queryset)
    columns = [
        {"status": s, "label": s.label, "tickets": [t for t in tasks if t.status == s], "note": ""} for s in TaskStatus
    ]
    show_owner = services.sees_all(request.user) and f["usuario"] == "todos"
    return render(
        request,
        "tasks/board.html",
        {
            "columns": columns,
            "show_owner": show_owner,
            **_common(request, f, selected_user),
        },
    )


@require_GET
@require_capability(Capability.TASKS_ALL)
def team(request):
    today = timezone.localdate()
    since = timezone.now() - timedelta(days=7)
    users = (
        User.objects.filter(is_active=True)
        .annotate(
            open_n=Count("tasks", filter=Q(tasks__archived=False, tasks__status__in=OPEN_STATUSES)),
            todo_n=Count("tasks", filter=Q(tasks__archived=False, tasks__status=TaskStatus.TODO)),
            working_n=Count("tasks", filter=Q(tasks__archived=False, tasks__status=TaskStatus.WORKING)),
            stuck_n=Count("tasks", filter=Q(tasks__archived=False, tasks__status=TaskStatus.STUCK)),
            late_n=Count(
                "tasks", filter=Q(tasks__archived=False, tasks__status__in=OPEN_STATUSES, tasks__due_date__lt=today)
            ),
            today_n=Count(
                "tasks", filter=Q(tasks__archived=False, tasks__status__in=OPEN_STATUSES, tasks__due_date=today)
            ),
            done7_n=Count("tasks", filter=Q(tasks__status=TaskStatus.DONE, tasks__completed_at__gte=since)),
        )
        .order_by("-late_n", "full_name")
    )
    rows = []
    for u in users:
        total = u.open_n or 1
        rows.append(
            {
                "user": u,
                "bars": [
                    {"status": "a_fazer", "label": "A fazer", "n": u.todo_n, "pct": u.todo_n * 100 / total},
                    {
                        "status": "andamento",
                        "label": "Em andamento",
                        "n": u.working_n,
                        "pct": u.working_n * 100 / total,
                    },
                    {"status": "parado", "label": "Parado", "n": u.stuck_n, "pct": u.stuck_n * 100 / total},
                ],
            }
        )
    totals = {
        k: sum(getattr(r["user"], k) for r in rows) for k in ("open_n", "late_n", "today_n", "stuck_n", "done7_n")
    }
    return render(request, "tasks/team.html", {"rows": rows, "totals": totals})


def _form_users(request):
    return services.assignable_users(request.user)


@require_http_methods(["GET", "POST"])
@require_capability(Capability.TASKS_OWN)
def task_create(request):
    users = _form_users(request)
    owner_param = request.POST.get("owner") or request.GET.get("usuario") or request.user.pk
    initial = {
        "owner": owner_param,
        "due_date": request.GET.get("prazo") or None,
        "topic": request.GET.get("projeto", ""),
    }
    if request.method == "POST" and request.POST.get("rapida") == "1":
        # Adição rápida a partir da tabela: só o título (e o prazo/projeto/responsável do grupo, se houver).
        try:
            owner = users.get(pk=int(owner_param)) if str(owner_param).isdigit() else request.user
            due = request.POST.get("due_date") or None
            task = services.create_task(
                actor=request.user,
                title=request.POST.get("title", ""),
                owner=owner,
                due_date=datetime.strptime(due, "%Y-%m-%d").date() if due else None,
                topic=request.POST.get("topic", ""),
            )
        except (ValidationError, ValueError, User.DoesNotExist) as exc:
            messages.error(request, " ".join(getattr(exc, "messages", ["Dados inválidos."])))
        else:
            messages.success(request, f"Tarefa criada: {task.title}")
        return redirect(request.POST.get("voltar") or "tasks:list")
    form = TaskForm(request.POST or None, users=users, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            task = services.create_task(actor=request.user, **data)
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            messages.success(request, "Tarefa criada. Agora você pode anexar arquivos e fotos.")
            return redirect(task)
    return render(request, "tasks/form.html", {"form": form, "topics": _common(request, {}, None)["topics"]})


@require_http_methods(["GET", "POST"])
@require_capability(Capability.TASKS_OWN)
def task_detail(request, pk):
    task = services.get_task(request.user, pk)
    users = _form_users(request)
    if not services.sees_all(request.user):
        users = User.objects.filter(pk=task.owner_id)
    initial = {f: getattr(task, f) for f in ("title", "status", "priority", "due_date", "topic", "description")}
    initial["owner"] = task.owner_id
    form = TaskForm(request.POST or None, users=users, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_task(actor=request.user, task=task, data=form.cleaned_data)
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            messages.success(request, "Tarefa salva.")
            return redirect(task)
    attachments = list(task.attachments.select_related("uploaded_by"))
    return render(
        request,
        "tasks/detail.html",
        {
            "task": task,
            "form": form,
            "updates": task.updates.select_related("user"),
            "images": [a for a in attachments if a.is_image],
            "files": [a for a in attachments if not a.is_image],
            "max_mb": services.MAX_FILE_MB,
            "allowed": ", ".join(sorted(e.strip(".") for e in services.ALLOWED_EXT)),
            "topics": _common(request, {}, None)["topics"],
        },
    )


def _parse_field(request, field, raw, task):
    if field == "status":
        if raw not in TaskStatus.values:
            raise ValidationError("Status inválido.")
        return raw
    if field == "priority":
        if not raw.isdigit() or int(raw) not in TaskPriority.values:
            raise ValidationError("Prioridade inválida.")
        return int(raw)
    if field == "due_date":
        if not raw:
            return None
        try:
            return datetime.strptime(raw, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValidationError("Data inválida.") from exc
    if field == "topic":
        return raw.strip()[:80]
    if field == "title":
        if not raw.strip():
            raise ValidationError("A tarefa precisa de um título.")
        return raw
    if field == "owner":
        if not raw.isdigit():
            raise ValidationError("Responsável inválido.")
        return get_object_or_404(User, pk=int(raw))
    raise ValidationError("Campo não editável.")


@require_POST
@require_capability(Capability.TASKS_OWN)
def task_field(request, pk):
    """Edição inline da tabela (estilo planilha). Responde com a linha redesenhada."""
    task = services.get_task(request.user, pk)
    field = request.POST.get("field", "")
    try:
        value = _parse_field(request, field, request.POST.get("value", ""), task)
        services.update_task(actor=request.user, task=task, data={field: value})
    except ValidationError as exc:
        return JsonResponse({"ok": False, "error": " ".join(exc.messages)}, status=400)
    task = _annotated(Task.objects.select_related("owner", "created_by")).get(pk=task.pk)
    grouping = request.POST.get("agrupar", "prazo")
    html = render_to_string(
        "tasks/_row.html",
        {
            "t": task,
            "show_owner": request.POST.get("show_owner") == "1",
            "statuses": TaskStatus.choices,
            "priorities": TaskPriority.choices,
            "users": services.assignable_users(request.user),
            "sees_all": services.sees_all(request.user),
            "f": {"agrupar": grouping},
        },
        request=request,
    )
    return JsonResponse({"ok": True, "row": html, "group": str(_group_key(task, grouping))})


@require_POST
@require_capability(Capability.TASKS_OWN)
def task_move(request, pk):
    """Usado pelo quadro (arrastar entre colunas)."""
    task = services.get_task(request.user, pk)
    try:
        status = _parse_field(request, "status", request.POST.get("status", ""), task)
        task = services.update_task(actor=request.user, task=task, data={"status": status})
    except ValidationError as exc:
        return JsonResponse({"ok": False, "error": " ".join(exc.messages)}, status=400)
    return JsonResponse({"ok": True, "status": task.status, "label": task.get_status_display(), "assignee": ""})


@require_POST
@require_capability(Capability.TASKS_OWN)
def task_archive(request, pk):
    task = services.get_task(request.user, pk)
    archive = request.POST.get("arquivar") == "1"
    services.set_archived(actor=request.user, task=task, archived=archive)
    messages.success(request, "Tarefa arquivada." if archive else "Tarefa desarquivada.")
    return redirect("tasks:list" if archive else task)


@require_POST
@require_capability(Capability.TASKS_OWN)
def task_comment(request, pk):
    task = services.get_task(request.user, pk)
    try:
        services.add_update(actor=request.user, task=task, text=request.POST.get("texto", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return redirect(f"{task.get_absolute_url()}#atualizacoes")


@require_POST
@require_capability(Capability.TASKS_OWN)
def attachment_upload(request, pk):
    task = services.get_task(request.user, pk)
    try:
        created = services.attach_files(actor=request.user, task=task, files=request.FILES.getlist("arquivos"))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, f"{len(created)} arquivo(s) anexado(s).")
    return redirect(f"{task.get_absolute_url()}#anexos")


def _attachment_for(request, pk) -> TaskAttachment:
    attachment = get_object_or_404(TaskAttachment.objects.select_related("task"), pk=pk)
    services.get_task(request.user, attachment.task_id)  # 404 se o usuário não pode ver a tarefa
    return attachment


@require_GET
@require_capability(Capability.TASKS_OWN)
def attachment_download(request, pk):
    attachment = _attachment_for(request, pk)
    try:
        handle = attachment.file.open("rb")
    except FileNotFoundError as exc:
        raise Http404("Arquivo não encontrado no armazenamento.") from exc
    inline = attachment.is_image and request.GET.get("baixar") != "1"
    content_type = mimetypes.guess_type(attachment.original_name)[0] if attachment.is_image else None
    response = FileResponse(
        handle,
        as_attachment=not inline,
        filename=attachment.original_name,
        content_type=content_type or "application/octet-stream",
    )
    response["Cache-Control"] = "private, max-age=3600"
    response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
    return response


@require_POST
@require_capability(Capability.TASKS_OWN)
def attachment_delete(request, pk):
    attachment = _attachment_for(request, pk)
    task = attachment.task
    services.remove_attachment(actor=request.user, attachment=attachment)
    messages.success(request, "Anexo removido.")
    return redirect(f"{task.get_absolute_url()}#anexos")
