"""Histórico dos chamados imutável: o banco rejeita UPDATE e DELETE (função criada em audit/0002)."""

from django.db import migrations

T = "helpdesk_ticketevent"

CREATE = (
    f"CREATE TRIGGER {T}_no_update BEFORE UPDATE ON {T} FOR EACH ROW EXECUTE FUNCTION patrimonio_forbid_change();\n"
    f"CREATE TRIGGER {T}_no_delete BEFORE DELETE ON {T} FOR EACH ROW EXECUTE FUNCTION patrimonio_forbid_change();"
)
DROP = f"DROP TRIGGER IF EXISTS {T}_no_update ON {T};\nDROP TRIGGER IF EXISTS {T}_no_delete ON {T};"


class Migration(migrations.Migration):
    dependencies = [
        ("helpdesk", "0001_initial"),
        ("audit", "0002_auditlog_append_only"),
    ]

    operations = [migrations.RunSQL(CREATE, DROP)]
