"""FMS-MAP-01: a published map version never changes. The models refuse it; these triggers refuse it from
anywhere else too (a shell, a script, raw SQL), as core_audit_log's do.

- map_version: a published row cannot be updated or deleted (publishing updates a draft row, so is allowed).
- map_node, map_edge, map_zone, map_version_editors: no row of a published version can be added, changed or
  removed.
- map_current: may only point at a published version of its own floor."""
from django.db import migrations

SQL = """
CREATE FUNCTION map_version_refuse_change() RETURNS trigger AS $$
BEGIN
    IF OLD.status = 'published' THEN
        RAISE EXCEPTION 'map_version % is published and cannot change', OLD.id;
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER map_version_published_never_changes
    BEFORE UPDATE OR DELETE ON map_version
    FOR EACH ROW EXECUTE FUNCTION map_version_refuse_change();

CREATE FUNCTION map_part_refuse_change() RETURNS trigger AS $$
DECLARE
    vid bigint;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        vid := COALESCE(to_jsonb(OLD)->>'version_id', to_jsonb(OLD)->>'mapversion_id')::bigint;
        IF EXISTS (SELECT 1 FROM map_version WHERE id = vid AND status = 'published') THEN
            RAISE EXCEPTION '% row of published map_version % cannot change', TG_TABLE_NAME, vid;
        END IF;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        vid := COALESCE(to_jsonb(NEW)->>'version_id', to_jsonb(NEW)->>'mapversion_id')::bigint;
        IF EXISTS (SELECT 1 FROM map_version WHERE id = vid AND status = 'published') THEN
            RAISE EXCEPTION '% row of published map_version % cannot change', TG_TABLE_NAME, vid;
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER map_node_published_never_changes BEFORE INSERT OR UPDATE OR DELETE ON map_node
    FOR EACH ROW EXECUTE FUNCTION map_part_refuse_change();
CREATE TRIGGER map_edge_published_never_changes BEFORE INSERT OR UPDATE OR DELETE ON map_edge
    FOR EACH ROW EXECUTE FUNCTION map_part_refuse_change();
CREATE TRIGGER map_zone_published_never_changes BEFORE INSERT OR UPDATE OR DELETE ON map_zone
    FOR EACH ROW EXECUTE FUNCTION map_part_refuse_change();
CREATE TRIGGER map_version_editors_published_never_change BEFORE INSERT OR UPDATE OR DELETE ON map_version_editors
    FOR EACH ROW EXECUTE FUNCTION map_part_refuse_change();

CREATE FUNCTION map_current_must_be_published() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM map_version
                   WHERE id = NEW.version_id AND status = 'published' AND floor_id = NEW.floor_id) THEN
        RAISE EXCEPTION 'map_current must point at a published version of floor %', NEW.floor_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER map_current_points_at_published BEFORE INSERT OR UPDATE ON map_current
    FOR EACH ROW EXECUTE FUNCTION map_current_must_be_published();
"""

REVERSE = """
DROP TRIGGER map_current_points_at_published ON map_current;
DROP FUNCTION map_current_must_be_published();
DROP TRIGGER map_version_editors_published_never_change ON map_version_editors;
DROP TRIGGER map_zone_published_never_changes ON map_zone;
DROP TRIGGER map_edge_published_never_changes ON map_edge;
DROP TRIGGER map_node_published_never_changes ON map_node;
DROP FUNCTION map_part_refuse_change();
DROP TRIGGER map_version_published_never_changes ON map_version;
DROP FUNCTION map_version_refuse_change();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('map', '0001_versions_graph_zones'),
    ]

    operations = [migrations.RunSQL(SQL, REVERSE)]
