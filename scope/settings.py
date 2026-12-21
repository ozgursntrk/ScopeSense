import os
import secrets
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(os.getenv("SCOPE_ENV_FILE") or ROOT / ".env")
DATA = Path(
    os.getenv(
        "SCOPE_HOME",
        Path.home() / "AppData/Local/ScopeSense" if os.name == "nt" else ROOT / "tmp",
    )
)
DATA.mkdir(exist_ok=True, parents=True)
# Speech models may live next to the database or in the usual ScopeSense folder.
ASSETS = (DATA, Path.home() / "AppData/Local/ScopeSense")
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or secrets.token_hex(48)
DEBUG = False
ALLOWED_HOSTS = os.getenv("SCOPE_HOSTS", "127.0.0.1,localhost,[::1],testserver").split(",")
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "rest_framework",
    "lab",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "scope.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA / "scope.sqlite3",
        "OPTIONS": {"timeout": 20},
    }
}
if os.getenv("POSTGRES_HOST"):
    DATABASES["default"] = {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.environ["POSTGRES_HOST"],
        "NAME": os.getenv("POSTGRES_DB", "scope"),
        "USER": os.getenv("POSTGRES_USER", "scope"),
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
    }
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_THROTTLE_RATES": {"login": "30/min"},
}
SIMPLE_JWT = {"ACCESS_TOKEN_LIFETIME": timedelta(hours=8)}
STATIC_URL = "/static/"
STATIC_ROOT = DATA / "staticfiles"
STATIC_ROOT.mkdir(exist_ok=True, parents=True)
WHITENOISE_USE_FINDERS = True
# The desktop launcher serves files directly from the checkout. A stale collectstatic
# snapshot from an earlier build must never shadow a newer studio UI.
WHITENOISE_AUTOREFRESH = os.getenv("SCOPE_LIVE_STATIC", "1" if os.name == "nt" else "0") == "1"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
TIME_ZONE = "Europe/Istanbul"
USE_TZ = True
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024
