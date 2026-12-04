"""robot_event is append-only (build spec section 5): the model refuses changes, and so does Postgres."""
from django.db import migrations

SQL = """
CREATE FUNCTION robot_event_refuse_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'robot_event is append-only: % refused', TG_OP;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER robot_event_append_only BEFORE UPDATE OR DELETE ON robot_event
    FOR EACH ROW EXECUTE FUNCTION robot_event_refuse_change();
"""

REVERSE = """
DROP TRIGGER robot_event_append_only ON robot_event;
DROP FUNCTION robot_event_refuse_change();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('robot', '0002_robots_and_events'),
    ]

    operations = [migrations.RunSQL(SQL, REVERSE)]
