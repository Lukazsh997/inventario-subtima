"""Caixa de tarefas: isolamento entre usuários, visão do coordenador, edição inline, anexos e histórico."""

import io
from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.http import Http404
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.tasks import services
from apps.tasks.models import Task, TaskAttachment, TaskStatus, TaskUpdate

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def test_every_role_has_own_box_admin_sees_all(admin_user, tech_user, viewer_user):
    mine = services.create_task(actor=tech_user, title="Trocar no-break da sala 2")
    other = services.create_task(actor=viewer_user, title="Conferir inventário")
    assert mine.owner == tech_user and mine.updates.get().kind == "criada"
    assert list(services.visible_tasks(tech_user)) == [mine]
    assert list(services.visible_tasks(viewer_user)) == [other]
    assert set(services.visible_tasks(admin_user)) == {mine, other}
    with pytest.raises(Http404):
        services.get_task(tech_user, other.pk)
    assert AuditLog.objects.filter(entity="tasks.task", action="create").count() == 2


def test_only_coordinator_assigns_to_others(admin_user, tech_user, viewer_user):
    with pytest.raises(PermissionDenied):
        services.create_task(actor=tech_user, title="X", owner=viewer_user)
    task = services.create_task(actor=admin_user, title="Levantar licenças", owner=tech_user)
    assert task.owner == tech_user and task.created_by == admin_user
    assert "para" in task.updates.get().text
    with pytest.raises(PermissionDenied):
        services.update_task(actor=viewer_user, task=task, data={"status": TaskStatus.DONE})
    services.update_task(actor=admin_user, task=task, data={"owner": viewer_user})
    task.refresh_from_db()
    assert task.owner == viewer_user


def test_update_logs_changes_and_completion(tech_user):
    task = services.create_task(actor=tech_user, title="Relatório mensal")
    due = timezone.localdate() + timedelta(days=3)
    services.update_task(actor=tech_user, task=task, data={"status": TaskStatus.DONE, "due_date": due, "priority": 4})
    task.refresh_from_db()
    assert task.completed_at is not None
    text = task.updates.filter(kind="alteracao").get().text
    assert (
        "Status: A fazer → Concluído" in text
        and "Prioridade: Média → Crítica" in text
        and due.strftime("%d/%m/%Y") in text
    )
    services.update_task(actor=tech_user, task=task, data={"status": TaskStatus.WORKING})
    task.refresh_from_db()
    assert task.completed_at is None
    services.update_task(actor=tech_user, task=task, data={"status": TaskStatus.WORKING})  # sem mudança, sem registro
    assert task.updates.filter(kind="alteracao").count() == 2
    with pytest.raises(ValidationError):
        services.update_task(actor=tech_user, task=task, data={"title": "  "})


def test_deadline_states(tech_user):
    today = timezone.localdate()
    cases = {
        today - timedelta(days=1): "atrasada",
        today: "hoje",
        today + timedelta(days=5): "semana",
        today + timedelta(days=30): "futura",
        None: "sem_prazo",
    }
    for due, state in cases.items():
        assert services.create_task(actor=tech_user, title="t", due_date=due).deadline_state == state


def test_attachments_rules(tech_user, viewer_user):
    task = services.create_task(actor=tech_user, title="Vistoria")
    photo = SimpleUploadedFile("foto.png", PNG, "image/png")
    doc = SimpleUploadedFile("ofício.pdf", b"%PDF-1.4 teste", "application/pdf")
    created = services.attach_files(actor=tech_user, task=task, files=[photo, doc])
    assert [a.is_image for a in created] == [True, False]
    assert task.updates.filter(kind="arquivo").exists()
    with pytest.raises(ValidationError, match="não permitido"):
        services.attach_files(
            actor=tech_user, task=task, files=[SimpleUploadedFile("x.exe", b"MZ", "application/octet-stream")]
        )
    with pytest.raises(ValidationError, match="não é uma imagem"):
        services.attach_files(
            actor=tech_user, task=task, files=[SimpleUploadedFile("falsa.jpg", b"<html>", "image/jpeg")]
        )
    with pytest.raises(ValidationError, match="não permitido"):  # nada é gravado se um arquivo falha
        services.attach_files(
            actor=tech_user,
            task=task,
            files=[SimpleUploadedFile("ok.txt", b"a"), SimpleUploadedFile("a.svg", b"<svg/>")],
        )
    assert TaskAttachment.objects.count() == 2
    with pytest.raises(PermissionDenied):
        services.attach_files(actor=viewer_user, task=task, files=[SimpleUploadedFile("a.txt", b"a")])


@pytest.mark.django_db(transaction=True)
def test_attachment_delete_removes_file_and_history_is_append_only(tech_user, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media2"
    task = services.create_task(actor=tech_user, title="Foto do rack")
    attachment = services.attach_files(actor=tech_user, task=task, files=[SimpleUploadedFile("r.png", PNG)])[0]
    path = attachment.file.path
    services.remove_attachment(actor=tech_user, attachment=attachment)
    assert not TaskAttachment.objects.exists()
    import os

    assert not os.path.exists(path)
    update = TaskUpdate.objects.filter(task=task).first()
    with pytest.raises(DatabaseError), transaction.atomic():
        TaskUpdate.objects.filter(pk=update.pk).update(text="x")
    with pytest.raises(DatabaseError), transaction.atomic():
        TaskUpdate.objects.filter(pk=update.pk).delete()


def test_pages_render_for_owner(tech_user, client_for):
    task = services.create_task(
        actor=tech_user, title="Planilha de toners", topic="Inventário", due_date=timezone.localdate()
    )
    client = client_for(tech_user)
    html = client.get(reverse("tasks:list")).content.decode()
    assert "Planilha de toners" in html and "Para hoje" in html and "Minhas tarefas" in html
    for grouping in ("status", "projeto", "responsavel"):
        assert client.get(reverse("tasks:list") + f"?agrupar={grouping}").status_code == 200
    assert "Planilha de toners" in client.get(reverse("tasks:board")).content.decode()
    assert "Planilha de toners" in client.get(reverse("tasks:detail", args=[task.pk])).content.decode()
    assert client.get(reverse("tasks:team")).status_code == 403
    assert "1 tarefas atrasadas ou para hoje" in html


def test_inline_field_endpoint(tech_user, client_for):
    task = services.create_task(actor=tech_user, title="Atualizar firmware")
    client = client_for(tech_user)
    url = reverse("tasks:field", args=[task.pk])
    ok = client.post(
        url, {"field": "status", "value": "parado", "agrupar": "status"}, HTTP_ACCEPT="application/json"
    ).json()
    assert ok["ok"] and ok["group"] == "parado" and "st-parado" in ok["row"]
    assert client.post(url, {"field": "priority", "value": "9"}).status_code == 400
    assert client.post(url, {"field": "due_date", "value": "2027-01-15"}).json()["ok"]
    assert client.post(url, {"field": "owner", "value": str(tech_user.pk)}).json()["ok"]
    assert client.post(url, {"field": "created_by", "value": "1"}).status_code == 400
    task.refresh_from_db()
    assert task.status == "parado" and str(task.due_date) == "2027-01-15"
    move = client.post(reverse("tasks:move", args=[task.pk]), {"status": "concluido"}, HTTP_ACCEPT="application/json")
    assert move.json()["status"] == "concluido"


def test_quick_add_and_full_form(admin_user, tech_user, client_for):
    client = client_for(tech_user)
    client.post(
        reverse("tasks:create"),
        {"rapida": "1", "title": "Ligar para fornecedor", "due_date": str(timezone.localdate())},
    )
    assert Task.objects.get(title="Ligar para fornecedor").owner == tech_user
    response = client.post(
        reverse("tasks:create"),
        {
            "title": "Pregão",
            "owner": str(tech_user.pk),
            "status": "a_fazer",
            "priority": "3",
            "topic": "Compras",
            "description": "Proc. 123",
        },
    )
    assert response.status_code == 302 and Task.objects.get(title="Pregão").topic == "Compras"
    # Técnico não consegue criar para outra pessoa nem pela adição rápida.
    client.post(reverse("tasks:create"), {"rapida": "1", "title": "Intrusa", "owner": str(admin_user.pk)})
    assert not Task.objects.filter(title="Intrusa").exists()


def test_other_users_tasks_and_files_are_hidden(tech_user, viewer_user, client_for):
    task = services.create_task(actor=tech_user, title="Particular")
    attachment = services.attach_files(actor=tech_user, task=task, files=[SimpleUploadedFile("a.png", PNG)])[0]
    client = client_for(viewer_user)
    assert client.get(reverse("tasks:detail", args=[task.pk])).status_code == 404
    assert client.get(reverse("tasks:download", args=[attachment.pk])).status_code == 404
    assert (
        client.post(reverse("tasks:field", args=[task.pk]), {"field": "status", "value": "concluido"}).status_code
        == 404
    )
    assert client.post(reverse("tasks:attachment_delete", args=[attachment.pk])).status_code == 404
    assert "Particular" not in client.get(reverse("tasks:list") + "?usuario=todos").content.decode()


def test_coordinator_team_view_and_downloads(admin_user, tech_user, client_for):
    yesterday = timezone.localdate() - timedelta(days=1)
    task = services.create_task(actor=tech_user, title="Atrasada", due_date=yesterday)
    attachment = services.attach_files(actor=tech_user, task=task, files=[SimpleUploadedFile("f.png", PNG)])[0]
    client = client_for(admin_user)
    html = client.get(reverse("tasks:team")).content.decode()
    assert tech_user.full_name in html
    assert "Atrasada" in client.get(reverse("tasks:list") + f"?usuario={tech_user.pk}").content.decode()
    assert "Atrasada" in client.get(reverse("tasks:list") + "?usuario=todos").content.decode()
    image = client.get(reverse("tasks:download", args=[attachment.pk]))
    assert (
        image.status_code == 200 and image["Content-Type"] == "image/png" and "inline" in image["Content-Disposition"]
    )
    assert b"".join(image.streaming_content) == PNG
    forced = client.get(reverse("tasks:download", args=[attachment.pk]) + "?baixar=1")
    assert "attachment" in forced["Content-Disposition"]


def test_upload_view_and_archive(tech_user, client_for):
    task = services.create_task(actor=tech_user, title="Laudo")
    client = client_for(tech_user)
    client.post(
        reverse("tasks:upload", args=[task.pk]),
        {
            "arquivos": [
                io.BytesIO(b"%PDF-1.4"),
            ]
        },
    )
    pdf = SimpleUploadedFile("laudo.pdf", b"%PDF-1.4 x", "application/pdf")
    client.post(reverse("tasks:upload", args=[task.pk]), {"arquivos": [pdf]})
    assert task.attachments.get().original_name == "laudo.pdf"
    client.post(reverse("tasks:archive", args=[task.pk]), {"arquivar": "1"})
    task.refresh_from_db()
    assert task.archived
    assert "Laudo" not in client.get(reverse("tasks:list")).content.decode()
    assert "Laudo" in client.get(reverse("tasks:list") + "?arquivadas=1").content.decode()
    client.post(reverse("tasks:comment", args=[task.pk]), {"texto": "Enviado ao setor"})
    assert task.updates.filter(kind="comentario", text="Enviado ao setor").exists()
