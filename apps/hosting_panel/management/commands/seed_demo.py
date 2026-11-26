from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.billing.models import HostingPlan, HostingService, Invoice, InvoiceItem
from apps.hosting_panel.models import Database, Domain, EmailAccount, ResourceUsageSnapshot


class Command(BaseCommand):
    help = "Initialise des données de démonstration pour tester le panneau cPanel."

    def handle(self, *args, **options):
        User = get_user_model()
        user, created = User.objects.get_or_create(
            username="demo",
            defaults={
                "email": "demo@lucashoster.test",
                "is_staff": True,
                "is_superuser": True,
            },
        )
        if created:
            user.set_password("demo1234")
            user.save()

        plan, _ = HostingPlan.objects.get_or_create(
            slug="pro-cloud",
            defaults={
                "name": "Pack Pro Cloud",
                "monthly_price": Decimal("9500.00"),
                "annual_price": Decimal("95000.00"),
                "currency": "XOF",
                "disk_quota_mb": 20480,
                "bandwidth_quota_mb": 204800,
                "max_domains": 5,
                "max_subdomains": 25,
                "max_databases": 10,
                "max_emails": 25,
                "php_version": "8.3",
            },
        )

        service, _ = HostingService.objects.get_or_create(
            system_username="client_1042",
            defaults={
                "client": user,
                "plan": plan,
                "primary_domain": "monbusiness.sn",
                "status": HostingService.Status.ACTIVE,
                "billing_cycle": HostingService.BillingCycle.MONTHLY,
                "server_node": "dakar-node-01",
                "next_due_date": timezone.localdate() + timedelta(days=23),
            },
        )

        domain, _ = Domain.objects.get_or_create(
            name="monbusiness.sn",
            defaults={
                "service": service,
                "domain_type": Domain.DomainType.PRIMARY,
                "document_root": "public_html",
                "php_version": "8.3",
                "ssl_enabled": True,
                "ssl_issuer": "Let's Encrypt",
                "ssl_expires_at": timezone.now() + timedelta(days=75),
            },
        )

        Database.objects.get_or_create(
            db_name="client_1042_wp",
            defaults={
                "service": service,
                "engine": Database.Engine.MARIADB,
                "db_user": "client_1042_usr",
                "size_mb": Decimal("142.50"),
            },
        )

        EmailAccount.objects.get_or_create(
            domain=domain,
            local_part="contact",
            defaults={
                "service": service,
                "quota_mb": 2048,
                "used_mb": Decimal("320.00"),
            },
        )

        if not service.usage_snapshots.exists():
            ResourceUsageSnapshot.objects.create(
                service=service,
                disk_used_mb=Decimal("4280.50"),
                bandwidth_used_mb=Decimal("38400.00"),
                cpu_percent=Decimal("14.20"),
                ram_used_mb=384,
                inode_count=18420,
            )

        invoice, inv_created = Invoice.objects.get_or_create(
            invoice_number="INV-2026-00001",
            defaults={
                "client": user,
                "service": service,
                "status": Invoice.Status.UNPAID,
                "due_date": timezone.localdate() + timedelta(days=7),
                "currency": "XOF",
            },
        )
        if inv_created:
            InvoiceItem.objects.create(
                invoice=invoice,
                description="Renouvellement Pack Pro Cloud - monbusiness.sn",
                quantity=1,
                unit_price=Decimal("9500.00"),
            )
            invoice.recalculate_totals()

        self.stdout.write(
            self.style.SUCCESS(
                "Données de démo prêtes (utilisateur: demo / mot de passe: demo1234)."
            )
        )
