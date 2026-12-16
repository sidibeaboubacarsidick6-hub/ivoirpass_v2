"""
IvoirPass V2 - Settings de base
Paramètres communs à tous les environnements
"""
import os
from pathlib import Path
from decouple import config

# ============================================
# CHEMINS DE BASE
# ============================================
BASE_DIR = Path(__file__).resolve().parent.parent.parent

LOGIN_REDIRECT_URL         = '/redirect/'
ACCOUNT_SIGNUP_REDIRECT_URL = '/redirect/'
LOGOUT_REDIRECT_URL         = '/'

# Ferme l'inscription publique — uniquement accessible via lien direct admin si besoin
ACCOUNT_ADAPTER = 'apps.accounts.adapters.NoPublicSignupAdapter'
# ============================================
# SÉCURITÉ
# ============================================
SECRET_KEY = config('SECRET_KEY')
DEBUG = config('DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '.ngrok-free.dev', 'prepod.ivoirpass.com']

# ============================================
# APPLICATIONS INSTALLÉES
# ============================================
DJANGO_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.sitemaps',
]

THIRD_PARTY_APPS = [
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
    'django_filters',
    'crispy_forms',
    'crispy_bootstrap5',
    'django_celery_beat',
    'drf_spectacular',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
]

LOCAL_APPS = [
    'apps.accounts',
    'apps.events',
    'apps.tickets',
    'apps.payments',
    'apps.dashboard',
    'apps.scanner',
    'apps.store',
    'apps.notifications',
    'apps.core',
    'apps.chatbot',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# ============================================
# MIDDLEWARE
# ============================================
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'csp.middleware.CSPMiddleware',  
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.accounts.middleware.ScannerAccessRestrictionMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'apps.dashboard.middleware.AuditLogMiddleware',
]

# ============================================
# URLS ET WSGI
# ============================================
ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'
SITE_ID = 1

# ============================================
# TEMPLATES
# ============================================
TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                # Context processor du chatbot IvoirPass
                'apps.chatbot.context_processors.chatbot',
            ],
        },
    },
]

# ============================================
# BASE DE DONNÉES - PostgreSQL
# ============================================
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': config('DB_NAME', default='ivoirpass_v2_db'),
        'USER': config('DB_USER', default='ivoirpass_v2_user'),
        'PASSWORD': config('DB_PASSWORD', default=''),
        'HOST': config('DB_HOST', default='localhost'),
        'PORT': config('DB_PORT', default='5432'),
        'OPTIONS': {
            'client_encoding': 'UTF8',
        },
    }
}

# ============================================
# AUTHENTIFICATION
# ============================================
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
     'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

# ============================================
# INTERNATIONALISATION
# ============================================
LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Africa/Abidjan'
USE_I18N = True
USE_TZ = True

# ============================================
# FICHIERS STATIQUES ET MÉDIAS
# ============================================
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# ============================================
# DJANGO REST FRAMEWORK
# ============================================
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    # Protection par défaut contre l'abus de l'API — s'applique à tout
    # nouvel endpoint API ajouté à l'avenir, même si personne ne pense à
    # ajouter un @ratelimit manuel dessus.
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '60/min',
        'user': '300/min',
    },
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'IvoirPass V2 API',
    'DESCRIPTION': "API de billetterie et scanner IvoirPass — authentification JWT, scan de billets en temps réel.",
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
}

# ============================================
# JWT AUTHENTICATION
# ============================================
from datetime import timedelta

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'AUTH_HEADER_TYPES': ('Bearer',),
}

# ============================================
# CRISPY FORMS (Bootstrap 5)
# ============================================
CRISPY_ALLOWED_TEMPLATE_PACKS = 'bootstrap5'
CRISPY_TEMPLATE_PACK = 'bootstrap5'

# ============================================
# ALLAUTH — Authentification
# ============================================
ACCOUNT_UNIQUE_EMAIL            = True
# Par défaut, allauth masque volontairement si un email existe déjà (envoie
# un email "vous avez déjà un compte" plutôt qu'une erreur sur le
# formulaire) pour empêcher un tiers de deviner quels emails sont inscrits.
# Désactivé ici à la demande explicite : le formulaire affiche directement
# "cet email est déjà utilisé" plutôt que d'envoyer silencieusement un lien
# à une adresse qui n'est peut-être pas celle de la personne qui s'inscrit.
# Compromis assumé : un tiers peut désormais déduire qu'un email est déjà
# enregistré en tentant une inscription avec.
ACCOUNT_PREVENT_ENUMERATION     = False
ACCOUNT_LOGIN_METHODS           = {'email'}
ACCOUNT_SIGNUP_FIELDS           = ['email*', 'password1*', 'password2*']
ACCOUNT_USER_MODEL_USERNAME_FIELD = None

# Limites de débit explicites (plutôt que de dépendre des valeurs par
# défaut d'allauth, qui peuvent changer d'une version à l'autre sans
# qu'on le sache) — protège contre le brute-force sur les mots de passe.
ACCOUNT_RATE_LIMITS = {
    'login_failed': '5/5m/ip,10/5m/key',
    'signup': '10/h/ip',
    'change_password': '5/m/user',
    'reset_password': '5/h/ip,5/h/key',
    'reset_password_from_key': '5/m/ip',
}


# ✅ Vérification email OBLIGATOIRE
ACCOUNT_EMAIL_VERIFICATION      = 'mandatory'
ACCOUNT_EMAIL_CONFIRMATION_EXPIRE_DAYS = 3
ACCOUNT_LOGIN_ON_EMAIL_CONFIRMATION    = True
ACCOUNT_CONFIRM_EMAIL_ON_GET           = True

LOGOUT_REDIRECT_URL = '/'

# Formulaire d'inscription personnalisé
ACCOUNT_FORMS = {
    'signup': 'apps.accounts.forms.IvoirPassSignupForm',
}
# ============================================
# REDIS (Cache)
# ============================================
CACHES = {
    'default': {
        'BACKEND': 'django_redis.cache.RedisCache',
        'LOCATION': config('REDIS_URL', default='redis://127.0.0.1:6379/1'),
        'OPTIONS': {
            'CLIENT_CLASS': 'django_redis.client.DefaultClient',
        }
    }
}

# ============================================
# EMAIL
# ============================================
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', default='IvoirPass <noreply@ivoirpass.com>')
EMAIL_SUBJECT_PREFIX = '[IvoirPass] '

# ============================================
# IVOIRPASS - CONFIGURATION MÉTIER
# ============================================
IVOIRPASS = {
    'PLATFORM_NAME': 'IvoirPass',
    'CURRENCY': 'XOF',
    'CURRENCY_SYMBOL': 'FCFA',
    'COMMISSION_TICKETS': 0.08,       # 8% sur billetterie
    'COMMISSION_PHYSICAL': 0.10,      # 10% sur produits physiques
    'COMMISSION_DIGITAL': 0.08,       # 8% sur produits numériques
    'COMMISSION_CAGNOTTE_LOW': 0.02,  # 2% jusqu'à 100 000 FCFA
    'COMMISSION_CAGNOTTE_HIGH': 0.06, # 6% au-delà
    'CAGNOTTE_THRESHOLD': 100000,     # Seuil en FCFA
    'DOWNLOAD_LINK_EXPIRY_HOURS': 48, # Durée de validité des liens de téléchargement
    'CONTACT_EMAIL': 'infos@mks-soft-technologies.com',
    'SUPPORT_PHONE': '+225 07 59 87 21 61',
}

# Clé primaire par défaut
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Django 6.0 : URLField assume https par défaut (au lieu de http).
# On adopte le comportement futur dès maintenant pour éviter
# la surprise à la montée de version.
FORMS_URLFIELD_ASSUME_HTTPS = True



# ============================================
# CELERY — Tâches asynchrones
# ============================================
CELERY_BROKER_URL = config(
    'CELERY_BROKER_URL',
    default='redis://redis:6379/0'
)
CELERY_RESULT_BACKEND = config(
    'CELERY_RESULT_BACKEND',
    default='redis://redis:6379/0'
)
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'Africa/Abidjan'
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 30 * 60  # 30 minutes max
CELERY_TASK_SOFT_TIME_LIMIT = 60  # 1 minute soft limit


# ============================================
# CELERY BEAT — Tâches planifiées
# ============================================
from celery.schedules import crontab

CELERY_BEAT_SCHEDULE = {
    'check-pending-withdrawals': {
        'task': 'apps.dashboard.tasks.check_pending_withdrawals',
        'schedule': crontab(hour='8,14,20', minute=0),
    },
    'reconcile-pending-payments': {
        # Rapprochement PayDunya ↔ IvoirPass (audit R-04) : rattrape les
        # paiements confirmés côté PayDunya mais jamais reçus par webhook,
        # et signale les paiements PENDING anormalement anciens.
        'task': 'apps.payments.tasks.reconcile_pending_payments',
        'schedule': crontab(minute='*/20'),
    },
    'release-expired-pending-orders': {
        # ✅ Correctif audit H-1 : libère le stock billetterie réservé par
        # des commandes PENDING abandonnées (jamais de paiement initié),
        # voir apps/payments/tasks.py::release_expired_pending_orders.
        'task': 'apps.payments.tasks.release_expired_pending_orders',
        'schedule': crontab(minute='*/15'),
    },

    'release-expired-product-orders': {
        # Annule les commandes boutique PENDING abandonnées (sans token
        # > 30 min, avec token > 24h). Pas de gestion de stock (boutique
        # ne réserve pas le stock à la création), mais annule aussi les
        # Payment PENDING associés.
        # Voir apps/payments/tasks.py::release_expired_pending_product_orders.
        'task': 'apps.payments.tasks.release_expired_pending_product_orders',
        'schedule': crontab(minute='*/15'),
    },
    'generate-bceao-report': {
        'task': 'apps.dashboard.tasks.generate_bceao_report',
        'schedule': crontab(minute=0, hour=8, day_of_month=1),  # 1er de chaque mois à 8h00 pile
    },

    'send-weekly-report': {
        # Rapport hebdomadaire (Excel multi-onglets, ZIP chiffré)
        # envoyé chaque lundi à 08:30 (Africa/Abidjan) aux destinataires
        # définis dans WEEKLY_REPORT_RECIPIENTS.
        'task': 'apps.dashboard.tasks.send_weekly_report',
        'schedule': crontab(day_of_week=1, hour=7, minute=30),
    },
}

# Nombre de jours de rétention des sauvegardes automatiques avant
# suppression (voir apps/core/tasks.py::backup_database)
BACKUP_RETENTION_DAYS = config('BACKUP_RETENTION_DAYS', default=7, cast=int)

# Planificateur basé sur la base de données (django-celery-beat) au lieu
# du fichier "celerybeat-schedule" par défaut (shelve/gdbm), qui plante
# régulièrement en cas d'arrêt brutal (Ctrl+C) — surtout sous WSL, où le
# verrouillage de fichier gdbm est peu fiable. Continue de lire
# CELERY_BEAT_SCHEDULE ci-dessus normalement, en plus de permettre de
# gérer les tâches planifiées depuis l'admin Django si besoin plus tard.
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'

# ============================================
# MODÈLE UTILISATEUR PERSONNALISÉ
# ============================================
AUTH_USER_MODEL = 'accounts.CustomUser'

# ============================================
# PROVIDER DE PAIEMENT ACTIF
# ============================================
# 'paydunya' (défaut) ou 'cinetpay'
# Bascule possible à tout moment via .env, sans modification de code.
PAYMENT_PROVIDER = config('PAYMENT_PROVIDER', default='paydunya')

# ============================================
# PAYDUNYA
# ============================================
PAYDUNYA_MASTER_KEY  = config('PAYDUNYA_MASTER_KEY',  default='')
PAYDUNYA_PRIVATE_KEY = config('PAYDUNYA_PRIVATE_KEY', default='')
PAYDUNYA_TOKEN       = config('PAYDUNYA_TOKEN',        default='')
PAYDUNYA_MODE        = config('PAYDUNYA_MODE',         default='test')
PAYDUNYA_BASE_URL    = config('PAYDUNYA_BASE_URL',     default='http://localhost:8000')

# URL de l'API PayDunya selon le mode
PAYDUNYA_DISBURSEMENT_API_BASE = config('PAYDUNYA_DISBURSEMENT_API_BASE', default='https://app.paydunya.com/api/v2')

PAYDUNYA_API_BASE = (
    'https://app.paydunya.com/sandbox-api/v1'
    if PAYDUNYA_MODE == 'test'
    else 'https://app.paydunya.com/api/v1'
)

# ── CINETPAY ──────────────────────────────────────────────────
CINETPAY_API_KEY       = config('CINETPAY_API_KEY',       default='')
CINETPAY_SITE_ID       = config('CINETPAY_SITE_ID',       default='')
CINETPAY_API_BASE      = config('CINETPAY_API_BASE',      default='https://api-checkout.cinetpay.com/v2')
CINETPAY_WEBHOOK_SECRET = config('CINETPAY_WEBHOOK_SECRET', default='')


# ── JEKO ──────────────────────────────────────────────────────
JEKO_API_KEY        = config('JEKO_API_KEY',        default='')
JEKO_API_KEY_ID     = config('JEKO_API_KEY_ID',     default='')
JEKO_BASE_URL       = config('JEKO_BASE_URL',       default='https://api.jeko.africa')
JEKO_STORE_ID       = config('JEKO_STORE_ID',       default='')  # si vide → auto-fetch
JEKO_WEBHOOK_SECRET = config('JEKO_WEBHOOK_SECRET', default='')
JEKO_PAYMENT_METHOD = config('JEKO_PAYMENT_METHOD', default='jeko')  # jeko|wave|orange|mtn|moov|djamo

# ============================================
# ASSISTANT IA (CHATBOT)
# ============================================
# Clé API Mistral (console.mistral.ai)
MISTRAL_API_KEY = config('MISTRAL_API_KEY', default='')
MISTRAL_API_URL = config('MISTRAL_API_URL', default='https://api.mistral.ai/v1/chat/completions')
MISTRAL_MODEL = config('MISTRAL_MODEL', default='open-mistral-7b')

# Contrôle l'affichage du widget chat dans le site.
# False en preprod (code présent mais masqué).
CHATBOT_ENABLED = config('CHATBOT_ENABLED', default=False, cast=bool)

# Support / Litiges — emails destinataires
DISPUTE_NOTIFICATION_EMAILS = config(
    'DISPUTE_NOTIFICATION_EMAILS',
    default='infos@mks-soft-technologies.com,ivoirpass@gmail.com',
    cast=lambda v: [e.strip() for e in v.split(',') if e.strip()],
)

# URL publique du site (utilisée dans les emails)
SITE_URL = config('SITE_URL', default='https://prepod.ivoirpass.com')
# Numéro WhatsApp support (format international sans le +)
CHATBOT_WHATSAPP_NUMBER = config('CHATBOT_WHATSAPP_NUMBER', default='2250702063876')

# Rate limiting
CHATBOT_RATE_LIMIT_PER_HOUR = 30
CHATBOT_MAX_MESSAGES_PER_SESSION = 30
CHATBOT_HISTORY_TTL_SECONDS = 900  # 15 min de contexte

# Nombre d'échanges avant suggestion WhatsApp obligatoire
CHATBOT_FAILURES_BEFORE_WHATSAPP = 2

# ============================================
# NOTIFICATIONS
# ============================================
SMS_ENABLED = config('SMS_ENABLED', default=False, cast=bool)

# ============================================
# RAPPORT HEBDOMADAIRE PAR EMAIL
# ============================================
# Liste d'emails séparés par des virgules. Ex :
#   WEEKLY_REPORT_RECIPIENTS=dir@example.com,fin@example.com
WEEKLY_REPORT_RECIPIENTS = config('WEEKLY_REPORT_RECIPIENTS', default='')

# Mot de passe du ZIP chiffré envoyé en pièce jointe.
# ⚠️ À communiquer aux destinataires HORS EMAIL (SMS, WhatsApp, etc.)
WEEKLY_REPORT_ZIP_PASSWORD = config('WEEKLY_REPORT_ZIP_PASSWORD', default='')

# Orange SMS CI
ORANGE_SMS_CLIENT_ID     = config('ORANGE_SMS_CLIENT_ID',     default='')
ORANGE_SMS_CLIENT_SECRET = config('ORANGE_SMS_CLIENT_SECRET', default='')
ORANGE_SMS_SENDER_NAME   = config('ORANGE_SMS_SENDER_NAME',   default='IvoirPass')
# Numéro de téléphone attribué par Orange à ton compte développeur (PAS le
# nom de marque) — visible sur https://developer.orange.com dans les
# détails de ton abonnement SMS API CI. Format : +225XXXXXXXX
ORANGE_SMS_SENDER_ADDRESS = config('ORANGE_SMS_SENDER_ADDRESS', default='')

# Twilio
TWILIO_ACCOUNT_SID  = config('TWILIO_ACCOUNT_SID',  default='')
TWILIO_AUTH_TOKEN   = config('TWILIO_AUTH_TOKEN',    default='')
TWILIO_FROM_NUMBER  = config('TWILIO_FROM_NUMBER',   default='')


# ============================================
# CONTENT SECURITY POLICY (CSP)
# ============================================
CSP_DEFAULT_SRC = ("'self'",)
CSP_SCRIPT_SRC = (
    "'self'",
    "https://cdn.jsdelivr.net",
    "'unsafe-inline'",
)
CSP_STYLE_SRC = (
    "'self'",
    "https://cdn.jsdelivr.net",
    "https://cdnjs.cloudflare.com",
    "'unsafe-inline'",
)
CSP_IMG_SRC = (
    "'self'",
    "data:",
    "https:",
)
CSP_FONT_SRC = (
    "'self'",
    "https://cdn.jsdelivr.net",
    "https://cdnjs.cloudflare.com",
)
CSP_CONNECT_SRC = (
    "'self'",
    "https://app.paydunya.com",
)
CSP_FRAME_SRC = (
    "'self'",
    "https://app.paydunya.com",
    
)
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # 5 Mo


# ============================================
# LOGGING — Silence les erreurs bruyantes
#
# Django logue par défaut DisallowedHost en ERROR. Comme Sentry
# forward tous les logs ERROR (via LoggingIntegration), chaque bot
# qui scanne notre IP avec un Host invalide (ex: pastpapers.co)
# génère une "erreur" Sentry → on a saturé le quota (5220/5000).
#
# Ce bloc silence le logger spécifique : ERROR est ignoré (seul
# CRITICAL passe), et rien n'est propagé au logger root.
# Résultat : 0 erreur Sentry pour les scans de bots, aucune perte
# pour les vrais bugs.
# ============================================
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'null': {
            'class': 'logging.NullHandler',
        },
    },
    'loggers': {
        # Bots qui envoient un Host non whitelisté → on ignore.
        'django.security.DisallowedHost': {
            'handlers': ['null'],
            'level': 'CRITICAL',   # ERROR < CRITICAL → filtré
            'propagate': False,    # ne remonte pas au root logger
        },
    },
}

# ============================================
# SENTRY — Alertes en temps réel sur les erreurs
#
# Ici dans base.py (et non production.py) pour pouvoir tester Sentry
# aussi en local avec config.settings.development, pas seulement en
# vraie production. Le comportement reste identique partout : désactivé
# tant que SENTRY_DSN n'est pas défini dans le .env, aucun impact sinon.
#
# Sans ceci, une erreur qui plante silencieusement (ex: un webhook qui
# échoue, un email qui ne part pas) ne se voit que dans les logs du
# serveur, que personne ne regarde en continu. Avec Sentry, une alerte
# arrive automatiquement dès qu'une erreur se produit, qu'elle soit
# "fatale" (erreur 500) ou juste attrapée et journalisée quelque part
# dans le code (voir sentry_sdk.capture_exception dans
# apps/notifications/tasks.py pour les échecs d'email silencieux).
# ============================================
SENTRY_DSN = config('SENTRY_DSN', default='')


def _sentry_before_send(event, hint):
    """
    Filtre les événements Sentry avant envoi (ajout 2026-10-16, mis à jour 2026-10-18).
    """
    # 1. Filtre par type d'exception (avant même de regarder les logs)
    if 'exc_info' in hint:
        exc_type, exc_value, _ = hint['exc_info']
        if exc_type is not None:
            exc_name = exc_type.__name__
            
            # Bots et domaines invalides
            if exc_name == 'DisallowedHost':
                return None
                
            # Démarrage Docker (Celery/Web qui démarrent avant DB/Redis)
            if exc_name == 'OperationalError' and 'translate host name' in str(exc_value):
                return None
            if exc_name == 'ConnectionError' and 'redis' in str(exc_value):
                return None

    # 2. Filtre par LogRecord (si l'erreur est juste loggée en ERROR)
    if 'log_record' in hint:
        record = hint['log_record']
        if getattr(record, 'name', '') == 'django.security.DisallowedHost':
            return None
        # Filtrage des logs réseau bruyants
        if getattr(record, 'name', '') in ('celery.worker.consumer', 'django.db.backends'):
            msg = getattr(record, 'getMessage', lambda: '')()
            if 'Connection refused' in msg or 'name resolution' in msg:
                return None

    return event

SMS_SENDER_ID = config('SMS_SENDER_ID', default='DIGITICKETS')