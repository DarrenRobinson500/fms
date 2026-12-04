"""mission_status_log is append-only (build spec section 5): the model refuses changes, and so does Postgres."""
from django.db import migrations

SQL = """
CREATE FUNCTION mission_status_log_refuse_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'mission_status_log is append-only: % refused', TG_OP;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER mission_status_log_append_only BEFORE UPDATE OR DELETE ON mission_status_log
    FOR EACH ROW EXECUTE FUNCTION mission_status_log_refuse_change();
"""

REVERSE = """
DROP TRIGGER mission_status_log_append_only ON mission_status_log;
DROP FUNCTION mission_status_log_refuse_change();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('mission', '0001_initial'),
    ]

    operations = [migrations.RunSQL(SQL, REVERSE)]
