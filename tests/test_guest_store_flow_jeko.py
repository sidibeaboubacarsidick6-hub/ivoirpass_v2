"""
Tests du flux boutique avec Jeko (provider actif via override_settings).
"""
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import CustomUser
from apps.payments.models import Payment
from apps.store.models import ProductCategory, Product, GuestProductOrder


@override_settings(
    PAYMENT_PROVIDER='jeko',
    JEKO_API_KEY='key_test',
    JEKO_API_KEY_ID='kid_test',
    JEKO_STORE_ID='store_test',
    JEKO_BASE_URL='https://api.jeko.africa',
    JEKO_WEBHOOK_SECRET='whsec_test',
    JEKO_PAYMENT_METHOD='jeko',
    SITE_URL='https://ivoirpass.com',
    PAYDUNYA_BASE_URL='https://ivoirpass.com',
)
class JekoStoreFlowTests(TestCase):

    def setUp(self):
        seller = CustomUser.objects.create_user(
            email='seller-jeko@test.com', password='Pass123!',
            role='organizer', is_organizer_verified=True,
        )
        cat = ProductCategory.objects.create(name='Jeko Cat', slug='jeko-cat')
        self.product = Product.objects.create(
            seller=seller, category=cat, name='Produit Jeko',
            description='desc', product_type=Product.ProductType.DIGITAL,
            price=Decimal('5000'), commission_rate=Decimal('10'),
            status=Product.Status.PUBLISHED,
        )
        self.order = GuestProductOrder.objects.create(
            first_name='A', last_name='B', email='a@b.com',
            product=self.product, quantity=1,
            unit_price=Decimal('5000'), subtotal=Decimal('5000'),
            total=Decimal('5000'),
            delivery_method=GuestProductOrder.DeliveryMethod.DOWNLOAD,
            status=GuestProductOrder.Status.PENDING,
        )

    @patch('apps.payments.jeko.requests.post')
    def test_initiate_cree_payment_jeko_et_redirige(self, mock_post):
        mock_post.return_value = MagicMock(
            status_code=201,
            json=lambda: {
                'id': 'jeko_pay_xyz',
                'redirectUrl': 'https://checkout.jeko.africa/pay_xyz',
            },
        )
        url = reverse('store:guest_payment', kwargs={'access_token': self.order.access_token})
        # ⚠️ Ajout : ?method=wave (sélecteur d'opérateur)
        response = self.client.get(f"{url}?method=wave")

        self.assertEqual(response.status_code, 302)
        self.assertIn('checkout.jeko.africa', response.url)

        payment = Payment.objects.get(guest_product_order=self.order)
        self.assertEqual(payment.provider, 'jeko')
        self.assertEqual(payment.provider_reference, 'jeko_pay_xyz')
        # Legacy PayDunya field doit rester vide pour Jeko
        self.assertEqual(payment.paydunya_token, '')

    def test_initiate_sans_method_affiche_selecteur(self):
        """Sans ?method → page de sélection des opérateurs."""
        url = reverse('store:guest_payment', kwargs={'access_token': self.order.access_token})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'store/choose_operator.html')
        self.assertContains(response, 'Wave')
        self.assertContains(response, 'Orange')

    def test_initiate_method_invalide_affiche_selecteur(self):
        """?method=xxx invalide → page de sélection (sécurité)."""
        url = reverse('store:guest_payment', kwargs={'access_token': self.order.access_token})
        response = self.client.get(f"{url}?method=xxx")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'store/choose_operator.html')