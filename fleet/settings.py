"""Settings for the FMS. Every value can be set from the environment or .env (python-decouple), as in blue;
.env.example lists them. Defaults suit development."""
import sys
from pathlib import Path
from urllib.parse import quote_plus as _qp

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

# Celery: the SQLAlchemy transport against the same database Django uses, as blue. The broker URL is
# derived from DATABASES so the database is configured in one place.
_ddb = DATABASES['default']
CELERY_BROKER_URL = 'sqla+postgresql+psycopg://{u}:{p}@{h}:{port}/{n}'.format(
    u=_qp(_ddb.get('USER') or ''), p=_qp(_ddb.get('PASSWORD') or ''), h=_ddb.get('HOST') or 'localhost',
    port=_ddb.get('PORT') or '5432', n=_ddb.get('NAME') or '',
)
CELERY_RESULT_BACKEND = 'django-db'
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'
# Each entry says why it runs when it does (blue's convention). Filled in from S2.
CELERY_BEAT_SCHEDULE = {}

if 'test' in sys.argv:
    # The test runner only redirects Django's connection to test_<name>; the broker would still enqueue
    # onto the development database, where a running worker would act on it. Keep tasks in memory.
    CELERY_BROKER_URL = 'memory://'
    # Real password hashing is slow by design and most tests create users.
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

# Redis and Mosquitto: started by docker-compose.dev.yml now, used from S3.
REDIS_URL = config('REDIS_URL', default='redis://localhost:6379/0')
MQTT_HOST = config('MQTT_HOST', default='localhost')
MQTT_PORT = config('MQTT_PORT', default=1883, cast=int)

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

if 'test' in sys.argv:
    # Expected warnings would clutter the test output.
    LOGGING = {
        'version': 1,
        'disable_existing_loggers': False,
        'handlers': {'null': {'class': 'logging.NullHandler'}},
        'loggers': {'apps': {'handlers': ['null'], 'level': 'CRITICAL', 'propagate': False}},
    }
