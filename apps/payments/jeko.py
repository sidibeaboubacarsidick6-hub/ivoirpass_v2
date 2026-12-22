"""
IvoirPass V2 — Service Jeko.

Doc : https://developer.jeko.africa

Endpoints :
  Créer      : POST /partner_api/payment_requests
  Statut     : GET  /partner_api/payment_requests/{id}
  Stores     : GET  /partner_api/stores

Auth (2 headers) :
  X-API-KEY     : clé secrète
  X-API-KEY-ID  : id de la clé

Webhooks :
  - Jeko-Signature : HMAC-SHA256(body BRUT, secret) en hexadécimal
  - Jeko-Event     : type d'événement (ex: TRANSACTION_COMPLETED)
  - Jeko-Webhook-Version

⚠️ Pas de sandbox : tout passe par la prod. Crée un "store de test" dédié.
⚠️ Montants en CENTIMES. 200 XOF → amountCents=20000.
⚠️ amountCents doit être un multiple de 100 pour un paiement redirect.
"""
import hashlib
import hmac
import json
import logging
import uuid

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

TIMEOUT = 15
_store_id_cache = None


def _safe_json(response, endpoint=''):
    try:
        return response.json()
    except Exception:
        logger.error(
            "Jeko : réponse non-JSON sur %s — HTTP %s — %s",
            endpoint or '?', response.status_code, response.text[:300],
        )
        return {}


class JekoService:
    # 🎯 Sélection opérateur par le client (pas de page hébergée "Pay with Jeko")
    NEEDS_OPERATOR_SELECTION = True
    OPERATORS = [
        ('wave',   'Wave'),
        ('orange', 'Orange Money'),
        ('mtn',    'MTN Mobile Money'),
        ('moov',   'Moov Money'),
        ('djamo',  'Djamo'),
    ]
    DEFAULT_OPERATOR = 'wave'

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------
    @classmethod
    def _api_key(cls):
        key = getattr(settings, 'JEKO_API_KEY', '')
        if not key:
            raise ValueError("JEKO_API_KEY manquant.")
        return key

    @classmethod
    def _api_key_id(cls):
        kid = getattr(settings, 'JEKO_API_KEY_ID', '')
        if not kid:
            raise ValueError("JEKO_API_KEY_ID manquant.")
        return kid

    @classmethod
    def _base_url(cls):
        return getattr(
            settings, 'JEKO_BASE_URL', 'https://api.jeko.africa'
        ).rstrip('/')

    @classmethod
    def _webhook_secret(cls):
        return getattr(settings, 'JEKO_WEBHOOK_SECRET', '') or cls._api_key()

    @classmethod
    def _headers(cls):
        return {
            'X-API-KEY':    cls._api_key(),
            'X-API-KEY-ID': cls._api_key_id(),
            'Content-Type': 'application/json',
            'Accept':       'application/json',
            'User-Agent':   'IvoirPass/1.0 (+https://ivoirpass.com)',
        }

    # ------------------------------------------------------------------
    # storeId (obligatoire pour créer un paiement)
    # ------------------------------------------------------------------
    @classmethod
    def _get_store_id(cls):
        global _store_id_cache
        if _store_id_cache:
            return _store_id_cache

        configured = getattr(settings, 'JEKO_STORE_ID', '')
        if configured:
            _store_id_cache = configured
            return configured

        endpoint = '/partner_api/stores'
        try:
            response = requests.get(
                f"{cls._base_url()}{endpoint}",
                headers=cls._headers(), timeout=TIMEOUT,
            )
            data = _safe_json(response, endpoint)
            stores = data if isinstance(data, list) else data.get('data', [])
            if not stores:
                raise ValueError("Aucun store Jeko trouvé pour ce compte.")

            first = stores[0]
            _store_id_cache = first.get('id') or first.get('storeId')
            logger.info("Jeko storeId détecté : %s", _store_id_cache)
            return _store_id_cache
        except requests.RequestException as exc:
            logger.exception("Jeko _get_store_id réseau : %s", exc)
            raise ValueError("Impossible de contacter Jeko (stores).") from exc

    # ------------------------------------------------------------------
    # Détection boutique vs billets
    # ------------------------------------------------------------------
    @staticmethod
    def _detect_scope(order):
        """
        Retourne ('store' ou 'tickets', préfixe URL).
        - GuestProductOrder / ProductOrder → boutique
        - GuestOrder / Order → billets
        """
        cls_name = order.__class__.__name__
        if 'Product' in cls_name:
            return 'store', '/boutique/guest'
        return 'tickets', '/billets/guest'

    @classmethod
    def _build_urls(cls, order):
        """
        Construit les URLs de retour pour Jeko.

        - successUrl : page de retour après paiement réussi → confirmation
        - errorUrl   : "Retour à ma commande" sur la page Jeko → renvoie
          sur la page initiale (événement ou produit) pour permettre au
          client de recommencer la commande proprement.
        """
        base = getattr(settings, 'SITE_URL', 'https://ivoirpass.com').rstrip('/')
        token = getattr(order, 'access_token', '')
        cls_name = order.__class__.__name__

        if 'Product' in cls_name:
            # 🛍️ Boutique
            success = f"{base}/boutique/guest/retour/{token}/"
            product = getattr(order, 'product', None)
            slug = getattr(product, 'slug', '') if product else ''
            error = f"{base}/boutique/{slug}/" if slug else f"{base}/boutique/"
        else:
            # 🎫 Billets
            success = f"{base}/billets/guest/retour/{token}/"
            first_item = (
                order.guest_items.select_related('ticket_type__event').first()
                if hasattr(order, 'guest_items') else None
            )
            slug = (
                first_item.ticket_type.event.slug
                if first_item and getattr(first_item, 'ticket_type', None)
                else ''
            )
            error = f"{base}/evenements/{slug}/" if slug else f"{base}/evenements/"

        return {'success': success, 'error': error}
    # ------------------------------------------------------------------
    # Création de facture (redirect)
    # ------------------------------------------------------------------
    @classmethod
    def create_invoice(cls, order, request, payment_method=None):
        """
        Crée une payment_request Jeko en mode redirect.
        Retourne le format normalisé IvoirPass :
        {success, provider_reference, payment_url, raw, error}
        """
        try:
            store_id = cls._get_store_id()
        except ValueError as exc:
            return {
                'success': False, 'error': str(exc),
                'provider_reference': '', 'payment_url': '', 'raw': {},
            }

        # Référence unique 5-100 chars (order_number est déjà unique)
        # Référence unique par tentative (Jeko exige une référence unique).
        # On ajoute un suffixe aléatoire pour permettre au client de changer
        # d'opérateur sans erreur "already exists".
        suffix = uuid.uuid4().hex[:6]
        reference = f"{order.order_number}-{suffix}"[:100]

        # Montant en CENTIMES + contrainte "multiple de 100"
        try:
            amount_cents = int(round(float(order.total) * 100))
        except (TypeError, ValueError):
            return {
                'success': False, 'error': "Montant invalide.",
                'provider_reference': '', 'payment_url': '', 'raw': {},
            }

        if amount_cents % 100 != 0:
            return {
                'success': False,
                'error': "Montant Jeko invalide (multiple de 100 centimes requis).",
                'provider_reference': '', 'payment_url': '', 'raw': {},
            }

        urls = cls._build_urls(order)
        method = payment_method or getattr(settings, 'JEKO_PAYMENT_METHOD', 'jeko')

        payload = {
            'storeId':     store_id,
            'amountCents': amount_cents,
            'currency':    'XOF',
            'reference':   reference,
            'paymentDetails': {
                'type': 'redirect',
                'data': {
                    'successUrl':    urls['success'],
                    'errorUrl':      urls['error'],
                    'paymentMethod': method,
                },
            },
        }

        # Infos client (optionnelles)
        email = getattr(order, 'email', None)
        buyer_name = getattr(order, 'buyer_name', None)
        if not buyer_name:
            first = getattr(order, 'first_name', '') or ''
            last = getattr(order, 'last_name', '') or ''
            buyer_name = f"{first} {last}".strip() or None
        if email:
            payload['customerEmail'] = email
        if buyer_name:
            payload['customerName'] = buyer_name

        endpoint = '/partner_api/payment_requests'
        url = f"{cls._base_url()}{endpoint}"

        logger.info(
            "Jeko create_invoice | %s | %s cents | %s",
            order.order_number, amount_cents, method,
        )

        try:
            response = requests.post(
                url, json=payload, headers=cls._headers(), timeout=TIMEOUT,
            )
            data = _safe_json(response, endpoint)

            if response.status_code not in (200, 201, 202):
                logger.error(
                    "Jeko create_invoice HTTP %s : %s",
                    response.status_code, data,
                )
                return {
                    'success': False,
                    'error': data.get('message')
                             or f"Jeko a refusé ({response.status_code})",
                    'provider_reference': '', 'payment_url': '', 'raw': data,
                }

            inner = data.get('data', data) if isinstance(data, dict) else {}
            redirect_url = (
                inner.get('redirectUrl')
                or inner.get('redirect_url')
                or data.get('redirectUrl')
                or ''
            )
            payment_id = (
                inner.get('id')
                or inner.get('paymentRequestId')
                or data.get('id')
                or reference
            )

            if not redirect_url:
                return {
                    'success': False,
                    'error': "Jeko : réponse sans redirectUrl.",
                    'provider_reference': str(payment_id),
                    'payment_url': '', 'raw': data,
                }

            return {
                'success': True,
                'provider_reference': str(payment_id),
                'payment_url': redirect_url,
                'raw': data,
                'error': None,
            }

        except requests.RequestException as exc:
            logger.exception("Jeko create_invoice réseau : %s", exc)
            return {
                'success': False,
                'error': f"Connexion Jeko : {exc}",
                'provider_reference': '', 'payment_url': '', 'raw': {},
            }

    create_guest_invoice = create_invoice

    # ------------------------------------------------------------------
    # Vérification du statut
    # ------------------------------------------------------------------
    @classmethod
    def verify_payment(cls, reference):
        endpoint = f'/partner_api/payment_requests/{reference}'
        try:
            response = requests.get(
                f"{cls._base_url()}{endpoint}",
                headers=cls._headers(), timeout=TIMEOUT,
            )
            data = _safe_json(response, endpoint)

            if response.status_code != 200:
                logger.error(
                    "Jeko verify_payment HTTP %s : %s",
                    response.status_code, data,
                )
                return {'success': False, 'status': 'pending',
                        'amount': None, 'raw': data}

            inner = data.get('data', data) if isinstance(data, dict) else data
            raw_status = (inner.get('status') or '').lower()

            status_map = {
                'success': 'completed',
                'pending': 'pending',
                'error':   'failed',
                'failed':  'failed',
            }
            normalized = status_map.get(raw_status, 'pending')

            # Jeko renvoie des centimes → on repasse en XOF
            amount = inner.get('amountCents') or inner.get('amount')
            if amount is not None:
                try:
                    amount = int(amount) // 100
                except (TypeError, ValueError):
                    amount = None

            return {
                'success': normalized == 'completed',
                'status':  normalized,
                'amount':  amount,
                'reference': reference,
                'raw':     data,
            }
        except requests.RequestException as exc:
            logger.exception("Jeko verify_payment réseau : %s", exc)
            return {'success': False, 'status': 'pending',
                    'amount': None, 'raw': {}}

    # ------------------------------------------------------------------
    # Webhook
    # ------------------------------------------------------------------
    @classmethod
    def verify_webhook_signature(cls, request):
        """
        HMAC-SHA256 du corps BRUT (pas le JSON reparsé), hexadécimal.
        """
        secret = cls._webhook_secret()
        if not secret:
            logger.error("Jeko : secret webhook non configuré.")
            return False

        received = request.headers.get('Jeko-Signature', '')
        if not received:
            logger.warning("Jeko webhook : header Jeko-Signature manquant.")
            return False

        try:
            expected = hmac.new(
                secret.encode('utf-8'),
                request.body,
                hashlib.sha256,
            ).hexdigest()
            return hmac.compare_digest(received, expected)
        except Exception as exc:
            logger.exception("Jeko signature : %s", exc)
            return False

    @classmethod
    def parse_webhook(cls, request):
        try:
            data = json.loads(request.body)
        except Exception:
            logger.error("Jeko webhook : body non-JSON.")
            return {'order_number': '', 'provider_reference': '',
                    'status': 'unknown', 'raw': {}}

        event_type = (
            request.headers.get('Jeko-Event', '')
            or (data.get('event') if isinstance(data, dict) else '')
        )
        inner = data.get('data', data) if isinstance(data, dict) else {}

        raw_status = (inner.get('status') or '').lower()
        status_map = {
            'success': 'completed',
            'error':   'failed',
            'pending': 'pending',
        }
        normalized = status_map.get(raw_status, 'pending')

        # On renvoie l'ID Jeko comme provider_reference.
        # L'order_number sera retrouvé dans la vue via Payment.provider_reference.
        payment_id = inner.get('id') or data.get('id') or ''

        return {
            'order_number':       '',          # ← vide, retrouvé via Payment
            'provider_reference': str(payment_id),
            'status':             normalized,
            'event_type':         event_type,
            'raw':                data,
        }