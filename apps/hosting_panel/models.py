from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from apps.billing.models import DOMAIN_VALIDATOR, HostingService


DB_IDENTIFIER_VALIDATOR = RegexValidator(
    regex=r"^[a-z][a-z0-9_]{1,62}$",
    message="Identifiant SQL invalide (minuscules, chiffres et underscore uniquement).",
)


class Domain(models.Model):
    """Nom de domaine, domaine compagnon ou sous-domaine géré dans le panneau client."""

    class DomainType(models.TextChoices):
        PRIMARY = "PRIMARY", "Domaine principal"
        ADDON = "ADDON", "Domaine compagnon"
        SUBDOMAIN = "SUBDOMAIN", "Sous-domaine"
        ALIAS = "ALIAS", "Alias / Redirection"

    service = models.ForeignKey(
        HostingService,
        on_delete=models.CASCADE,
        related_name="domains",
        verbose_name="Service",
    )
    name = models.CharField(
        "Nom de domaine",
        max_length=253,
        unique=True,
        validators=[DOMAIN_VALIDATOR],
    )
    domain_type = models.CharField(
        "Type",
        max_length=15,
        choices=DomainType.choices,
        default=DomainType.PRIMARY,
    )
    document_root = models.CharField(
        "Répertoire racine",
        max_length=255,
        help_text="Chemin relatif au home client (ex: public_html).",
        default="public_html",
    )
    php_version = models.CharField("Version PHP", max_length=10, default="8.3")

    # Certificat SSL Let's Encrypt
    ssl_enabled = models.BooleanField("SSL actif", default=False)
    ssl_issuer = models.CharField("Émetteur SSL", max_length=100, blank=True)
    ssl_expires_at = models.DateTimeField("Expiration SSL", null=True, blank=True)
    ssl_auto_renew = models.BooleanField("Renouvellement auto SSL", default=True)

    is_active = models.BooleanField("Actif", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["domain_type", "name"]
        verbose_name = "Domaine"
        verbose_name_plural = "Domaines"

    def __str__(self) -> str:
        return f"{self.name} ({self.get_domain_type_display()})"

    @property
    def full_document_root(self) -> str:
        clean_rel = self.document_root.lstrip("/")
        return f"{self.service.home_directory}/{clean_rel}"

    @property
    def ssl_is_expiring_soon(self) -> bool:
        if not self.ssl_enabled or not self.ssl_expires_at:
            return False
        return (self.ssl_expires_at - timezone.now()).days <= 14


class DNSRecord(models.Model):
    """Enregistrement DNS d'une zone associée à un domaine."""

    class RecordType(models.TextChoices):
        A = "A", "A"
        AAAA = "AAAA", "AAAA"
        CNAME = "CNAME", "CNAME"
        MX = "MX", "MX"
        TXT = "TXT", "TXT"
        NS = "NS", "NS"
        SRV = "SRV", "SRV"

    domain = models.ForeignKey(
        Domain,
        on_delete=models.CASCADE,
        related_name="dns_records",
        verbose_name="Domaine",
    )
    record_type = models.CharField("Type", max_length=10, choices=RecordType.choices)
    name = models.CharField("Hôte / Nom", max_length=255, default="@")
    value = models.CharField("Valeur / Cible", max_length=1024)
    ttl = models.PositiveIntegerField("TTL (sec)", default=3600, validators=[MinValueValidator(60)])
    priority = models.PositiveIntegerField("Priorité (MX/SRV)", null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["record_type", "name"]
        verbose_name = "Enregistrement DNS"
        verbose_name_plural = "Enregistrements DNS"

    def __str__(self) -> str:
        return f"{self.domain.name} [{self.record_type}] {self.name} -> {self.value}"


class Database(models.Model):
    """Base de données MariaDB ou PostgreSQL provisionnée pour un service."""

    class Engine(models.TextChoices):
        MARIADB = "MARIADB", "MariaDB"
        POSTGRESQL = "POSTGRESQL", "PostgreSQL"

    service = models.ForeignKey(
        HostingService,
        on_delete=models.CASCADE,
        related_name="databases",
        verbose_name="Service",
    )
    engine = models.CharField("Moteur", max_length=15, choices=Engine.choices, default=Engine.MARIADB)
    db_name = models.CharField(
        "Nom de la base",
        max_length=64,
        unique=True,
        validators=[DB_IDENTIFIER_VALIDATOR],
    )
    db_user = models.CharField(
        "Utilisateur SQL",
        max_length=64,
        validators=[DB_IDENTIFIER_VALIDATOR],
    )
    charset = models.CharField("Encodage", max_length=32, default="utf8mb4")
    size_mb = models.DecimalField("Taille (Mo)", max_digits=10, decimal_places=2, default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["db_name"]
        verbose_name = "Base de données"
        verbose_name_plural = "Bases de données"

    def __str__(self) -> str:
        return f"{self.db_name} ({self.get_engine_display()})"


class EmailAccount(models.Model):
    """Boîte e-mail Postfix/Dovecot rattachée à un domaine du client."""

    service = models.ForeignKey(
        HostingService,
        on_delete=models.CASCADE,
        related_name="email_accounts",
        verbose_name="Service",
    )
    domain = models.ForeignKey(
        Domain,
        on_delete=models.CASCADE,
        related_name="email_accounts",
        verbose_name="Domaine",
    )
    local_part = models.CharField(
        "Identifiant",
        max_length=64,
        validators=[
            RegexValidator(
                regex=r"^[a-zA-Z0-9._-]+$",
                message="Partie locale de l'adresse e-mail invalide.",
            )
        ],
    )
    quota_mb = models.PositiveIntegerField("Quota (Mo)", default=1024)
    used_mb = models.DecimalField("Utilisé (Mo)", max_digits=10, decimal_places=2, default=0)
    is_active = models.BooleanField("Actif", default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("domain", "local_part")
        ordering = ["local_part"]
        verbose_name = "Compte e-mail"
        verbose_name_plural = "Comptes e-mail"

    def __str__(self) -> str:
        return self.email_address

    @property
    def email_address(self) -> str:
        return f"{self.local_part}@{self.domain.name}"


class ResourceUsageSnapshot(models.Model):
    """Métriques de consommation collectées pour le polling HTMX du tableau de bord."""

    service = models.ForeignKey(
        HostingService,
        on_delete=models.CASCADE,
        related_name="usage_snapshots",
        verbose_name="Service",
    )
    disk_used_mb = models.DecimalField("Disque utilisé (Mo)", max_digits=12, decimal_places=2, default=0)
    bandwidth_used_mb = models.DecimalField("Bande passante utilisée (Mo)", max_digits=12, decimal_places=2, default=0)
    cpu_percent = models.DecimalField("CPU (%)", max_digits=5, decimal_places=2, default=0)
    ram_used_mb = models.PositiveIntegerField("RAM utilisée (Mo)", default=0)
    inode_count = models.PositiveIntegerField("Nombre d'inodes", default=0)

    recorded_at = models.DateTimeField("Date de collecte", default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-recorded_at"]
        verbose_name = "Relevé de ressources"
        verbose_name_plural = "Relevés de ressources"

    def __str__(self) -> str:
        return f"{self.service.system_username} @ {self.recorded_at:%Y-%m-%d %H:%M}"


class BackupArchive(models.Model):
    """Sauvegarde planifiée ou manuelle du compte client."""

    class BackupType(models.TextChoices):
        FULL = "FULL", "Complète (Fichiers + BDD)"
        FILES = "FILES", "Fichiers uniquement"
        DATABASE = "DATABASE", "Bases de données"

    class Status(models.TextChoices):
        PENDING = "PENDING", "En cours"
        COMPLETED = "COMPLETED", "Terminée"
        FAILED = "FAILED", "Échouée"

    service = models.ForeignKey(
        HostingService,
        on_delete=models.CASCADE,
        related_name="backups",
        verbose_name="Service",
    )
    backup_type = models.CharField("Type", max_length=15, choices=BackupType.choices, default=BackupType.FULL)
    file_path = models.CharField("Chemin archive", max_length=512, blank=True)
    size_mb = models.DecimalField("Taille (Mo)", max_digits=12, decimal_places=2, default=0)
    status = models.CharField("Statut", max_length=15, choices=Status.choices, default=Status.PENDING)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Sauvegarde"
        verbose_name_plural = "Sauvegardes"

    def __str__(self) -> str:
        return f"Backup {self.service.system_username} ({self.created_at:%Y-%m-%d}) - {self.status}"
