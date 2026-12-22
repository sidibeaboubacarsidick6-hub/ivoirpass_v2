"""
IvoirPass V2 — Service PayDunya
"""
import requests
import logging
from django.conf import settings

logger = logging.getLogger(__name__)


def _safe_json(response, endpoint=''):
    """
    Tente de parser response.json(). Retourne toujours un dict.

    Si la réponse n'est PAS du JSON (cas typique : Cloudflare 403 HTML,
    erreur 500 Symfony de PayDunya, page d'erreur nginx, timeout),
    cette fonction retourne un dict avec un message d'erreur clair au
    lieu de laisser Python lever une exception `Expecting value: line 1
    column 1 (char 0)` qui remonte ensuite jusqu'à l'utilisateur.

    Args:
        response : la réponse requests.
        endpoint : nom de l'endpoint appelé, pour les logs.

    Returns:
        dict avec au minimum 'response_code' et 'response_text'.
    """
    try:
        return response.json()
    except ValueError:
        preview = (response.text or '')[:300].replace('\n', ' ').replace('\r', '')
        logger.error(
            "PayDunya : réponse non-JSON sur %s — HTTP %s — %s",
            endpoint or 'inconnu',
            getattr(response, 'status_code', '?'),
            preview,
        )
        return {
            'response_code': 'NON_JSON',
            'response_text': (
                f"Réponse PayDunya invalide "
                f"(HTTP {getattr(response, 'status_code', '?')})"
            ),
        }


class PayDunyaService:
    """Service pour interagir avec l'API PayDunya."""
    NEEDS_OPERATOR_SELECTION = False  # Page hébergée → pas de sélecteur IvoirPass

    @classmethod
    def verify_webhook_signature(cls, request):
        """Vérifie le hash SHA-512 du webhook PayDunya."""
        import hashlib
        import hmac
        import json

        try:
            body = json.loads(request.body)
        except json.JSONDecodeError:
            return False

        received_hash = body.get('hash', '') or body.get('data', {}).get('hash', '')
        if not received_hash:
            return False

        expected_hash = hashlib.sha512(
            settings.PAYDUNYA_MASTER_KEY.encode('utf-8')
        ).hexdigest()

        return hmac.compare_digest(received_hash, expected_hash)

    @classmethod
    def get_headers(cls):
        """
        Headers HTTP envoyés à l'API PayDunya.

        ⚠️ Le User-Agent est OBLIGATOIRE : sans lui, Cloudflare (le
        pare-feu de PayDunya) bloque les requêtes depuis les IPs
        datacenter (VPS, cloud) avec un 403 "Attention Required!".

        Le Accept: application/json aide aussi à garantir que PayDunya
        renvoie du JSON et non une page HTML d'erreur.
        """
        return {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'IvoirPass/1.0 (+https://ivoirpass.com)',
            'PAYDUNYA-MASTER-KEY': settings.PAYDUNYA_MASTER_KEY,
            'PAYDUNYA-PRIVATE-KEY': settings.PAYDUNYA_PRIVATE_KEY,
            'PAYDUNYA-TOKEN': settings.PAYDUNYA_TOKEN,
        }

    @classmethod
    def create_invoice(cls, order, request):
        """
        Crée une facture PayDunya pour une commande de billets et renvoie
        l'URL de paiement hébergée sur laquelle rediriger l'acheteur
        (méthode par redirection — l'acheteur paie sur le site PayDunya,
        pas sur IvoirPass directement).

        Returns:
            dict : {'success': bool, 'token': str, 'payment_url': str}
                   ou {'success': False, 'error': str} en cas d'échec.
        """
        # ── Validation du montant minimum (contrainte PayDunya live) ──
        # En mode live, PayDunya refuse les montants < 200 FCFA avec un
        # message peu clair ("Invalid Total Amount"). On intercepte ici
        # pour retourner une erreur explicite à l'utilisateur.
        # En mode test, pas de contrainte (le sandbox accepte tout).
        PAYDUNYA_MIN_AMOUNT_LIVE = 200
        if settings.PAYDUNYA_MODE == 'live':
            try:
                total_int = int(order.total)
            except (TypeError, ValueError):
                return {
                    'success': False,
                    'error': "Montant de commande invalide.",
                }
            if total_int < PAYDUNYA_MIN_AMOUNT_LIVE:
                return {
                    'success': False,
                    'error': (
                        f"Le montant minimum de paiement est de "
                        f"{PAYDUNYA_MIN_AMOUNT_LIVE} FCFA. "
                        f"Votre commande fait {total_int} FCFA."
                    ),
                }

        base_url    = settings.PAYDUNYA_BASE_URL
        return_url  = f"{base_url}/paiements/retour/{order.order_number}/"
        cancel_url  = f"{base_url}/paiements/annulation/{order.order_number}/"
        webhook_url = f"{base_url}/paiements/webhook/"

        items = {}
        for i, item in enumerate(order.items.all(), start=1):
            items[f"item_{i}"] = {
                "name":        item.ticket_type.name,
                "quantity":    item.quantity,
                "unit_price":  str(item.unit_price),
                "total_price": str(item.unit_price * item.quantity),
                "description": f"Billet {item.ticket_type.event.title}",
            }

        payload = {
            "store": {
                "name":        "IvoirPass",
                "tagline":     "Billetterie événementielle",
                "website_url": base_url,
            },
            "invoice": {
                "items": items,
                "total_amount": str(int(order.total)),
                "description":  f"Commande {order.order_number}",
            },
            "actions": {
                "cancel_url":   cancel_url,
                "return_url":   return_url,
                "callback_url": webhook_url,
            },
            "custom_data": {
                "order_number": order.order_number,
                "buyer_email":  order.buyer.email,
            }
        }

        try:
            response = requests.post(
                settings.PAYDUNYA_API_BASE + '/checkout-invoice/create',
                json=payload,
                headers=cls.get_headers(),
                timeout=30,
            )
            data = _safe_json(response, 'create_invoice')

            if data.get('response_code') == '00':
                return {
                    'success':     True,
                    'token':       data['token'],
                    'payment_url': data['response_text'],
                }
            else:
                logger.error(f"Échec création facture PayDunya : {data}")
                return {
                    'success': False,
                    'error':   data.get('response_text', 'Erreur PayDunya inconnue'),
                }

        except Exception as e:
            logger.error(f"Erreur connexion PayDunya (create_invoice) : {e}")
            return {'success': False, 'error': str(e)}

    DISBURSEMENT_MODES = {
        'wave': 'wave-ci',
        'orange_money': 'orange-money-ci',
        'mtn_momo': 'mtn-ci',
        'moov': 'moov-ci',
    }

    @staticmethod
    def _detect_scope(order):
        """
        Détecte si la commande est boutique (GuestProductOrder/ProductOrder)
        ou billets (GuestOrder/Order).
        Retourne (scope, prefix_url).
        """
        cls_name = order.__class__.__name__
        if 'Product' in cls_name:
            return 'boutique', '/boutique/guest'
        return 'billets', '/billets/guest'

    @classmethod
    def create_guest_invoice(cls, order, request, network=None):
        """
        Crée une facture PayDunya pour une commande invité (billets OU boutique).
        Retourne le format normalisé commun aux providers.
        """
        PAYDUNYA_MIN_AMOUNT_LIVE = 200
        if settings.PAYDUNYA_MODE == 'live':
            try:
                total_int = int(order.total)
            except (TypeError, ValueError):
                return {
                    'success': False,
                    'error': "Montant invalide.",
                    'provider_reference': '',
                    'payment_url': '',
                    'raw': {},
                }
            if total_int < PAYDUNYA_MIN_AMOUNT_LIVE:
                return {
                    'success': False,
                    'error': (
                        f"Montant minimum {PAYDUNYA_MIN_AMOUNT_LIVE} FCFA "
                        f"(votre commande : {total_int} FCFA)."
                    ),
                    'provider_reference': '',
                    'payment_url': '',
                    'raw': {},
                }

        base_url = settings.PAYDUNYA_BASE_URL.rstrip('/')
        scope, prefix = cls._detect_scope(order)

        return_url = f"{base_url}{prefix}/retour/{order.access_token}/"
        cancel_url = f"{base_url}{prefix}/annulation/{order.access_token}/"
        webhook_url = f"{base_url}{prefix}/webhook/"

        if scope == 'billets':
            items = {}
            for i, item in enumerate(
                order.guest_items.select_related('ticket_type__event'), start=1,
            ):
                items[f"item_{i}"] = {
                    "name": item.ticket_type.name,
                    "quantity": item.quantity,
                    "unit_price": str(item.unit_price),
                    "total_price": str(item.subtotal),
                    "description": f"Billet {item.ticket_type.event.title}",
                }
            store_name = "IvoirPass"
            store_tagline = "Votre billetterie ivoirienne"
            description = f"Billets IvoirPass — {order.order_number}"
            custom_data = {
                "guest_order_number": order.order_number,
                "buyer_email": order.email,
                "buyer_name": order.buyer_name,
            }
        else:  # boutique
            items = {
                "item_1": {
                    "name": order.product.name,
                    "quantity": order.quantity,
                    "unit_price": str(order.unit_price),
                    "total_price": str(order.subtotal),
                    "description": order.product.get_product_type_display(),
                }
            }
            store_name = "IvoirPass Boutique"
            store_tagline = "Culture ivoirienne"
            description = f"Commande boutique {order.order_number}"
            custom_data = {
                "guest_store_order_number": order.order_number,
                "buyer_email": order.email,
                "buyer_name": order.buyer_name,
            }

        payload = {
            "store": {
                "name": store_name,
                "tagline": store_tagline,
                "website_url": base_url,
            },
            "invoice": {
                "items": items,
                "taxes": {},
                "total_amount": str(int(order.total)),
                "description": description,
            },
            "actions": {
                "cancel_url": cancel_url,
                "return_url": return_url,
                "callback_url": webhook_url,
            },
            "custom_data": custom_data,
        }

        try:
            response = requests.post(
                settings.PAYDUNYA_API_BASE + '/checkout-invoice/create',
                json=payload,
                headers=cls.get_headers(),
                timeout=30,
            )
            data = _safe_json(response, 'create_guest_invoice')
            if data.get('response_code') == '00':
                return {
                    'success': True,
                    'provider_reference': data['token'],
                    'payment_url': data['response_text'],
                    'raw': data,
                    'error': None,
                }
            logger.error("Échec création facture PayDunya (guest %s) : %s", scope, data)
            return {
                'success': False,
                'error': data.get('response_text', 'Erreur PayDunya inconnue'),
                'provider_reference': '',
                'payment_url': '',
                'raw': data,
            }
        except Exception as e:
            logger.error("Erreur connexion PayDunya (guest %s) : %s", scope, e)
            return {
                'success': False,
                'error': str(e),
                'provider_reference': '',
                'payment_url': '',
                'raw': {},
            }

    @classmethod
    def parse_webhook(cls, request):
        """
        Extrait et normalise le payload PayDunya.
        Gère les deux clés custom_data : guest_order_number (billets)
        ET guest_store_order_number (boutique).
        """
        import json as _json
        try:
            data = _json.loads(request.body)
        except Exception:
            return {
                'order_number': '',
                'provider_reference': '',
                'status': 'unknown',
                'raw': {},
            }

        invoice_data = data.get('data', {}) or {}
        custom_data = invoice_data.get('custom_data', {}) or {}
        raw_status = invoice_data.get('invoice', {}).get('status', '')
        token = invoice_data.get('invoiceToken', '') or data.get('token', '')

        status_map = {
            'completed': 'completed',
            'cancelled': 'failed',
            'pending': 'pending',
        }

        order_number = (
            custom_data.get('guest_order_number')
            or custom_data.get('guest_store_order_number', '')
        )

        return {
            'order_number': order_number,
            'provider_reference': token,
            'status': status_map.get(raw_status, 'pending'),
            'raw': data,
        }

    @classmethod
    def _disbursement_headers(cls):
        return cls.get_headers()

    @classmethod
    def _disbursement_callback_url(cls):
        return f"{settings.PAYDUNYA_BASE_URL.rstrip('/')}/dashboard/reversement/paydunya/webhook/"

    @classmethod
    def create_disbursement(cls, withdrawal):
        "Crée une facture de décaissement PayDunya."
        mode = cls.DISBURSEMENT_MODES.get(withdrawal.payout_method)
        if not mode:
            return {'success': False, 'error': 'Méthode Mobile Money non supportée'}
        phone = ''.join(ch for ch in withdrawal.payout_phone if ch.isdigit())
        if phone.startswith('225'):
            phone = phone[3:]
        payload = {
            'account_alias': phone,
            'amount': int(withdrawal.amount_net or withdrawal.amount),
            'withdraw_mode': mode,
            'callback_url': cls._disbursement_callback_url(),
        }
        try:
            response = requests.post(
                f"{settings.PAYDUNYA_DISBURSEMENT_API_BASE.rstrip('/')}/disburse/get-invoice",
                json=payload,
                headers=cls._disbursement_headers(),
                timeout=30,
            )
            data = _safe_json(response, 'create_disbursement')
            if data.get('response_code') == '00' and data.get('disburse_token'):
                return {'success': True, 'token': data['disburse_token'], 'status': 'created'}
            return {'success': False, 'error': data.get('response_text', 'Erreur PayDunya lors de la création du payout')}
        except Exception as exc:
            logger.exception('Erreur création payout PayDunya pour %s', withdrawal.reference)
            return {'success': False, 'error': str(exc)}

    @classmethod
    def submit_disbursement(cls, token, disburse_id):
        try:
            response = requests.post(
                f"{settings.PAYDUNYA_DISBURSEMENT_API_BASE.rstrip('/')}/disburse/submit-invoice",
                json={'disburse_invoice': token, 'disburse_id': disburse_id},
                headers=cls._disbursement_headers(),
                timeout=30,
            )
            data = _safe_json(response, 'submit_disbursement')
            return {
                'success': data.get('response_code') == '00',
                'status': (data.get('status') or ('success' if data.get('response_code') == '00' and 'pending' not in str(data.get('response_text','')).lower() else 'pending')).lower(),
                'transaction_id': data.get('transaction_id', ''),
                'provider_ref': data.get('provider_ref', ''),
                'response_text': data.get('response_text', ''),
                'error': data.get('response_text', 'Erreur PayDunya'),
            }
        except Exception as exc:
            logger.exception('Erreur submit payout PayDunya %s', disburse_id)
            return {'success': False, 'status': 'unknown', 'error': str(exc)}

    @classmethod
    def check_disbursement_status(cls, token):
        try:
            response = requests.post(
                f"{settings.PAYDUNYA_DISBURSEMENT_API_BASE.rstrip('/')}/disburse/check-status",
                json={'disburse_invoice': token},
                headers=cls._disbursement_headers(),
                timeout=30,
            )
            data = _safe_json(response, 'check_disbursement_status')
            return {
                'success': data.get('response_code') == '00',
                'status': (data.get('status') or 'failed').lower(),
                'transaction_id': data.get('transaction_id', ''),
                'disburse_tx_id': data.get('disburse_tx_id', ''),
                'response_text': data.get('response_text', ''),
                'error': data.get('response_text', 'Erreur PayDunya'),
            }
        except Exception as exc:
            logger.exception('Erreur check status payout PayDunya')
            return {'success': False, 'status': 'unknown', 'error': str(exc)}

    @classmethod
    def parse_disbursement_callback(cls, request):
        import json
        try:
            return json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    @classmethod
    def verify_disbursement_callback(cls, payload):
        import hashlib, hmac
        received = payload.get('hash', '')
        expected = hashlib.sha512(settings.PAYDUNYA_MASTER_KEY.encode('utf-8')).hexdigest()
        return bool(received) and hmac.compare_digest(received, expected)

    @classmethod
    def verify_payment(cls, token):
        """
        Vérifie le statut d'un paiement PayDunya.
        """
        # ✅ MODE TEST : Accepter les tokens "test_" UNIQUEMENT en mode test
        if token and token.startswith('test_'):
            if settings.PAYDUNYA_MODE == 'test':
                logger.warning(
                    f"⚠️ MODE TEST : paiement 'test_' accepté sans vérification "
                    f"({token}). En production ce comportement est INTERDIT."
                )
                return {
                    'success': True,
                    'status': 'completed',
                    'message': 'Test payment successful'
                }
            else:
                logger.warning(f"Token test_ rejeté en mode production: {token}")
                return {
                    'success': False,
                    'status': 'failed',
                    'message': 'Test tokens not allowed in production'
                }

        try:
            url = f"{settings.PAYDUNYA_API_BASE}/checkout-invoice/confirm/{token}"
            headers = cls.get_headers()

            response = requests.get(url, headers=headers, timeout=30)
            # ⚠️ On ne fait PAS raise_for_status() : Cloudflare peut renvoyer
            # un 403 HTML, on veut logger la vraie réponse avant d'échouer.
            data = _safe_json(response, 'verify_payment')

            if data.get('response_code') == '00':
                # ⚠️ PayDunya /confirm renvoie un format À PLAT
                # (pas de wrapper 'data' contrairement à create_invoice).
                # On accepte les 2 formats par sécurité.
                payload = data.get('data') if isinstance(data.get('data'), dict) else data

                status = payload.get('status', '')
                invoice = payload.get('invoice', {})
                custom_data = payload.get('custom_data', {})
                customer = payload.get('customer', {})

                return {
                    'success': True,
                    'status': status,
                    'invoice': invoice,
                    'custom_data': custom_data,
                    'customer': customer,
                    'data': payload,
                }
            else:
                return {
                    'success': False,
                    'status': 'failed',
                    'message': data.get('response_text', 'Erreur PayDunya'),
                }

        except Exception as e:
            logger.error(f"Erreur vérification PayDunya: {e}")
            return {
                'success': False,
                'status': 'error',
                'message': str(e),
            }