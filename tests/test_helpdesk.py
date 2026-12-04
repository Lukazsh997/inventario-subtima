"""Chamados: regras do serviço, histórico imutável, permissões e telas do quadro Kanban."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.urls import reverse

from apps.audit.models import AuditLog
from apps.helpdesk import services
from apps.helpdesk.models import Ticket, TicketEvent, TicketStatus

from . import factories as f


@pytest.fixture
def org(db):
    sector = f.sector("Secretaria Municipal de Saúde", acronym="SMS")
    person = f.recipient(sector, "João Lima", registration="555")
    return sector, person


def _open(actor, sector, **extra):
    data = {
        "title": "Impressora não imprime",
        "description": "Papel atolado",
        "category": "impressora",
        "priority": 2,
        "sector": sector,
        "requester": None,
        "requester_contact": "",
        "equipment": None,
        **extra,
    }
    return services.open_ticket(actor=actor, data=data)


def test_open_numbers_and_records_history(org, tech_user):
    sector, person = org
    t1 = _open(tech_user, sector, requester=person)
    t2 = _open(tech_user, sector)
    assert t1.number.startswith("CH-") and t1.number != t2.number
    assert t1.status == TicketStatus.NEW and t1.opened_by == tech_user
    assert t1.events.get().kind == "criado"
    assert AuditLog.objects.filter(entity="helpdesk.ticket", entity_id=str(t1.pk), action="create").exists()


def test_requester_must_belong_to_sector(org, tech_user):
    _, person = org
    other = f.sector("Secretaria de Obras", acronym="SMO")
    with pytest.raises(ValidationError, match="outro setor"):
        _open(tech_user, other, requester=person)


def test_status_flow_rules(org, tech_user):
    sector, _ = org
    t = _open(tech_user, sector)
    t = services.change_status(actor=tech_user, ticket=t, status=TicketStatus.IN_PROGRESS)
    assert t.assignee == tech_user and t.started_at is not None  # quem pega vira responsável
    with pytest.raises(ValidationError, match="aguardando"):
        services.change_status(actor=tech_user, ticket=t, status=TicketStatus.WAITING)
    t = services.change_status(actor=tech_user, ticket=t, status=TicketStatus.WAITING, note="Peça do fornecedor")
    assert t.waiting_reason == "Peça do fornecedor"
    with pytest.raises(ValidationError, match="solução"):
        services.change_status(actor=tech_user, ticket=t, status=TicketStatus.RESOLVED)
    t = services.change_status(actor=tech_user, ticket=t, status=TicketStatus.RESOLVED, note="Trocado o fusor")
    assert t.resolution == "Trocado o fusor" and t.resolved_at and t.waiting_reason == ""
    t = services.change_status(actor=tech_user, ticket=t, status=TicketStatus.IN_PROGRESS)  # reabrir
    assert t.resolved_at is None
    with pytest.raises(ValidationError, match="cancelamento"):
        services.change_status(actor=tech_user, ticket=t, status=TicketStatus.CANCELED)
    with pytest.raises(ValidationError):
        services.change_status(actor=tech_user, ticket=t, status="inexistente")
    moves = list(t.events.filter(kind="situacao").values_list("from_status", "to_status"))
    assert moves == [
        ("novo", "atendimento"),
        ("atendimento", "aguardando"),
        ("aguardando", "resolvido"),
        ("resolvido", "atendimento"),
    ]


def test_assign_only_to_technical_users(org, tech_user, viewer_user, admin_user):
    sector, _ = org
    t = _open(tech_user, sector)
    services.assign(actor=tech_user, ticket=t, assignee=admin_user)
    t.refresh_from_db()
    assert t.assignee == admin_user
    with pytest.raises(ValidationError, match="equipe técnica"):
        services.assign(actor=tech_user, ticket=t, assignee=viewer_user)
    services.assign(actor=tech_user, ticket=t, assignee=None)
    t.refresh_from_db()
    assert t.assignee is None


def test_update_logs_only_real_changes(org, tech_user):
    sector, _ = org
    t = _open(tech_user, sector)
    data = {k: getattr(t, k) for k in services.EDIT_FIELDS}
    services.update_ticket(actor=tech_user, ticket=t, data=data)
    assert not t.events.filter(kind="edicao").exists()
    services.update_ticket(actor=tech_user, ticket=t, data={**data, "priority": 4})
    assert t.events.get(kind="edicao").text == "Alterado: prioridade."


def test_viewer_cannot_operate(org, tech_user, viewer_user):
    sector, _ = org
    t = _open(tech_user, sector)
    with pytest.raises(PermissionDenied):
        _open(viewer_user, sector)
    with pytest.raises(PermissionDenied):
        services.change_status(actor=viewer_user, ticket=t, status=TicketStatus.IN_PROGRESS)
    with pytest.raises(PermissionDenied):
        services.comment(actor=viewer_user, ticket=t, text="oi")


@pytest.mark.django_db(transaction=True)
def test_history_is_append_only(tech_user):
    sector = f.sector("Gabinete", acronym="GAB")
    t = _open(tech_user, sector)
    event = t.events.get()
    with pytest.raises(DatabaseError), transaction.atomic():
        TicketEvent.objects.filter(pk=event.pk).update(text="alterado")
    with pytest.raises(DatabaseError), transaction.atomic():
        TicketEvent.objects.filter(pk=event.pk).delete()


def test_board_and_pages_render(org, tech_user, client_for):
    sector, person = org
    equipment = f.equipment(tech_user, serial_number="SN-777")
    t = _open(tech_user, sector, requester=person, equipment=equipment)
    waiting = _open(tech_user, sector, title="Sem internet")
    services.change_status(actor=tech_user, ticket=waiting, status="aguardando", note="Operadora")
    client = client_for(tech_user)
    html = client.get(reverse("helpdesk:board")).content.decode()
    assert t.number in html and "Operadora" in html and 'draggable="true"' in html
    assert client.get(reverse("helpdesk:board") + "?responsavel=meus&prioridade=2&q=impressora").status_code == 200
    assert client.get(reverse("helpdesk:list") + "?situacao=abertos").status_code == 200
    assert "Papel atolado" in client.get(reverse("helpdesk:detail", args=[t.pk])).content.decode()
    assert t.number in client.get(reverse("catalog:equipment_detail", args=[equipment.pk])).content.decode()


def test_create_via_form_with_scanned_equipment(org, tech_user, client_for):
    sector, _ = org
    equipment = f.equipment(tech_user, serial_number="SN-900")
    client = client_for(tech_user)
    response = client.post(
        reverse("helpdesk:create"),
        {
            "title": "PC não liga",
            "category": "hardware",
            "priority": "3",
            "equipment_code": "sn-900",
            "sector": sector.pk,
            "assignee": str(tech_user.pk),
        },
    )
    assert response.status_code == 302
    t = Ticket.objects.get(title="PC não liga")
    assert t.equipment == equipment and t.assignee == tech_user and t.priority == 3
    bad = client.post(
        reverse("helpdesk:create"), {"title": "X", "category": "outro", "priority": "2", "equipment_code": "nada"}
    )
    assert "Nenhum equipamento" in bad.content.decode()


def test_sector_comes_from_requester(org, tech_user, client_for):
    sector, person = org
    client_for(tech_user).post(
        reverse("helpdesk:create"),
        {
            "title": "Senha do e-mail",
            "category": "acesso",
            "priority": "2",
            "requester": person.pk,
        },
    )
    assert Ticket.objects.get(title="Senha do e-mail").sector == sector


def test_move_endpoint_json_and_errors(org, tech_user, client_for):
    sector, _ = org
    t = _open(tech_user, sector)
    client = client_for(tech_user)
    url = reverse("helpdesk:move", args=[t.pk])
    ok = client.post(url, {"status": "atendimento"}, HTTP_ACCEPT="application/json")
    assert ok.json() == {
        "ok": True,
        "status": "atendimento",
        "label": "Em atendimento",
        "assignee": tech_user.full_name,
    }
    error = client.post(url, {"status": "resolvido"}, HTTP_ACCEPT="application/json")
    assert error.status_code == 400 and "solução" in error.json()["error"]
    assert client.post(url, {"status": "resolvido", "nota": "ok"}).status_code == 302


def test_viewer_sees_board_without_actions(org, tech_user, viewer_user, client_for):
    sector, _ = org
    t = _open(tech_user, sector)
    client = client_for(viewer_user)
    html = client.get(reverse("helpdesk:board")).content.decode()
    assert t.number in html and 'draggable="true"' not in html and "Novo chamado" not in html
    assert client.get(reverse("helpdesk:create")).status_code == 403
    assert client.post(reverse("helpdesk:move", args=[t.pk]), {"status": "atendimento"}).status_code == 403


def test_new_ticket_badge_in_menu(org, tech_user, client_for):
    sector, _ = org
    _open(tech_user, sector)
    html = client_for(tech_user).get(reverse("helpdesk:list")).content.decode()
    assert "1 chamados novos" in html
