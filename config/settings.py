"""Configuração do Fiscal de Obras.

Protótipo de uso local: roda no notebook da demonstração, com SQLite.
Valores sensíveis vêm de variáveis de ambiente; os padrões servem só para desenvolvimento.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-somente-local-troque-em-producao")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",  # só para os casos verificados (cadastro manual)
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "django_cotton",
    "django_cotton_ui",
    "obras",
    "apontamentos",
    "itaipu",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # templates/: layout e componentes do projeto (django-cotton procura em templates/cotton/).
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "obras.context_processors.projeto",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("FISCAL_DB_PATH", BASE_DIR / "db.sqlite3"),
        # A sincronização grava numa transação longa enquanto a tela lê: espera a trava em vez de falhar.
        "OPTIONS": {"timeout": 30, "transaction_mode": "IMMEDIATE"},
    }
}

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Identidade neutra: o nome e o logotipo do projeto entram aqui quando forem definidos.
FISCAL = {
    "NOME_APP": "Fiscal de Obras",
    "NOME_PROJETO": os.environ.get("FISCAL_NOME_PROJETO", ""),
    "UF": "PR",
}

OBRASGOV_API_URL = "https://api-publica.obrasgov.gestao.gov.br/obras/"
PORTAL_TRANSPARENCIA_API_KEY = os.environ.get("PORTAL_TRANSPARENCIA_API_KEY", "")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"obras": {"handlers": ["console"], "level": "INFO"}},
}

# Cópia local dos PDFs da Itaipu (prova do que foi lido; fora do git).
ITAIPU_PDF_DIR = Path(os.environ.get("ITAIPU_PDF_DIR", BASE_DIR / "dados" / "itaipu"))
