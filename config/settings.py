from pathlib import Path
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured
import os

# Carrega as variáveis do ficheiro .env
load_dotenv()

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

def _obrigatoria(nome):
    valor = os.getenv(nome)
    if not valor:
        raise ImproperlyConfigured(f"Falta a variável de ambiente {nome}. Copia .env.example para .env e preenche-a.")
    return valor

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = _obrigatoria('SECRET_KEY')

# SECURITY WARNING: don't run with debug turned on in production!
# Off unless explicitly enabled, so a deployment that forgets DEBUG is not exposed (SEC-01).
DEBUG = os.getenv('DEBUG', 'False') == 'True'
if not DEBUG and SECRET_KEY == 'change-me-to-a-long-random-string':
    raise ImproperlyConfigured("SECRET_KEY ainda tem o valor público de .env.example. Gera uma chave própria.")

# Comma-separated host names. Empty means Django serves nothing when DEBUG is off
# (and only localhost when it is on); the bot itself serves no HTTP and needs none.
ALLOWED_HOSTS = [h.strip() for h in os.getenv('ALLOWED_HOSTS', '').split(',') if h.strip()]

# HTTPS for the Django admin and the Stripe webhook (SEC-01, cart design Stage 4). Off by
# default so local development over http keeps working; on for every public deployment.
if os.getenv('DJANGO_HTTPS', 'False') == 'True':
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    if os.getenv('DJANGO_BEHIND_PROXY', 'False') == 'True':
        # Only behind a proxy that sets this header itself; otherwise clients could fake https.
        SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Comma-separated origins allowed to post forms, e.g. https://shop.example.com.
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.getenv('CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()]


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'core',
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

ROOT_URLCONF = 'config.urls'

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

WSGI_APPLICATION = 'config.wsgi.application'


# Database — PostgreSQL via variáveis de ambiente
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': _obrigatoria('DB_NAME'),
        'USER': os.getenv('DB_USER'),
        'PASSWORD': os.getenv('DB_PASSWORD'),
        'HOST': os.getenv('DB_HOST', 'localhost'),
        'PORT': os.getenv('DB_PORT', '5432'),
    }
}


# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# Internationalization
LANGUAGE_CODE = 'pt-pt'
TIME_ZONE = 'Europe/Lisbon'
USE_I18N = True
USE_TZ = True


# Static files
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'  # filled by collectstatic; served by the web server (DEPLOYMENT.md)

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

#Stripe Keys
STRIPE_SECRET_KEY = os.getenv('STRIPE_SECRET_KEY')
STRIPE_WEBHOOK_SECRET = os.getenv('STRIPE_WEBHOOK_SECRET')
STRIPE_SUCCESS_URL = os.getenv('STRIPE_SUCCESS_URL')
STRIPE_CANCEL_URL = os.getenv('STRIPE_CANCEL_URL')
TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')

# Logging for the Django web process and management commands (the bot sets its own in telegram_bot/app.py).
# The app's own loggers go to the console at INFO, which the service manager or the cron redirect keeps.
# httpx stays at WARNING: its INFO lines contain request URLs, and Telegram URLs contain the bot token.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'simples': {'format': '%(asctime)s [%(levelname)s] %(name)s: %(message)s'}},
    'handlers': {'consola': {'class': 'logging.StreamHandler', 'formatter': 'simples'}},
    'root': {'handlers': ['consola'], 'level': 'WARNING'},
    'loggers': {
        'core': {'level': 'INFO'},
        'security': {'level': 'INFO'},
        'httpx': {'level': 'WARNING'},
    },
}
