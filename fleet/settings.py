"""Settings for the FMS. Every value can be set from the environment or .env (python-decouple), as in blue;
.env.example lists them. Defaults suit development."""
import sys
from pathlib import Path
from urllib.parse import quote_plus as _qp

from celery.schedules import crontab
from decouple import config

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('SECRET_KEY', default='django-insecure-change-me-in-production')
DEBUG = config('DEBUG', default=True, cast=bool)
ALLOWED_HOSTS = config(
    'ALLOWED_HOSTS',
    default='localhost,127.0.0.1',
    cast=lambda v: [s.strip() for s in v.split(',')],
)

# development | simulation | site
ENVIRONMENT = config('ENVIRONMENT', default='development')

INSTALLED_APPS = [
    # First, so runserver serves ASGI (HTTP and, from S7, WebSockets) in development.
    'daphne',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework.authtoken',
    'corsheaders',
    'channels',
    'apps.core',
    'apps.site',
    'apps.robot',
    'apps.map',
    'apps.bridge',
    'apps.fleetcore',
    'apps.mission',
    'apps.traffic',
    'apps.fleet',
    'apps.sim',
    'apps.telemetry',
    'apps.docs',
    'apps.customer',
    'apps.orders',
    'django_celery_beat',
    'django_celery_results',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'fleet.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'fleet.wsgi.application'
ASGI_APPLICATION = 'fleet.asgi.application'

# Postgres only. Unlike blue there is no SQLite fallback: the FMS relies on Postgres advisory locks
# (one fleetcore writer) and JSONB (geometry), so development and tests use Postgres as the site does.
_db_url = config('DATABASE_URL', default='')
if _db_url:
    import dj_database_url  # noqa: E402 (only needed here)
    DATABASES = {'default': dj_database_url.parse(_db_url, conn_max_age=600)}
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': config('DB_NAME', default='fleet'),
            'USER': config('DB_USER', default='postgres'),
            'PASSWORD': config('DB_PASSWORD', default='postgres'),
            'HOST': config('DB_HOST', default='localhost'),
            'PORT': config('DB_PORT', default='5434'),
        }
    }
# Notice a database server gone silent within seconds, not the operating system's minutes or hours: on site the
# active server can fail mid-query, and the processes must then reconnect to the virtual address (FMS-NFR-06).
DB_LIVENESS_OPTIONS = {'keepalives': 1, 'keepalives_idle': 5, 'keepalives_interval': 2, 'keepalives_count': 2,
                       'connect_timeout': 5, 'tcp_user_timeout': 10000}
DATABASES['default'].setdefault('OPTIONS', {}).update(DB_LIVENESS_OPTIONS)

# Celery: the SQLAlchemy transport against the same database Django uses, as blue. The broker URL is
# derived from DATABASES so the database is configured in one place.
_ddb = DATABASES['default']
CELERY_BROKER_URL = 'sqla+postgresql+psycopg://{u}:{p}@{h}:{port}/{n}'.format(
    u=_qp(_ddb.get('USER') or ''), p=_qp(_ddb.get('PASSWORD') or ''), h=_ddb.get('HOST') or 'localhost',
    port=_ddb.get('PORT') or '5432', n=_ddb.get('NAME') or '',
)
CELERY_RESULT_BACKEND = 'django-db'
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'
# Each entry says why it runs when it does (blue's convention). Times are the server's (TIME_ZONE).
CELERY_TIMEZONE = 'Australia/Sydney'
CELERY_BEAT_SCHEDULE = {
    # Just after midnight, so yesterday is complete; the map staleness KPIs are measured as the day ends.
    'telemetry-kpis-nightly': {'task': 'telemetry.kpis_nightly', 'schedule': crontab(hour=0, minute=15)},
    # After the KPIs, so the export carries yesterday's; well before the morning, when people read Snowflake.
    'telemetry-export-nightly': {'task': 'telemetry.export_nightly', 'schedule': crontab(hour=0, minute=45)},
}

if 'test' in sys.argv:
    # The test runner only redirects Django's connection to test_<name>; the broker would still enqueue
    # onto the development database, where a running worker would act on it. Keep tasks in memory.
    CELERY_BROKER_URL = 'memory://'
    # Real password hashing is slow by design and most tests create users.
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

# Parallel workers each get their own Redis database too (fleet/testrunner.py).
TEST_RUNNER = 'fleet.testrunner.Runner'

# Redis: live robot state, and the stream fleetcore sends outbound messages on (S3).
REDIS_URL = config('REDIS_URL', default='redis://localhost:6379/0')
if 'test' in sys.argv:
    # Tests flush their Redis database; never the one development runs on.
    REDIS_URL = config('TEST_REDIS_URL', default='redis://localhost:6379/15')

# Mosquitto: VDA 5050 to and from robots. Topics are <interface>/<major version>/<manufacturer>/<serial>/<topic>.
# TLS with a certificate per robot (FMS-SEC-02) is configured on site; development runs without.
MQTT_HOST = config('MQTT_HOST', default='localhost')
MQTT_PORT = config('MQTT_PORT', default=1883, cast=int)
MQTT_USERNAME = config('MQTT_USERNAME', default='')
MQTT_PASSWORD = config('MQTT_PASSWORD', default='')
MQTT_TLS_CA = config('MQTT_TLS_CA', default='')          # CA file; set to use TLS
MQTT_TLS_CERT = config('MQTT_TLS_CERT', default='')      # the FMS's own client certificate and key
MQTT_TLS_KEY = config('MQTT_TLS_KEY', default='')
VDA_INTERFACE = config('VDA_INTERFACE', default='uagv')
VDA_MAJOR_VERSION = 'v2'

# fleetcore (build spec section 8): a robot is offline once nothing valid has come from it for this long.
# Rule 3 says after 3 s; 2.5 s, checked ten times a second, keeps "offline within 3 s of losing its
# connection" true for a robot reporting at 2 Hz (FMS spec 14.1).
FLEET_OFFLINE_AFTER_S = config('FLEET_OFFLINE_AFTER_S', default=2.5, cast=float)
# 'wall' on site. 'shared' lets a simulator run faster than real time with the FMS following its clock
# (apps.core.clock); without a run it is wall time.
FLEET_CLOCK = config('FLEET_CLOCK', default='wall')
FLEET_HEARTBEAT_EVERY_S = 1.0   # fmsHeartbeat to each online robot; robots stop after a 3 s gap
# FMS-NRG-04: while missions wait, at most this fraction of the robots in service charge for opportunity at once.
FLEET_PEAK_CHARGING_FRACTION = config('FLEET_PEAK_CHARGING_FRACTION', default=0.5, cast=float)
# Map changes (S9, FMS spec 5). The private key that signs map packages: 32 bytes, base64 (apps.map.signing);
# in development one is derived from SECRET_KEY if this is empty.
FLEET_MAP_SIGNING_KEY = config('FLEET_MAP_SIGNING_KEY', default='')
# Classification thresholds, overriding apps.map.changes.DEFAULTS (FMS spec 5.2: site-configurable), and the
# longest an edge may go unobserved (FMS-MCH-05). One site per deployment, so these are the site's.
FLEET_MAP_CHANGES = {}
FLEET_MAP_MAX_UNOBSERVED_S = config('FLEET_MAP_MAX_UNOBSERVED_S', default=7 * 86400, cast=float)
FLEET_SNAPSHOT_EVERY_S = 10.0   # a state snapshot to robot_event, besides one on every change
FLEET_ADVISORY_LOCK_KEY = 5050  # one active fleetcore (rule 5)
# The lock's connection is ended by Postgres after this long without a word, so a hung active fleetcore
# gives the lock up and the standby takes over (FMS-NFR-06). The active one checks it every second.
FLEET_LOCK_IDLE_TIMEOUT_S = config('FLEET_LOCK_IDLE_TIMEOUT_S', default=5, cast=int)

AUTH_USER_MODEL = 'core.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# UTC in the database, Sydney time on screen.
LANGUAGE_CODE = 'en-au'
TIME_ZONE = 'Australia/Sydney'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage'},
}
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Snowflake (S10): where the nightly export is loaded. Without an account the export's files are written and
# nothing is loaded (apps.telemetry.snowflake). Secrets from the environment only.
SNOWFLAKE_ACCOUNT = config('SNOWFLAKE_ACCOUNT', default='')
SNOWFLAKE_USER = config('SNOWFLAKE_USER', default='')
SNOWFLAKE_PASSWORD = config('SNOWFLAKE_PASSWORD', default='')
SNOWFLAKE_WAREHOUSE = config('SNOWFLAKE_WAREHOUSE', default='')
SNOWFLAKE_DATABASE = config('SNOWFLAKE_DATABASE', default='')
SNOWFLAKE_SCHEMA = config('SNOWFLAKE_SCHEMA', default='')
SNOWFLAKE_ROLE = config('SNOWFLAKE_ROLE', default='')

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'apps.core.authentication.FleetTokenAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
}

CORS_ALLOWED_ORIGINS = config(
    'CORS_ALLOWED_ORIGINS',
    default='http://localhost:5277,http://localhost:5278,http://localhost:5279,http://localhost:5280',
    cast=lambda v: [s.strip() for s in v.split(',')],
)
CORS_ALLOW_CREDENTIALS = True

# Plain text to stdout, as blue. fleetcore and vdabridge lines carry robot= and mission= (apps.core.fleetlog).
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'plain': {'format': '%(asctime)s %(levelname)s %(name)s %(message)s'}},
    'handlers': {'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'}},
    'loggers': {'apps': {'handlers': ['console'], 'level': config('LOG_LEVEL', default='INFO'), 'propagate': False}},
}

if DEBUG and 'test' not in sys.argv:
    # Development only: errors, with their tracebacks, are kept in logs/errors-<command>.log as well as printed, so a
    # failed request can be looked into later. A file for each command: Windows cannot rotate one that another process
    # has open. Opened at the first error (delay).
    (BASE_DIR / 'logs').mkdir(exist_ok=True)
    _command = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1].isidentifier() else Path(sys.argv[0]).stem or 'python'
    LOGGING['handlers']['errors'] = {
        'class': 'logging.handlers.RotatingFileHandler', 'level': 'ERROR', 'formatter': 'plain', 'delay': True,
        'filename': BASE_DIR / 'logs' / f'errors-{_command}.log', 'maxBytes': 2_000_000, 'backupCount': 3,
        'encoding': 'utf-8'}
    LOGGING['loggers']['apps']['handlers'] = ['console', 'errors']
    LOGGING['loggers'] |= {name: {'handlers': ['errors']} for name in ('django.request', 'django.channels', 'celery')}
    LOGGING['loggers'] |= {name: {'handlers': ['console', 'errors']} for name in ('daphne', 'asyncio')}

if 'test' in sys.argv:
    # Expected warnings would clutter the test output.
    LOGGING = {
        'version': 1,
        'disable_existing_loggers': False,
        'handlers': {'null': {'class': 'logging.NullHandler'}},
        'loggers': {'apps': {'handlers': ['null'], 'level': 'CRITICAL', 'propagate': False}},
    }
