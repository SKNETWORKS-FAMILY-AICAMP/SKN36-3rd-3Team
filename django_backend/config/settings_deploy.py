"""Django settings for the Lightsail deployment behind Nginx."""

import os
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

from .settings import *


PUBLIC_ORIGIN = os.environ["PUBLIC_ORIGIN"].rstrip("/")
origin = urlsplit(PUBLIC_ORIGIN)
if (
    origin.scheme != "https"
    or not origin.hostname
    or origin.username is not None
    or origin.password is not None
    or origin.path
    or origin.query
    or origin.fragment
):
    raise ImproperlyConfigured("PUBLIC_ORIGIN must be the public HTTPS origin.")

DEBUG = False
ALLOWED_HOSTS = [origin.hostname, "django", "localhost", "127.0.0.1"]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = [PUBLIC_ORIGIN]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

STATIC_URL = "/static/"
STATIC_ROOT = "/var/www/django-static"
