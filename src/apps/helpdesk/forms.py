from django import forms

from apps.organization.models import Recipient, Sector

from .models import TicketCategory, TicketPriority


class TicketForm(forms.Form):
    title = forms.CharField(
        label="Assunto",
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "Ex.: Impressora da recepção não imprime", "autofocus": True}),
    )
    description = forms.CharField(
        label="Descrição",
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 4, "placeholder": "O que está acontecendo, desde quando, mensagens de erro…"}
        ),
    )
    category = forms.ChoiceField(label="Categoria", choices=TicketCategory.choices, initial=TicketCategory.OTHER)
    priority = forms.TypedChoiceField(
        label="Prioridade", choices=TicketPriority.choices, coerce=int, initial=TicketPriority.NORMAL
    )
    requester = forms.ModelChoiceField(
        label="Solicitante",
        queryset=Recipient.objects.filter(active=True).select_related("sector"),
        required=False,
        empty_label="— não informado —",
    )
    requester_contact = forms.CharField(
        label="Contato",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Ramal, celular ou e-mail"}),
    )
    sector = forms.ModelChoiceField(
        label="Setor",
        queryset=Sector.objects.filter(active=True),
        required=False,
        empty_label="— o do solicitante ou do equipamento —",
    )
    equipment_code = forms.CharField(
        label="Equipamento",
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Patrimônio, nº de série ou leia a etiqueta"}),
    )
    assignee = forms.TypedChoiceField(label="Responsável", required=False, coerce=int, empty_value=None)

    def __init__(self, *args, technicians=(), with_assignee=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["requester"].label_from_instance = lambda r: f"{r.full_name} — {r.sector.acronym or r.sector.name}"
        if with_assignee:
            self.fields["assignee"].choices = [("", "— sem responsável —"), *[(u.pk, u.full_name) for u in technicians]]
        else:
            del self.fields["assignee"]

    def clean(self):
        from apps.catalog.services import find_equipment_by_code

        data = super().clean()
        code = (data.get("equipment_code") or "").strip()
        data["equipment"] = None
        if code:
            found = list(find_equipment_by_code(code)[:2])
            if not found:
                self.add_error("equipment_code", "Nenhum equipamento com este código.")
            elif len(found) > 1:
                self.add_error("equipment_code", "Mais de um equipamento com este código; use o nº de série.")
            else:
                data["equipment"] = found[0]
        if not data.get("sector"):
            if data.get("requester"):
                data["sector"] = data["requester"].sector
            elif data.get("equipment") and data["equipment"].current_sector_id:
                data["sector"] = data["equipment"].current_sector
            elif not self.errors:
                self.add_error("sector", "Informe o setor, o solicitante ou um equipamento que esteja em um setor.")
        return data
