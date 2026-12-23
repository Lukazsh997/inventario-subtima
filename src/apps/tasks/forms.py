from django import forms

from .models import TaskPriority, TaskStatus


class TaskForm(forms.Form):
    title = forms.CharField(label="Tarefa", max_length=200)
    owner = forms.TypedChoiceField(label="Responsável", coerce=int)
    status = forms.ChoiceField(label="Status", choices=TaskStatus.choices, initial=TaskStatus.TODO)
    priority = forms.TypedChoiceField(label="Prioridade", choices=TaskPriority.choices, coerce=int, initial=2)
    due_date = forms.DateField(
        label="Prazo", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    topic = forms.CharField(
        label="Projeto / assunto",
        max_length=80,
        required=False,
        widget=forms.TextInput(
            attrs={"list": "topic-options", "placeholder": "Ex.: Inventário 2027, Licitação impressoras"}
        ),
    )
    description = forms.CharField(
        label="Informações",
        required=False,
        widget=forms.Textarea(attrs={"rows": 5, "placeholder": "Detalhes, contatos, números de processo, links…"}),
    )

    def __init__(self, *args, users=(), **kwargs):
        super().__init__(*args, **kwargs)
        users = list(users)
        self.users = {u.pk: u for u in users}
        self.fields["owner"].choices = [(u.pk, u.full_name or u.username) for u in users]
        if len(users) <= 1:
            self.fields["owner"].widget = forms.HiddenInput()

    def clean_owner(self):
        return self.users[self.cleaned_data["owner"]]
