"""Loading an export into Snowflake (apps.telemetry.export writes the files).

Configured by environment variables only (build spec: secrets in the environment): SNOWFLAKE_ACCOUNT,
SNOWFLAKE_USER, SNOWFLAKE_PASSWORD, SNOWFLAKE_WAREHOUSE, SNOWFLAKE_DATABASE, SNOWFLAKE_SCHEMA and optionally
SNOWFLAKE_ROLE. Without an account nothing is loaded and the export says so (Export.Status.EXPORTED).

For each table: create it if it is not there (each Django field typed as Snowflake types it, JSON as VARIANT,
plus export_date), PUT the file on the stage, then in one transaction delete that export_date's rows and COPY
the file in. Loading the same day again therefore replaces it. The connector is imported only here, so
nothing else depends on it."""
from django.conf import settings

from .export import TABLES, columns

STAGE = 'fms_export'
TYPES = {
    'AutoField': 'NUMBER', 'BigAutoField': 'NUMBER', 'IntegerField': 'NUMBER', 'BigIntegerField': 'NUMBER',
    'PositiveIntegerField': 'NUMBER', 'PositiveSmallIntegerField': 'NUMBER', 'SmallIntegerField': 'NUMBER',
    'ForeignKey': 'NUMBER', 'OneToOneField': 'NUMBER', 'FloatField': 'FLOAT', 'DecimalField': 'NUMBER(38, 6)',
    'BooleanField': 'BOOLEAN', 'DateField': 'DATE', 'DateTimeField': 'TIMESTAMP_TZ', 'JSONField': 'VARIANT',
}


def configured():
    return bool(settings.SNOWFLAKE_ACCOUNT and settings.SNOWFLAKE_USER)


def connect():
    import snowflake.connector
    return snowflake.connector.connect(
        account=settings.SNOWFLAKE_ACCOUNT, user=settings.SNOWFLAKE_USER, password=settings.SNOWFLAKE_PASSWORD,
        warehouse=settings.SNOWFLAKE_WAREHOUSE, database=settings.SNOWFLAKE_DATABASE,
        schema=settings.SNOWFLAKE_SCHEMA, role=settings.SNOWFLAKE_ROLE or None)


def statements(folder, day, files):
    """The SQL that loads one export, in order: [(sql, params)]. Kept apart from connecting so it can be read
    and tested without Snowflake."""
    models = {table: model for table, model, _ in TABLES}
    out = [(f'CREATE STAGE IF NOT EXISTS {STAGE}', None)]
    for f in files:
        table, cols = f['table'], columns(models[f['table']])
        typed = ', '.join(['export_date DATE'] + [f'{name} {TYPES.get(kind, "VARCHAR")}' for name, kind in cols])
        picks = ', '.join(['$1'] + [f'PARSE_JSON(${i})' if kind == 'JSONField' else f'${i}'
                                    for i, (_, kind) in enumerate(cols, start=2)])
        names = ', '.join(['export_date'] + [name for name, _ in cols])
        path = (folder / f['file']).as_posix()
        location = f'@{STAGE}/{day.isoformat()}'
        out += [
            (f'CREATE TABLE IF NOT EXISTS {table} ({typed})', None),
            (f"PUT 'file://{path}' {location} AUTO_COMPRESS=FALSE OVERWRITE=TRUE", None),
            ('BEGIN', None),
            (f'DELETE FROM {table} WHERE export_date = %s', (day.isoformat(),)),
            (f"COPY INTO {table} ({names}) FROM (SELECT {picks} FROM {location}/{f['file']}) "
             "FILE_FORMAT = (TYPE = CSV COMPRESSION = GZIP SKIP_HEADER = 1 FIELD_OPTIONALLY_ENCLOSED_BY = '\"' "
             "EMPTY_FIELD_AS_NULL = TRUE) ON_ERROR = ABORT_STATEMENT", None),
            ('COMMIT', None),
        ]
    return out


def load(folder, day, files, connection=None):
    """Runs statements() on a connection (a new one unless given). Any error rolls back the table being loaded
    and is raised, for the Export row to keep."""
    conn = connection or connect()
    try:
        cursor = conn.cursor()
        try:
            for sql, params in statements(folder, day, files):
                cursor.execute(sql, params) if params else cursor.execute(sql)
        except Exception:
            cursor.execute('ROLLBACK')
            raise
    finally:
        if connection is None:
            conn.close()
