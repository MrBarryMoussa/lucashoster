import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone


SYSTEM_USERNAME_VALIDATOR = RegexValidator(
    regex=r"^[a-z][a-z0-9_]{2,30}$",
    message="Le nom d'utilisateur système doit contenir 3 à 31 caractères (a-z, 0-9, _).",
)

DOMAIN_VALIDATOR = RegexValidator(
    regex=r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$",
    message="Nom de domaine invalide.",
)


class HostingPlan(models.Model):
    """Offre d'hébergement web commercialisée dans la vitrine."""

    name = models.CharField("Nom de l'offre", max_length=100)
    slug = models.SlugField(unique=True)
    description = models.TextField("Description", blank=True)

    monthly_price = models.DecimalField(
        "Prix mensuel", max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))]
    )
    annual_price = models.DecimalField(
        "Prix annuel", max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))]
    )
    currency = models.CharField("Devise", max_length=3, default="XOF")

    # Quotas & Ressources (0 = illimité selon politique)
    disk_quota_mb = models.PositiveIntegerField("Espace disque (Mo)", default=10240)
    bandwidth_quota_mb = models.PositiveIntegerField("Bande passante mensuelle (Mo)", default=102400)
    max_domains = models.PositiveIntegerField("Domaines max", default=1)
    max_subdomains = models.PositiveIntegerField("Sous-domaines max", default=10)
    max_databases = models.PositiveIntegerField("Bases de données max", default=5)
    max_emails = models.PositiveIntegerField("Comptes e-mail max", default=10)
    php_version = models.CharField("Version PHP par défaut", max_length=10, default="8.3")

    features = models.JSONField("Fonctionnalités additionnelles", default=list, blank=True)
    is_active = models.BooleanField("Actif", default=True)
    sort_order = models.PositiveSmallIntegerField("Ordre d'affichage", default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "monthly_price"]
        verbose_name = "Offre d'hébergement"
        verbose_name_plural = "Offres d'hébergement"

    def __str__(self) -> str:
        return f"{self.name} ({self.monthly_price} {self.currency}/mois)"


class HostingService(models.Model):
    """Instance d'hébergement provisionnée pour un client (équivalent compte cPanel)."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "En attente de paiement"
        PROVISIONING = "PROVISIONING", "Provisionnement en cours"
        ACTIVE = "ACTIVE", "Actif"
        SUSPENDED = "SUSPENDED", "Suspendu"
        TERMINATED = "TERMINATED", "Résilié"

    class BillingCycle(models.TextChoices):
        MONTHLY = "MONTHLY", "Mensuel"
        ANNUAL = "ANNUAL", "Annuel"

    client = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="hosting_services",
        verbose_name="Client",
    )
    plan = models.ForeignKey(
        HostingPlan,
        on_delete=models.PROTECT,
        related_name="services",
        verbose_name="Offre",
    )
    system_username = models.CharField(
        "Utilisateur Linux",
        max_length=32,
        unique=True,
        validators=[SYSTEM_USERNAME_VALIDATOR],
        help_text="Identifiant Unix isolé (ex: client_1042).",
    )
    primary_domain = models.CharField(
        "Domaine principal",
        max_length=253,
        validators=[DOMAIN_VALIDATOR],
    )
    status = models.CharField(
        "Statut",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    billing_cycle = models.CharField(
        "Cycle de facturation",
        max_length=15,
        choices=BillingCycle.choices,
        default=BillingCycle.MONTHLY,
    )
    server_node = models.CharField("Nœud serveur", max_length=100, default="node-01")
    next_due_date = models.DateField("Prochaine échéance", db_index=True)

    suspended_at = models.DateTimeField("Date de suspension", null=True, blank=True)
    suspension_reason = models.CharField("Motif de suspension", max_length=255, blank=True)
    terminated_at = models.DateTimeField("Date de résiliation", null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Service d'hébergement"
        verbose_name_plural = "Services d'hébergement"

    def __str__(self) -> str:
        return f"{self.primary_domain} ({self.system_username}) - {self.get_status_display()}"

    @property
    def home_directory(self) -> str:
        return f"/var/www/clients/{self.system_username}"

    @property
    def recurring_amount(self) -> Decimal:
        if self.billing_cycle == self.BillingCycle.ANNUAL:
            return self.plan.annual_price
        return self.plan.monthly_price


class Invoice(models.Model):
    """Facture client générée par le moteur WHMCS."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Brouillon"
        UNPAID = "UNPAID", "Impayée"
        PAID = "PAID", "Payée"
        OVERDUE = "OVERDUE", "En retard"
        CANCELLED = "CANCELLED", "Annulée"
        REFUNDED = "REFUNDED", "Remboursée"

    invoice_number = models.CharField("Numéro de facture", max_length=32, unique=True)
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="invoices",
        verbose_name="Client",
    )
    service = models.ForeignKey(
        HostingService,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invoices",
        verbose_name="Service associé",
    )
    status = models.CharField(
        "Statut",
        max_length=15,
        choices=Status.choices,
        default=Status.UNPAID,
        db_index=True,
    )

    subtotal = models.DecimalField("Sous-total HT", max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_rate = models.DecimalField("Taux TVA (%)", max_digits=5, decimal_places=2, default=Decimal("18.00"))
    tax_amount = models.DecimalField("Montant TVA", max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total_amount = models.DecimalField("Total TTC", max_digits=12, decimal_places=2, default=Decimal("0.00"))
    currency = models.CharField("Devise", max_length=3, default="XOF")

    issue_date = models.DateField("Date d'émission", default=timezone.localdate)
    due_date = models.DateField("Date d'échéance", db_index=True)
    paid_at = models.DateTimeField("Date de paiement", null=True, blank=True)

    pdf_file = models.FileField("Fichier PDF", upload_to="invoices/%Y/%m/", null=True, blank=True)
    notes = models.TextField("Notes", blank=True)
    last_reminder_at = models.DateTimeField("Dernière relance", null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-issue_date", "-id"]
        verbose_name = "Facture"
        verbose_name_plural = "Factures"

    def __str__(self) -> str:
        return f"{self.invoice_number} - {self.total_amount} {self.currency} ({self.get_status_display()})"

    @property
    def is_overdue(self) -> bool:
        return self.status in {self.Status.UNPAID, self.Status.OVERDUE} and timezone.localdate() > self.due_date

    @property
    def days_overdue(self) -> int:
        if not self.is_overdue:
            return 0
        return (timezone.localdate() - self.due_date).days

    def recalculate_totals(self, save: bool = True) -> None:
        subtotal = sum((item.total_price for item in self.items.all()), Decimal("0.00"))
        self.subtotal = subtotal
        self.tax_amount = (subtotal * self.tax_rate / Decimal("100.00")).quantize(Decimal("0.01"))
        self.total_amount = self.subtotal + self.tax_amount
        if save:
            self.save(update_fields=["subtotal", "tax_amount", "total_amount", "updated_at"])


class InvoiceItem(models.Model):
    """Ligne de facturation détaillée."""

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="Facture",
    )
    description = models.CharField("Description", max_length=255)
    quantity = models.PositiveIntegerField("Quantité", default=1)
    unit_price = models.DecimalField("Prix unitaire HT", max_digits=10, decimal_places=2)
    total_price = models.DecimalField("Total HT", max_digits=12, decimal_places=2, editable=False)

    class Meta:
        verbose_name = "Ligne de facture"
        verbose_name_plural = "Lignes de facture"

    def save(self, *args, **kwargs):
        self.total_price = self.unit_price * self.quantity
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.description} (x{self.quantity})"


class PaymentTransaction(models.Model):
    """Transaction de paiement via passerelle (CinetPay, PayDunya, Stripe)."""

    class Gateway(models.TextChoices):
        CINETPAY = "CINETPAY", "CinetPay (Mobile Money / Carte)"
        PAYDUNYA = "PAYDUNYA", "PayDunya (Wave / Orange Money)"
        STRIPE = "STRIPE", "Stripe (Carte Bancaire)"
        MANUAL = "MANUAL", "Virement / Espèces"

    class Status(models.TextChoices):
        INITIATED = "INITIATED", "Initiée"
        PENDING = "PENDING", "En attente"
        SUCCEEDED = "SUCCEEDED", "Réussie"
        FAILED = "FAILED", "Échouée"
        REFUNDED = "REFUNDED", "Remboursée"

    transaction_id = models.UUIDField("ID Transaction", default=uuid.uuid4, unique=True, editable=False)
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.PROTECT,
        related_name="transactions",
        verbose_name="Facture",
    )
    client = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="payment_transactions",
        verbose_name="Client",
    )
    gateway = models.CharField("Passerelle", max_length=20, choices=Gateway.choices)
    gateway_reference = models.CharField(
        "Référence passerelle",
        max_length=128,
        blank=True,
        db_index=True,
    )
    amount = models.DecimalField("Montant", max_digits=12, decimal_places=2)
    currency = models.CharField("Devise", max_length=3, default="XOF")
    status = models.CharField(
        "Statut",
        max_length=15,
        choices=Status.choices,
        default=Status.INITIATED,
        db_index=True,
    )
    raw_payload = models.JSONField("Payload Webhook", default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Transaction de paiement"
        verbose_name_plural = "Transactions de paiement"

    def __str__(self) -> str:
        return f"{self.transaction_id} [{self.gateway}] - {self.amount} {self.currency} ({self.status})"
