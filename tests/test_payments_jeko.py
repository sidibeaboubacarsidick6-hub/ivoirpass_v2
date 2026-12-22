"""Tests unitaires Jeko (mockés)."""
import hashlib
import hmac
import json
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, override_settings

from apps.payments.jeko import JekoService


@override_settings(
    JEKO_API_KEY='key_test',
    JEKO_API_KEY_ID='kid_test',
    JEKO_STORE_ID='store_test',
    JEKO_BASE_URL='https://api.jeko.africa',
    JEKO_WEBHOOK_SECRET='whsec_test',
    JEKO_PAYMENT_METHOD='jeko',
    SITE_URL='https://ivoirpass.com',
)
class JekoServiceTests(TestCase):

    def _make_order(self, total=200):
        order = MagicMock()
        order.total = Decimal(str(total))
        order.order_number = 'IP-2026-TEST'
        order.access_token = 'tok-abc'
        order.email = 'jean@test.com'
        order.buyer_name = 'Jean Dupont'
        # Détection billets
        order.__class__.__name__ = 'GuestOrder'
        return order

    @patch('apps.payments.jeko.requests.post')
    def test_create_invoice_redirect_url(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 201
        mock_resp.json.return_value = {
            'id': 'pay_xyz',
            'redirectUrl': 'https://checkout.jeko.africa/pay_xyz',
        }
        mock_post.return_value = mock_resp

        order = self._make_order(total=200)
        result = JekoService.create_invoice(order, None)

        self.assertTrue(result['success'])
        self.assertEqual(result['provider_reference'], 'pay_xyz')
        self.assertEqual(result['payment_url'],
                         'https://checkout.jeko.africa/pay_xyz')

        # Payload : montant en centimes
        args, kwargs = mock_post.call_args
        self.assertEqual(kwargs['json']['amountCents'], 20000)
        self.assertEqual(kwargs['json']['currency'], 'XOF')
        self.assertEqual(kwargs['json']['storeId'], 'store_test')

    @patch('apps.payments.jeko.requests.post')
    def test_create_invoice_boutique_urls(self, mock_post):
        """Boutique : success = /retour/, error = page produit."""
        mock_resp = MagicMock()
        mock_resp.status_code = 201
        mock_resp.json.return_value = {
            'id': 'pay_store', 'redirectUrl': 'https://x',
        }
        mock_post.return_value = mock_resp

        class GuestProductOrder:
            total = Decimal('5000')
            order_number = 'ST-2026-XYZ'
            access_token = 'tok-store'
            email = 'a@b.com'
            buyer_name = 'A B'
            product = MagicMock(slug='mon-produit')

        order = GuestProductOrder()
        JekoService.create_invoice(order, None)

        args, kwargs = mock_post.call_args
        data = kwargs['json']['paymentDetails']['data']

        # ✅ success = page de retour paiement (inchangé)
        self.assertIn('/boutique/guest/', data['successUrl'])

        # ✅ error = page produit (nouveau comportement)
        self.assertIn('/boutique/mon-produit/', data['errorUrl'])
    @patch('apps.payments.jeko.requests.post')
    def test_create_invoice_rejects_non_multiple_100(self, mock_post):
        order = self._make_order(total=Decimal('10.33'))
        result = JekoService.create_invoice(order, None)
        self.assertFalse(result['success'])
        mock_post.assert_not_called()

    @patch('apps.payments.jeko.requests.get')
    def test_verify_payment_success(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'data': {'status': 'success', 'amountCents': 20000},
        }
        mock_get.return_value = mock_resp

        result = JekoService.verify_payment('pay_xyz')
        self.assertTrue(result['success'])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['amount'], 200)  # converti en XOF

    @patch('apps.payments.jeko.requests.get')
    def test_verify_payment_failed(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'data': {'status': 'error', 'amountCents': 20000},
        }
        mock_get.return_value = mock_resp

        result = JekoService.verify_payment('pay_xyz')
        self.assertFalse(result['success'])
        self.assertEqual(result['status'], 'failed')

    def test_verify_webhook_signature_valid(self):
        body = json.dumps({'event': 'TRANSACTION_COMPLETED'}).encode()
        sig = hmac.new(
            b'whsec_test', body, hashlib.sha256
        ).hexdigest()

        req = MagicMock()
        req.body = body
        req.headers = {'Jeko-Signature': sig}
        self.assertTrue(JekoService.verify_webhook_signature(req))

    def test_verify_webhook_signature_invalid(self):
        req = MagicMock()
        req.body = b'{}'
        req.headers = {'Jeko-Signature': 'deadbeef'}
        self.assertFalse(JekoService.verify_webhook_signature(req))

    def test_parse_webhook_success(self):
        body = json.dumps({
            'event': 'TRANSACTION_COMPLETED',
            'data': {
                'id': 'pay_xyz',
                'status': 'success',
                'amountCents': 20000,
                'transactionDetails': {'reference': 'IP-2026-TEST-abc123'},
            },
        }).encode()

        req = MagicMock()
        req.body = body
        req.headers = {'Jeko-Event': 'TRANSACTION_COMPLETED'}

        data = JekoService.parse_webhook(req)
        # ⚠️ Nouveau contrat : order_number est vide
        # (la commande est retrouvée via Payment.provider_reference dans la vue webhook)
        self.assertEqual(data['order_number'], '')
        self.assertEqual(data['provider_reference'], 'pay_xyz')
        self.assertEqual(data['status'], 'completed')




    @patch('apps.payments.jeko.requests.post')
    def test_create_invoice_billets_error_returns_to_event_page(self, mock_post):
        """Billets : errorUrl pointe sur la page événement (pas confirmation)."""
        mock_resp = MagicMock()
        mock_resp.status_code = 201
        mock_resp.json.return_value = {
            'id': 'pay_ticket', 'redirectUrl': 'https://x',
        }
        mock_post.return_value = mock_resp

        # Simule un GuestOrder avec 1 item lié à un événement slug 'mon-event'
        order = MagicMock()
        order.total = Decimal('5000')
        order.order_number = 'IP-2026-EVT'
        order.access_token = 'tok-evt'
        order.email = 'a@b.com'
        order.buyer_name = 'A B'
        order.__class__.__name__ = 'GuestOrder'

        item = MagicMock()
        item.ticket_type.event.slug = 'mon-event'
        order.guest_items.select_related.return_value.first.return_value = item

        JekoService.create_invoice(order, None)

        args, kwargs = mock_post.call_args
        data = kwargs['json']['paymentDetails']['data']

        self.assertIn('/billets/guest/', data['successUrl'])
        self.assertIn('/evenements/mon-event/', data['errorUrl'])