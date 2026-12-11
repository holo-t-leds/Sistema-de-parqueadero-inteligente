"""
Django settings for proyecto_principal project.

Configurado para Django 4.2 LTS con MySQL/MariaDB obligatorio en ejecución
normal y fallback automático a SQLite en memoria únicamente al ejecutar pruebas.
"""

from datetime import timedelta
from decimal import Decimal
import os
from pathlib import Path
import secrets
import sys

from django.core.exceptions import ImproperlyConfigured

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


def _cargar_env_local(ruta_env: Path) -> None:
    """Carga variables de un archivo .env local sin sobrescribir las del SO."""
    if not ruta_env.is_file():
        return
    for linea in ruta_env.read_text(encoding='utf-8').splitlines():
        linea = linea.strip()
        if not linea or linea.startswith('#') or '=' not in linea:
            continue
        clave, valor = linea.split('=', 1)
        clave = clave.strip()
        valor = valor.strip().strip('"').strip("'")
        if clave and clave not in os.environ:
            os.environ[clave] = valor


def _requerir_env(clave: str) -> str:
    """Exige una variable de entorno no vacía en ejecución normal."""
    valor = os.environ.get(clave, '').strip()
    if not valor:
        raise ImproperlyConfigured(
            f"Falta la variable de entorno obligatoria '{clave}'. "
            'Configúrala en el archivo `.env` o en el entorno del sistema.'
        )
    return valor


_cargar_env_local(BASE_DIR / '.env')

TESTING = (
    (len(sys.argv) > 1 and sys.argv[1] == 'test')
    or os.environ.get('DJANGO_TESTING') == '1'
)

# Seguridad base: sin secretos ni credenciales quemadas en código fuente
if TESTING:
    SECRET_KEY = os.environ.get('SECRET_KEY') or secrets.token_urlsafe(50)
else:
    SECRET_KEY = _requerir_env('SECRET_KEY')

DEBUG = os.environ.get('DEBUG', 'False').strip().lower() in (
    '1',
    'true',
    'yes',
    'on',
)

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get('ALLOWED_HOSTS', '127.0.0.1,localhost').split(',')
    if host.strip()
]


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'app_parqueadero',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'proyecto_principal.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'proyecto_principal.wsgi.application'


# API REST + JWT + Throttling + Paginación

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_THROTTLE_CLASSES': (
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ),
    'DEFAULT_THROTTLE_RATES': {
        'anon': '1000/min' if TESTING else '30/min',
        'user': '1000/min' if TESTING else '120/min',
        'login': '1000/min' if TESTING else '10/min',
    },
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 50,
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=1),
    'ROTATE_REFRESH_TOKENS': True,
    'ALGORITHM': 'HS256',
    'AUTH_HEADER_TYPES': ('Bearer',),
}


# Caché local para control de intentos fallidos y throttling

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'parkpulse-security-cache',
    }
}


# Database: MySQL/MariaDB obligatorio en producción/desarrollo; SQLite en memoria solo en tests

if TESTING:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': ':memory:',
        }
    }
    TEST_RUNNER = 'app_parqueadero.test_runner.ParqueaderoTestRunner'
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.mysql',
            'NAME': _requerir_env('DB_NAME'),
            'USER': _requerir_env('DB_USER'),
            'PASSWORD': _requerir_env('DB_PASSWORD'),
            'HOST': os.environ.get('DB_HOST', '127.0.0.1'),
            'PORT': os.environ.get('DB_PORT', '3306'),
            'OPTIONS': {
                'charset': 'utf8mb4',
            },
        }
    }


# Reglas operativas del parqueadero

TARIFA_HORA = Decimal(os.environ.get('TARIFA_HORA', '3000.00'))
MAX_HORAS_ESTADIA = int(os.environ.get('MAX_HORAS_ESTADIA', '24'))


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
    {
        'NAME': 'app_parqueadero.validators.ValidadorContrasenaRobusta',
    },
]


# Cookies y cabeceras de seguridad

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = 'Lax'
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'

if not DEBUG and not TESTING:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True


# Internationalization

LANGUAGE_CODE = 'es-co'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files

STATIC_URL = 'static/'


# Email

EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
