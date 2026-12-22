"""
IvoirPass V2 — Vues de la boutique culturelle
"""
from django.core.cache import cache
from django_ratelimit.decorators import ratelimit
import os
import json
import logging
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, F
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from .models import Product, ProductCategory, ProductOrder, DownloadLink
from .models import GuestProductOrder, GuestDownloadLink
from .forms import ProductForm
from apps.dashboard.models import AuditLog
from apps.dashboard.services import log_action, get_client_ip

logger = logging.getLogger(__name__)


# ============================================================
# ✅ CORRECTIF AUDIT — H-2 : confirmation boutique invité robuste
# face à un stock devenu insuffisant entre la création de la
# commande et la confirmation du paiement.
# ============================================================
def _confirm_guest_product_order_safely(order, token, raw_data, source, provider_name='paydunya'):
    """Confirme une commande boutique invité en tenant compte du provider."""
    try:
        newly_confirmed = order.mark_as_paid(
            payment_method=provider_name,
            payment_reference=token,
        )
    except ValueError as e:
        logger.error(
            f"[H-2] Commande boutique invité {order.order_number} payée chez "
            f"{provider_name} mais non confirmable ({source}) : {e}"
        )
        log_action(
            action=AuditLog.Action.PAYMENT_PAID_STOCK_UNAVAILABLE,
            description=(
                f"Paiement {provider_name} encaissé pour la commande boutique invité "
                f"{order.order_number}, mais confirmation impossible ({source}) : "
                f"stock produit insuffisant. Intervention manuelle requise "
                f"(remboursement ou réapprovisionnement)."
            ),
            model_name='GuestProductOrder', object_id=order.order_number,
            metadata={
                'provider': provider_name,
                'provider_reference': token,
                'amount': str(order.total),
                'product': order.product.name,
                'quantity': order.quantity,
                'error': str(e)[:200],
            },
        )
        _alert_admins_stock_conflict(order, token)
        return False, True

    if newly_confirmed:
        from apps.payments.models import Payment
        Payment.objects.filter(guest_product_order=order).update(
            status=Payment.Status.COMPLETED,
            raw_response=raw_data,
            completed_at=timezone.now(),
        )
        log_action(
            action=AuditLog.Action.PAYMENT_SUCCESS,
            description=f"Paiement confirmé ({source}) pour la commande boutique invité {order.order_number}",
            model_name='GuestProductOrder', object_id=order.order_number,
            metadata={'provider': provider_name, 'amount': str(order.total)},
        )
    return newly_confirmed, False


def _alert_admins_stock_conflict(order, token):
    """..."""
    try:
        from django.conf import settings
        from django.core.mail import send_mail
        from apps.accounts.models import CustomUser

        admins = CustomUser.objects.filter(
            role=CustomUser.Role.ADMIN, is_active=True, notify_email=True,
        )
        recipient_list = list(admins.values_list('email', flat=True))
        if not recipient_list:
            logger.warning("[H-2] Conflit stock/paiement mais aucun admin à notifier (notify_email=False ?)")
            return

        send_mail(
            subject=f"[IvoirPass] ⚠️ Payé mais stock indisponible — {order.order_number}",
            message=(
                f"La commande boutique invité {order.order_number} a été payée "
                f"({order.total} XOF, token PayDunya {token}) mais ne peut pas être "
                f"confirmée : stock insuffisant pour « {order.product.name} ».\n\n"
                f"Action requise : rembourser le client ou réapprovisionner puis "
                f"confirmer manuellement depuis le back-office.\n\n"
                f"Client : {order.buyer_name} <{order.email}>"
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipient_list,
            fail_silently=True,
        )
    except Exception as e:
        logger.error(f"[H-2] Échec envoi alerte conflit stock/paiement pour {order.order_number}: {e}")


# ============================================
# VUES PUBLIQUES
# ============================================

def store_list(request):
    """Boutique publique — liste de tous les produits."""
    query = request.GET.get('q', '')
    category_slug = request.GET.get('category', '')
    product_type = request.GET.get('type', '')
    sort = request.GET.get('sort', '-created_at')
    page_number = request.GET.get('page', 1)

    cache_key = f'store_list_{query}_{category_slug}_{product_type}_{sort}_page_{page_number}'
    cached_data = cache.get(cache_key)

    if cached_data is not None:
        return render(request, 'store/list.html', cached_data)

    products = Product.objects.filter(
        status=Product.Status.PUBLISHED
    ).select_related('category', 'seller')

    if query:
        products = products.filter(
            Q(name__icontains=query)         |
            Q(author__icontains=query)       |
            Q(description__icontains=query)  |
            Q(tags__icontains=query)
        )

    if category_slug:
        products = products.filter(category__slug=category_slug)

    if product_type:
        products = products.filter(product_type=product_type)

    if sort in ['-created_at', 'price', '-price', '-sold_count']:
        products = products.order_by(sort)

    paginator   = Paginator(products, 12)
    page_obj    = paginator.get_page(page_number)

    categories = ProductCategory.objects.filter(is_active=True)

    context = {
        'page_obj':     page_obj,
        'categories':   categories,
        'query':        query,
        'category_slug': category_slug,
        'product_type': product_type,
        'sort':         sort,
        'total':        paginator.count,
        'product_types': Product.ProductType.choices,
    }

    cache.set(cache_key, context, 300)
    return render(request, 'store/list.html', context)


def store_detail(request, slug):
    """Page détail d'un produit."""
    product = get_object_or_404(
        Product.objects.select_related('category', 'seller'),
        slug=slug,
        status=Product.Status.PUBLISHED
    )

    similar = Product.objects.filter(
        status=Product.Status.PUBLISHED,
        category=product.category
    ).exclude(pk=product.pk).order_by('-sold_count')[:4]

    already_purchased = False
    download_links    = []
    if request.user.is_authenticated:
        order = ProductOrder.objects.filter(
            buyer=request.user,
            product=product,
            status=ProductOrder.Status.PAID
        ).first()
        if order:
            already_purchased = True
            download_links    = order.download_links.filter(
                expires_at__gt=timezone.now()
            )

    return render(request, 'store/detail.html', {
        'product':           product,
        'similar':           similar,
        'already_purchased': already_purchased,
        'download_links':    download_links,
    })


@login_required
def my_orders(request):
    """Redirect vers l'accueil (achat "avec compte" retiré, audit H-3)."""
    return redirect('home')


@login_required
def download_file(request, token):
    """Redirect vers l'accueil (achat "avec compte" retiré, audit H-3)."""
    return redirect('home')


# ============================================
# VUES VENDEUR
# ============================================

def seller_required(view_func):
    @login_required
    def wrapper(request, *args, **kwargs):
        if not (request.user.is_organizer or request.user.is_platform_admin):
            messages.error(
                request,
                "Cette section est réservée aux vendeurs."
            )
            return redirect('store:list')
        return view_func(request, *args, **kwargs)
    return wrapper


@seller_required
def my_products(request):
    """Liste des produits du vendeur."""
    products = Product.objects.filter(
        seller=request.user
    ).order_by('-created_at')

    stats = {
        'total':     products.count(),
        'published': products.filter(
            status=Product.Status.PUBLISHED
        ).count(),
        'total_sold': sum(p.sold_count for p in products),
    }

    return render(request, 'store/my_products.html', {
        'products': products,
        'stats':    stats,
    })


@seller_required
def product_stats(request, slug):
    """Statistiques detaillees d'un produit boutique."""
    from decimal import Decimal
    from django.db.models import Sum
    from datetime import timedelta

    product = get_object_or_404(Product, slug=slug, seller=request.user)

    orders = GuestProductOrder.objects.filter(
        product=product, status=GuestProductOrder.Status.PAID
    ).order_by('-paid_at')

    gross_revenue = orders.aggregate(t=Sum('subtotal'))['t'] or 0
    units_sold    = orders.aggregate(t=Sum('quantity'))['t'] or 0

    commission_rate = Decimal(str(product.commission_rate)) / Decimal('100')
    gross_decimal   = Decimal(str(gross_revenue))
    commission      = gross_decimal * commission_rate
    net_revenue     = gross_decimal - commission

    format_stats = []
    for method_value, method_label in GuestProductOrder.DeliveryMethod.choices:
        method_orders = orders.filter(delivery_method=method_value)
        count = method_orders.count()
        if count:
            format_stats.append({
                'label':   method_label,
                'count':   count,
                'revenue': method_orders.aggregate(t=Sum('subtotal'))['t'] or 0,
            })

    download_links  = GuestDownloadLink.objects.filter(product=product)
    downloads_used  = download_links.aggregate(t=Sum('download_count'))['t'] or 0
    downloads_total = download_links.aggregate(t=Sum('max_downloads'))['t'] or 0

    recent_orders = orders[:20]

    sales_timeline = []
    today = timezone.now().date()
    for i in range(29, -1, -1):
        day = today - timedelta(days=i)
        day_qty = orders.filter(paid_at__date=day).aggregate(t=Sum('quantity'))['t'] or 0
        sales_timeline.append({'date': day.strftime('%d/%m'), 'qty': day_qty})

    return render(request, 'store/product_stats.html', {
        'product':          product,
        'gross_revenue':    gross_revenue,
        'commission':       commission,
        'net_revenue':      net_revenue,
        'units_sold':       units_sold,
        'orders_count':     orders.count(),
        'format_stats':     format_stats,
        'downloads_used':   downloads_used,
        'downloads_total':  downloads_total,
        'recent_orders':    recent_orders,
        'sales_timeline':   sales_timeline,
    })


@seller_required
def product_buyers(request, slug):
    """Liste des acheteurs d'un produit."""
    product = get_object_or_404(Product, slug=slug, seller=request.user)

    orders = GuestProductOrder.objects.filter(
        product=product, status=GuestProductOrder.Status.PAID
    ).order_by('-paid_at')

    search = request.GET.get('q', '').strip()
    delivery_filter = request.GET.get('delivery', '').strip()

    if search:
        orders = orders.filter(
            Q(first_name__icontains=search) | Q(last_name__icontains=search) |
            Q(email__icontains=search) | Q(phone__icontains=search) |
            Q(order_number__icontains=search)
        )

    if delivery_filter:
        orders = orders.filter(delivery_method=delivery_filter)

    return render(request, 'store/product_buyers.html', {
        'product': product,
        'orders': orders,
        'search': search,
        'delivery_filter': delivery_filter,
        'total_count': orders.count(),
    })


@seller_required
def export_product_buyers_csv(request, slug):
    """Exporte la liste des acheteurs d'un produit en CSV."""
    import csv

    product = get_object_or_404(Product, slug=slug, seller=request.user)
    orders = GuestProductOrder.objects.filter(
        product=product, status=GuestProductOrder.Status.PAID
    ).order_by('-paid_at')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="acheteurs_{product.slug}.csv"'
    response.write('\ufeff')
    writer = csv.writer(response)
    writer.writerow(['Commande', 'Nom', 'Email', 'Téléphone', 'Format', 'Qté', 'Montant', 'Date'])
    for order in orders:
        writer.writerow([
            order.order_number, order.buyer_name, order.email, order.phone,
            order.get_delivery_method_display(), order.quantity,
            int(order.total), order.paid_at.strftime('%d/%m/%Y %H:%M') if order.paid_at else '',
        ])

    log_action(
        action=AuditLog.Action.EXPORT,
        description=f"Export CSV des acheteurs — {product.name}",
        user=request.user, model_name='GuestProductOrder',
        metadata={'product': product.name, 'count': orders.count()},
        ip_address=get_client_ip(request),
    )
    return response


@seller_required
def product_create(request):
    """Créer un nouveau produit."""
    form = ProductForm()

    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            product        = form.save(commit=False)
            product.seller = request.user

            # ── Garde-fou KYC : publication d'un produit payant ──────
            if (
                product.status == Product.Status.PUBLISHED
                and not request.user.is_organizer_verified
            ):
                messages.error(
                    request,
                    "✅ Rendez-vous dans votre espace compte, cliquez sur "
                    "« Mon profil », cliquez sur « Organisation », "
                    "« Complétez mon profil organisateur », puis dans "
                    "« Vérifications KYC » téléchargez votre CNI et cliquez "
                    "sur « Enregistrer » pour terminer.\n"
                    "✅ Une fois confirmé, vous pourrez publier des produits "
                    "payants.",
                    extra_tags='danger kyc-persistent',
                )
                return render(request, 'store/product_form.html', {
                    'form': form,
                    'action': 'Créer',
                })

            product.save()
            messages.success(
                request,
                f"Produit « {product.name} » créé avec succès !"
            )
            return redirect('store:my_products')
        else:
            # Log côté serveur pour diagnostiquer les cas où le client
            # ne voit pas l'erreur (bug d'affichage du template).
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(
                f"[product_create] form invalide pour user={request.user.email} — "
                f"erreurs={form.errors.as_json()}"
            )
            messages.error(request, "Veuillez corriger les erreurs.")

    return render(request, 'store/product_form.html', {
        'form': form,
        'action': 'Créer',
    })


@seller_required
def product_edit(request, slug):
    """Modifier un produit existant."""
    product = get_object_or_404(
        Product, slug=slug, seller=request.user
    )
    form = ProductForm(instance=product)

    if request.method == 'POST':
        form = ProductForm(
            request.POST, request.FILES, instance=product
        )
        if form.is_valid():
            # ── Garde-fou KYC : passage à PUBLISHED ──────────────────
            product_candidate = form.save(commit=False)

            if (
                product_candidate.status == Product.Status.PUBLISHED
                and not request.user.is_organizer_verified
            ):
                messages.error(
                    request,
                    "✅ Rendez-vous dans votre espace compte, cliquez sur "
                    "« Mon profil », cliquez sur « Organisation », "
                    "« Complétez mon profil organisateur », puis dans "
                    "« Vérifications KYC » téléchargez votre CNI et cliquez "
                    "sur « Enregistrer » pour terminer.\n"
                    "✅ Une fois confirmé, vous pourrez publier des produits "
                    "payants.",
                    extra_tags='danger kyc-persistent',
                )
                return render(request, 'store/product_form.html', {
                    'form': form,
                    'product': product,
                    'action': 'Modifier',
                })

            product_candidate.save()
            messages.success(request, "Produit mis à jour.")
            return redirect('store:my_products')
        else:
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(
                f"[product_edit] form invalide pour user={request.user.email} "
                f"sur product={slug} — erreurs={form.errors.as_json()}"
            )
            messages.error(request, "Veuillez corriger les erreurs.")

    return render(request, 'store/product_form.html', {
        'form':    form,
        'product': product,
        'action':  'Modifier',
    })


@seller_required
def product_delete(request, slug):
    """Supprime ou archive un produit."""
    product = get_object_or_404(
        Product, slug=slug, seller=request.user
    )
    if request.method == 'POST':
        if product.sold_count > 0:
            product.status = Product.Status.ARCHIVED
            product.save()
            messages.warning(
                request,
                f"Produit « {product.name} » archivé "
                f"(des ventes existent)."
            )
        else:
            name = product.name
            product.delete()
            messages.success(request, f"Produit « {name} » supprimé.")
    return redirect('store:my_products')


@csrf_exempt
@require_POST
@ratelimit(key='ip', rate='30/m', block=True)
def store_webhook(request):
    """Webhook PayDunya pour les commandes boutique."""
    from django.db import transaction

    if not request.body:
        logger.warning("Store webhook: body vide")
        return HttpResponse('OK', status=200)

    from apps.payments.provider import get_payment_service
    if not get_payment_service().verify_webhook_signature(request):
        logger.error("Store webhook rejeté : signature PayDunya invalide")
        return HttpResponse('FORBIDDEN', status=403)

    try:
        raw_data = json.loads(request.body)
        logger.info(f"Store webhook raw data: {raw_data}")

        if 'data' in raw_data:
            payload = raw_data['data']
        else:
            payload = raw_data

        invoice = payload.get('invoice', {})
        custom_data = payload.get('custom_data', {})

        status = invoice.get('status', '')
        token = invoice.get('invoiceToken', '') or payload.get('token', '')
        order_number = custom_data.get('store_order_number', '')

        logger.info(f"Store webhook: order={order_number}, status={status}, token={token}")

        result = {}
        if token and status == 'completed':
            result = get_payment_service().verify_payment(token)
            if result.get('status') != 'completed':
                logger.warning(f"Store webhook: paiement non confirmé par API - {token}")
                return HttpResponse('OK', status=200)

        if status == 'completed' and order_number:
            try:
                with transaction.atomic():
                    order = ProductOrder.objects.select_for_update().get(
                        order_number=order_number,
                        status=ProductOrder.Status.PENDING
                    )

                    # 🔒 VÉRIFICATION MONTANT + BINDING TOKEN (ajout sécurité 2026-10-08)
                    from apps.payments.verification import verify_payment_amount_and_binding
                    verif = verify_payment_amount_and_binding(result, order, token)
                    if not verif['ok']:
                        logger.critical(
                            "Webhook boutique PayDunya rejeté (commande %s, token %s) : %s — attendu=%s, reçu=%s",
                            order.order_number, token, verif['reason'],
                            verif.get('expected'), verif.get('received'),
                        )
                        log_action(
                            action=AuditLog.Action.PAYMENT_FAILED,
                            description=(
                                f"Webhook boutique PayDunya rejeté pour la commande {order.order_number} : "
                                f"{verif['reason']} (attendu={verif.get('expected')}, "
                                f"reçu={verif.get('received')})"
                            ),
                            model_name='Payment', object_id=order.order_number,
                            metadata={
                                'reason': verif['reason'],
                                'expected': str(verif.get('expected')),
                                'received': str(verif.get('received')),
                            },
                            ip_address=get_client_ip(request),
                        )
                        return HttpResponse('VERIFICATION_FAILED', status=400)

                    order.status = ProductOrder.Status.PAID
                    order.payment_method = 'paydunya'
                    order.payment_reference = token
                    order.paid_at = timezone.now()
                    order.save()

                    if order.product.is_physical:
                        order.product.stock -= order.quantity
                        order.product.sold_count += order.quantity
                        order.product.save(update_fields=['stock', 'sold_count'])

                logger.info(f"Store webhook: commande {order_number} validée")

                try:
                    order._credit_seller_wallet()
                except Exception as e:
                    logger.error(f"Store webhook: erreur wallet: {e}")

                if order.product.is_digital:
                    from .models import DownloadLink
                    if not DownloadLink.objects.filter(order=order).exists():
                        order._generate_download_links()
                        try:
                            from apps.notifications.tasks import send_download_link_email_async
                            send_download_link_email_async.delay(str(order.uuid))
                        except Exception as e:
                            logger.error(f"Store webhook: erreur envoi email: {e}")

            except ProductOrder.DoesNotExist:
                logger.warning(f"Store webhook: commande {order_number} introuvable ou déjà payée")
            except Exception as e:
                logger.error(f"Store webhook: erreur mise à jour: {e}")

        return HttpResponse('OK', status=200)

    except json.JSONDecodeError as e:
        logger.error(f"Store webhook: JSON invalide - {e}, body: {request.body[:200]}")
        return HttpResponse('OK', status=200)
    except Exception as e:
        logger.error(f"Store webhook error: {e}")
        return HttpResponse('OK', status=200)


# ============================================
# ACHAT BOUTIQUE SANS COMPTE (GUEST)
# ============================================

def guest_buy_product(request, slug):
    """Achat sans compte — formulaire dynamique selon le type de produit."""
    product = get_object_or_404(Product, slug=slug, status=Product.Status.PUBLISHED)

    if not product.is_available:
        messages.error(request, "Ce produit n'est plus disponible.")
        return redirect('store:detail', slug=slug)

    if request.method == 'POST':
        first_name = request.POST.get('first_name', '').strip()
        last_name  = request.POST.get('last_name',  '').strip()
        email      = request.POST.get('email',      '').strip()
        phone      = request.POST.get('phone',      '').strip()
        quantity   = int(request.POST.get('quantity', 1))
        delivery_method = request.POST.get(
            'delivery_method',
            'download' if product.is_digital else 'delivery'
        )

        errors = []
        if not first_name: errors.append("Le prénom est requis.")
        if not last_name:  errors.append("Le nom est requis.")
        if not email:      errors.append("L'email est requis.")

        if delivery_method in ('delivery', 'both'):
            delivery_name    = request.POST.get('delivery_name', '').strip()
            delivery_phone   = request.POST.get('delivery_phone', '').strip()
            delivery_address = request.POST.get('delivery_address', '').strip()
            delivery_city    = request.POST.get('delivery_city', '').strip()
            if not delivery_name:    errors.append("Le nom du destinataire est requis.")
            if not delivery_phone:   errors.append("Le téléphone de livraison est requis.")
            if not delivery_address: errors.append("L'adresse est requise.")
            if not delivery_city:    errors.append("La ville est requise.")

        # ── Fix bundle stock=0 : bloquer la livraison physique si épuisée ─
        if delivery_method in ('delivery', 'both') and not product.is_available_physical:
            errors.append(
                "Version physique épuisée. Choisissez la version numérique "
                "pour continuer."
            )
        elif delivery_method in ('delivery', 'both') and quantity > product.stock:
            errors.append("Quantité demandée supérieure au stock disponible.")

        if errors:
            for e in errors:
                messages.error(request, e)
            return render(request, 'store/guest_checkout.html', {'product': product})

        if product.product_type == Product.ProductType.BUNDLE:
            if delivery_method == 'download':
                unit_price = product.price_digital
            elif delivery_method == 'delivery':
                unit_price = product.price_physical
            else:
                unit_price = product.price
            if not unit_price:
                messages.error(request, "Ce format n'est pas disponible pour ce produit.")
                return render(request, 'store/guest_checkout.html', {'product': product})
        else:
            unit_price = product.price
        subtotal = unit_price * quantity
        total    = subtotal

        from django.db import transaction

        with transaction.atomic():
            product_locked = Product.objects.select_for_update().get(pk=product.pk)

            if delivery_method in ('delivery', 'both') and product_locked.stock < quantity:
                messages.error(request, "Stock insuffisant. Réessayez.")
                return render(request, 'store/guest_checkout.html', {'product': product})

            order = GuestProductOrder.objects.create(
                first_name = first_name,
                last_name  = last_name,
                email      = email,
                phone      = phone,
                product    = product_locked,
                quantity   = quantity,
                unit_price = unit_price,
                subtotal   = subtotal,
                total      = total,
                delivery_method = delivery_method,
                status = GuestProductOrder.Status.PENDING,
            )

        if delivery_method in ('delivery', 'both'):
            order.delivery_name         = request.POST.get('delivery_name', '').strip()
            order.delivery_phone        = request.POST.get('delivery_phone', '').strip()
            order.delivery_address      = request.POST.get('delivery_address', '').strip()
            order.delivery_city         = request.POST.get('delivery_city', '').strip()
            order.delivery_commune      = request.POST.get('delivery_commune', '').strip()
            order.delivery_country      = request.POST.get('delivery_country', "Côte d'Ivoire").strip()
            order.delivery_instructions = request.POST.get('delivery_instructions', '').strip()
            order.save()

        log_action(
            action=AuditLog.Action.ORDER_CREATED,
            description=f"Commande boutique invité {order.order_number} créée ({email})",
            model_name='GuestProductOrder', object_id=order.order_number,
            metadata={'total': str(total), 'product': product.name, 'quantity': quantity},
            ip_address=get_client_ip(request),
        )

        return redirect('store:guest_payment', access_token=order.access_token)

    return render(request, 'store/guest_checkout.html', {'product': product})


def guest_store_payment_initiate(request, access_token):
    """Initie le paiement pour une commande boutique invité — provider piloté par .env."""
    from apps.payments.models import Payment
    from apps.payments.provider import get_payment_service, get_provider_name

    order = get_object_or_404(GuestProductOrder, access_token=access_token)

    if order.status == GuestProductOrder.Status.PAID:
        return redirect('store:guest_confirmation', access_token=order.access_token)

    current_provider = get_provider_name()
    payment, _created = Payment.objects.get_or_create(
        guest_product_order=order,
        defaults={
            'amount': order.total,
            'currency': 'XOF',
            'provider': current_provider,
            'status': Payment.Status.PENDING,
        },
    )
    updates = []
    if payment.provider != current_provider:
        payment.provider = current_provider
        payment.provider_reference = ''
        payment.paydunya_token = ''
        updates += ['provider', 'provider_reference', 'paydunya_token']
    if payment.status != Payment.Status.PENDING:
        payment.status = Payment.Status.PENDING
        updates.append('status')
    if payment.amount != order.total:
        payment.amount = order.total
        updates.append('amount')
    if updates:
        payment.save(update_fields=updates)

    service = get_payment_service()

    # 🎯 Sélecteur d'opérateur pour les providers qui le nécessitent (Jeko)
    if getattr(service, 'NEEDS_OPERATOR_SELECTION', False):
        method = request.GET.get('method', '').strip().lower()
        operators = getattr(service, 'OPERATORS', [])
        valid_codes = [c for c, _ in operators]

        if not method or method not in valid_codes:
            return render(request, 'store/choose_operator.html', {
                'order': order,
                'operators': operators,
                'provider': current_provider,
            })

        result = service.create_guest_invoice(order, request, payment_method=method)
    else:
        result = service.create_guest_invoice(order, request)

    if result.get('success'):
        payment.provider_reference = result.get('provider_reference', '')
        if current_provider == 'paydunya':
            payment.paydunya_token = result.get('provider_reference', '')  # legacy compat
        payment.raw_response = result.get('raw', {})
        payment.save(update_fields=['provider_reference', 'paydunya_token', 'raw_response'])

        order.payment_reference = result.get('provider_reference', '')
        order.save(update_fields=['payment_reference'])

        log_action(
            action=AuditLog.Action.PAYMENT_INITIATED,
            description=f"Paiement initié pour la commande boutique invité {order.order_number} via {current_provider}",
            model_name='GuestProductOrder', object_id=order.order_number,
            metadata={'amount': str(order.total), 'provider': current_provider},
            ip_address=get_client_ip(request),
        )

        payment_url = (result.get('payment_url') or '').strip()
        if payment_url:
            return redirect(payment_url)

        messages.info(request, "📱 Vérifiez votre téléphone pour valider le paiement.")
        return redirect('store:guest_confirmation', access_token=order.access_token)

    # Échec
    payment.status = Payment.Status.FAILED
    payment.raw_response = result.get('raw', {})
    payment.save(update_fields=['status', 'raw_response'])
    log_action(
        action=AuditLog.Action.PAYMENT_FAILED,
        description=f"Échec initiation paiement boutique invité {order.order_number}",
        model_name='GuestProductOrder', object_id=order.order_number,
        metadata={'provider': current_provider, 'reason': str(result.get('error', ''))[:200]},
        ip_address=get_client_ip(request),
    )
    messages.error(request, f"Impossible d'initier le paiement : {result.get('error', 'Erreur inconnue')}")
    return redirect('store:detail', slug=order.product.slug)


def guest_store_payment_return(request, access_token):
    """Retour paiement — boutique invité. Provider piloté par .env."""
    from apps.payments.provider import get_payment_service, get_provider_name

    order = get_object_or_404(GuestProductOrder, access_token=access_token)

    if order.status == GuestProductOrder.Status.PAID:
        return redirect('store:guest_confirmation', access_token=access_token)

    current_provider = get_provider_name()
    token = (
        request.GET.get('token', '').strip()
        or request.session.get(f'guest_store_token_{order.order_number}', '')
        or order.payment_reference or ''
    )

    if token:
        result = get_payment_service().verify_payment(token)
        status = result.get('status', '')

        if result.get('success') and status == 'completed':
            newly_confirmed, stock_conflict = _confirm_guest_product_order_safely(
                order, token, result, source='retour', provider_name=current_provider,
            )
            if newly_confirmed:
                try:
                    from apps.notifications.service import NotificationService
                    NotificationService.guest_store_order_confirmed(order)
                except Exception as e:
                    logger.error(f"Email guest store erreur: {e}")
                messages.success(request, f"Commande {order.order_number} confirmée !")
            elif stock_conflict:
                messages.warning(
                    request,
                    "Votre paiement a bien été reçu. Votre commande est en "
                    "cours de traitement et notre équipe vous contactera "
                    "sous peu concernant sa disponibilité."
                )
            else:
                messages.success(request, f"Commande {order.order_number} confirmée !")

    return redirect('store:guest_confirmation', access_token=access_token)


def guest_store_confirmation(request, access_token):
    """Page de confirmation boutique invité."""
    order = get_object_or_404(GuestProductOrder, access_token=access_token)
    download_links = GuestDownloadLink.objects.filter(order=order) if order.product.is_digital else []

    return render(request, 'store/guest_confirmation.html', {
        'order': order,
        'download_links': download_links,
    })


@csrf_exempt
@require_POST
@ratelimit(key='ip', rate='30/m', block=True)
@csrf_exempt
@require_POST
@ratelimit(key='ip', rate='30/m', block=True)
def guest_store_webhook(request):
    """Webhook boutique invité — provider piloté par .env."""
    from django.http import HttpResponse
    from .models import GuestProductOrder
    from apps.payments.models import Payment
    from apps.payments.provider import get_payment_service, get_provider_name

    current_provider = get_provider_name()
    logger.warning(
        "WEBHOOK BOUTIQUE RECU — provider=%s, IP=%s, Body[:200]=%s",
        current_provider,
        request.META.get('REMOTE_ADDR', '?'),
        (request.body or b'')[:200],
    )

    if not request.body:
        return HttpResponse('EMPTY', status=200)

    service = get_payment_service()
    if not service.verify_webhook_signature(request):
        log_action(
            action=AuditLog.Action.PAYMENT_FAILED,
            description=f"Webhook boutique invité rejeté : signature {current_provider} invalide",
            model_name='GuestProductOrder', object_id='',
            ip_address=get_client_ip(request),
        )
        return HttpResponse('FORBIDDEN', status=403)

    try:
        parsed = service.parse_webhook(request)
    except Exception as exc:
        logger.exception("Webhook boutique %s parse error: %s", current_provider, exc)
        return HttpResponse('OK', status=200)

    order_number = parsed.get('order_number', '')
    reference = parsed.get('provider_reference', '')
    status = parsed.get('status', '')
    raw = parsed.get('raw', {})

    logger.info(
        "Webhook boutique %s — order=%s, ref=%s, status=%s",
        current_provider, order_number, reference, status,
    )

    if status != 'completed':
        return HttpResponse('OK', status=200)

    order = None
    if not order_number and reference:
        from apps.payments.models import Payment
        payment = Payment.objects.filter(
            provider_reference=reference,
        ).first()
        if payment and payment.guest_product_order:
            order = payment.guest_product_order
            order_number = order.order_number
        else:
            logger.error(
                "Webhook boutique %s : aucun Payment pour la référence %s",
                current_provider, reference,
            )
            return HttpResponse('ORDER_NOT_FOUND', status=404)
    else:
        try:
            order = GuestProductOrder.objects.get(
                order_number=order_number,
                status=GuestProductOrder.Status.PENDING,
            )
        except GuestProductOrder.DoesNotExist:
            log_action(
                action=AuditLog.Action.PAYMENT_FAILED,
                description=f"Webhook boutique {current_provider} : commande {order_number} introuvable/annulée",
                model_name='GuestProductOrder', object_id=order_number,
                ip_address=get_client_ip(request),
            )
            return HttpResponse('OK', status=200)

    if not order:
        return HttpResponse('ORDER_NOT_FOUND', status=404)
        log_action(
            action=AuditLog.Action.PAYMENT_FAILED,
            description=f"Webhook boutique {current_provider} : commande {order_number} introuvable/annulée",
            model_name='GuestProductOrder', object_id=order_number,
            ip_address=get_client_ip(request),
        )
        return HttpResponse('OK', status=200)

    # Garde-fou provider.
    payment = Payment.objects.filter(
        guest_product_order=order, provider=current_provider,
    ).first()
    if not payment:
        logger.critical(
            "Webhook boutique %s : aucune Payment pour %s (provider mismatch)",
            current_provider, order_number,
        )
        log_action(
            action=AuditLog.Action.PAYMENT_FAILED,
            description=f"Webhook boutique {current_provider} : Payment absente pour {order_number}",
            model_name='GuestProductOrder', object_id=order_number,
            ip_address=get_client_ip(request),
        )
        return HttpResponse('PROVIDER_MISMATCH', status=400)

    # Vérification serveur-à-serveur.
    verify_result = service.verify_payment(reference)
    if verify_result.get('amount') is None:
        webhook_amount = (raw or {}).get('amount') or (raw or {}).get('amountCents')
        if webhook_amount is not None:
            try:
                amt = int(webhook_amount)
                if current_provider == 'jeko' and amt > 1000:
                    amt = amt // 100  # Jeko = centimes.
                verify_result['amount'] = amt
            except (TypeError, ValueError):
                pass

    if not (verify_result.get('success') and verify_result.get('status') == 'completed'):
        log_action(
            action=AuditLog.Action.PAYMENT_FAILED,
            description=f"Webhook boutique {current_provider} : vérif API échouée pour {order_number}",
            model_name='GuestProductOrder', object_id=order_number,
            ip_address=get_client_ip(request),
        )
        return HttpResponse('OK', status=200)

    # Vérification montant + binding.
    from apps.payments.verification import verify_payment_amount_and_binding
    verif = verify_payment_amount_and_binding(verify_result, order, reference)
    if not verif['ok']:
        logger.critical(
            "Webhook boutique %s rejeté (%s) : %s attendu=%s reçu=%s",
            current_provider, order_number, verif['reason'],
            verif.get('expected'), verif.get('received'),
        )
        log_action(
            action=AuditLog.Action.PAYMENT_FAILED,
            description=f"Webhook boutique {current_provider} rejeté {order_number} : {verif['reason']}",
            model_name='GuestProductOrder', object_id=order_number,
            metadata={
                'expected': str(verif.get('expected')),
                'received': str(verif.get('received')),
            },
            ip_address=get_client_ip(request),
        )
        return HttpResponse('VERIFICATION_FAILED', status=400)

    newly_confirmed, stock_conflict = _confirm_guest_product_order_safely(
        order, reference, raw, source='webhook', provider_name=current_provider,
    )
    if newly_confirmed:
        try:
            from apps.notifications.service import NotificationService
            NotificationService.guest_store_order_confirmed(order)
        except Exception as e:
            logger.error(f"Email guest store erreur (webhook) : {e}")

    return HttpResponse('OK', status=200)


def guest_download_file(request, token):
    """
    Téléchargement sécurisé invité.

    - Si `product.external_url` renseigné → incrémente `external_click_count`
      puis redirige. Ne consomme PAS la limite de téléchargements (Q11).
    - Sinon → sert le fichier `digital_file` avec filigrane.
    """
    link = get_object_or_404(GuestDownloadLink, token=token)

    if link.is_expired:
        return render(
            request, 'store/download_expired.html',
            {'link': link, 'reason': 'expired'},
        )
    if link.is_exhausted:
        return render(
            request, 'store/download_expired.html',
            {'link': link, 'reason': 'exhausted'},
        )

    product = link.product

    # ── Cas 1 : lien externe ─────────────────────────────────────────
    if product.external_url:
        GuestDownloadLink.objects.filter(pk=link.pk).update(
            external_click_count=F('external_click_count') + 1
        )
        return redirect(product.external_url)

    # ── Cas 2 : fichier interne → filigrane ──────────────────────────
    if not product.digital_file:
        raise Http404("Produit sans fichier téléchargeable")

    link.download_count += 1
    link.save(update_fields=['download_count'])

    buyer_name = link.order.buyer_name
    order_number = link.order.order_number

    from .watermark import add_watermark
    watermarked, filename = add_watermark(
        product.digital_file.path, buyer_name, order_number,
    )

    if watermarked:
        response = FileResponse(watermarked, as_attachment=True, filename=filename)
    else:
        response = FileResponse(
            open(product.digital_file.path, 'rb'),
            as_attachment=True,
            filename=os.path.basename(product.digital_file.path),
        )

    return response


def guest_store_payment_cancel(request, access_token):
    """
    Annulation paiement boutique invité.
    ...
    """
    order = get_object_or_404(GuestProductOrder, access_token=access_token)
    if order.status == GuestProductOrder.Status.PENDING:
        from apps.payments.models import Payment

        order.status = GuestProductOrder.Status.CANCELLED
        order.save(update_fields=['status'])
        Payment.objects.filter(
            guest_product_order=order, status=Payment.Status.PENDING,
        ).update(status=Payment.Status.CANCELLED)

        log_action(
            action=AuditLog.Action.PAYMENT_CANCELLED,
            description=(
                f"Paiement annulé par l'acheteur pour la commande boutique invité {order.order_number}. "
                f"Les paiements PENDING associés ont été clôturés pour empêcher toute "
                f"confirmation tardive par la réconciliation."
            ),
            model_name='Payment', object_id=order.order_number,
            ip_address=get_client_ip(request),
        )
    return redirect('store:guest_confirmation', access_token=order.access_token)