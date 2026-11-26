"""
Pont Système & Sécurité (Ajenti Bridge)
=======================================

Ce module encapsule toutes les opérations système privilégiées exécutées
depuis les workers Celery (utilisateur non-privilégié + sudoers granulaire).

Principes de sécurité :
- Aucune exécution via `shell=True`.
- Validation stricte par expressions régulières de tous les paramètres avant
  tout appel système ou SQL.
- Les scripts privilégiés sont confinés dans `SCRIPTS_ROOT`
  (`/opt/hosting_platform/scripts_root/`).
- Isolation Linux par utilisateur (`client_<id>`), pool PHP-FPM dédié avec
  `open_basedir`, et configuration Nginx compatible Ajenti V.
"""

from __future__ import annotations

import logging
import re
import secrets
import string
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# ==============================================================================
# Constantes & Expressions Régulières de Validation (Anti-Injection)
# ==============================================================================

SCRIPTS_ROOT = Path(
    getattr(settings, "HOSTING_SCRIPTS_ROOT", "/opt/hosting_platform/scripts_root")
)
CLIENTS_BASE_DIR = Path(
    getattr(settings, "HOSTING_CLIENTS_BASE_DIR", "/var/www/clients")
)

USERNAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,30}$")
DOMAIN_RE = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$"
)
DB_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
PHP_VERSION_RE = re.compile(r"^(7\.4|8\.[0-4])$")
EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}$")
REL_PATH_RE = re.compile(r"^[a-zA-Z0-9_/-]{1,128}$")


class AjentiBridgeError(Exception):
    """Erreur métier ou système levée lors du provisionnement."""


class ValidationError(AjentiBridgeError):
    """Paramètre invalide susceptible de compromettre la sécurité."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


@dataclass
class ProvisioningResult:
    success: bool
    username: str
    domain: str
    db_name: str | None = None
    db_user: str | None = None
    db_password: str | None = None
    ssl_issued: bool = False
    details: dict[str, Any] = field(default_factory=dict)


# ==============================================================================
# Validateurs & Exécution Sécurisée
# ==============================================================================


def validate_username(username: str) -> str:
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username):
        raise ValidationError(f"Nom d'utilisateur système invalide : {username!r}")
    return username


def validate_domain(domain: str) -> str:
    normalized = domain.strip().lower() if isinstance(domain, str) else ""
    if not DOMAIN_RE.fullmatch(normalized) or len(normalized) > 253:
        raise ValidationError(f"Nom de domaine invalide : {domain!r}")
    return normalized


def validate_db_identifier(identifier: str) -> str:
    if not isinstance(identifier, str) or not DB_IDENT_RE.fullmatch(identifier):
        raise ValidationError(f"Identifiant SQL invalide : {identifier!r}")
    return identifier


def validate_php_version(php_version: str) -> str:
    if not isinstance(php_version, str) or not PHP_VERSION_RE.fullmatch(php_version):
        raise ValidationError(f"Version PHP non supportée : {php_version!r}")
    return php_version


def validate_document_root(rel_path: str) -> str:
    cleaned = rel_path.strip("/") if isinstance(rel_path, str) else ""
    if not REL_PATH_RE.fullmatch(cleaned) or ".." in cleaned:
        raise ValidationError(f"Chemin document_root invalide : {rel_path!r}")
    return cleaned


def generate_secure_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#%^&*-_=+"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _run_sudo_script(script_name: str, args: list[str], timeout: int = 60) -> CommandResult:
    """
    Exécute un script validé dans `SCRIPTS_ROOT` via `sudo -n` (sans shell).
    """
    if "/" in script_name or "\\" in script_name or ".." in script_name:
        raise ValidationError(f"Nom de script non autorisé : {script_name!r}")

    script_path = SCRIPTS_ROOT / script_name
    cmd = ["sudo", "-n", str(script_path), *args]

    logger.info("Exécution script système : %s", " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        logger.error("Timeout lors de l'exécution de %s", script_name)
        raise AjentiBridgeError(f"Timeout du script {script_name}") from exc
    except OSError as exc:
        logger.error("Erreur OS lors de l'exécution de %s: %s", script_name, exc)
        raise AjentiBridgeError(f"Impossible d'exécuter {script_name}: {exc}") from exc

    if proc.returncode != 0:
        logger.error(
            "Échec script %s (code=%s) stderr=%s",
            script_name,
            proc.returncode,
            proc.stderr.strip(),
        )
        raise AjentiBridgeError(
            f"Le script {script_name} a échoué (code {proc.returncode}): {proc.stderr.strip()}"
        )

    return CommandResult(
        returncode=proc.returncode,
        stdout=proc.stdout.strip(),
        stderr=proc.stderr.strip(),
    )


# ==============================================================================
# Client API Ajenti (Synchronisation & Inspection)
# ==============================================================================


class AjentiAPIClient:
    """Client léger pour l'API REST d'Ajenti / Ajenti V."""

    def __init__(self) -> None:
        self.base_url = getattr(settings, "AJENTI_API_URL", "").rstrip("/")
        self.api_token = getattr(settings, "AJENTI_API_TOKEN", "")
        self.verify_ssl = getattr(settings, "AJENTI_VERIFY_SSL", True)

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_token)

    def sync_websites(self) -> dict[str, Any]:
        """Demande à Ajenti V de recharger et synchroniser les hôtes virtuels."""
        if not self.is_configured:
            logger.debug("Ajenti API non configurée ; synchronisation ignorée.")
            return {"synced": False, "reason": "not_configured"}

        url = f"{self.base_url}/api/v1/vh/websites/apply"
        headers = {"Authorization": f"Bearer {self.api_token}"}
        try:
            resp = requests.post(url, headers=headers, timeout=15, verify=self.verify_ssl)
            resp.raise_for_status()
            return {"synced": True, "response": resp.json() if resp.content else {}}
        except requests.RequestException as exc:
            logger.warning("Échec synchronisation Ajenti API : %s", exc)
            return {"synced": False, "error": str(exc)}


# ==============================================================================
# Fonctions de Provisionnement Élémentaires
# ==============================================================================


def create_linux_user(username: str, disk_quota_mb: int = 10240) -> CommandResult:
    """
    Crée l'utilisateur Linux isolé (`/var/www/clients/<username>`),
    applique les permissions strictes et configure le quota disque.
    """
    safe_user = validate_username(username)
    if not isinstance(disk_quota_mb, int) or disk_quota_mb < 0:
        raise ValidationError(f"Quota disque invalide : {disk_quota_mb!r}")

    _run_sudo_script("create_linux_user.sh", [safe_user])
    return _run_sudo_script("manage_quota.sh", [safe_user, str(disk_quota_mb)])


def configure_php_fpm_pool(username: str, php_version: str = "8.3") -> CommandResult:
    """
    Génère un pool PHP-FPM dédié pour l'utilisateur avec `open_basedir`
    restreint à `/var/www/clients/<username>:/tmp` et recharge PHP-FPM.
    """
    safe_user = validate_username(username)
    safe_php = validate_php_version(php_version)
    return _run_sudo_script("configure_php_fpm.sh", [safe_user, safe_php])


def create_ajenti_vhost(
    username: str,
    domain: str,
    php_version: str = "8.3",
    document_root: str = "public_html",
) -> dict[str, Any]:
    """
    Crée le vhost Nginx compatible Ajenti V pour le domaine et recharge Nginx,
    puis notifie Ajenti si l'API est configurée.
    """
    safe_user = validate_username(username)
    safe_domain = validate_domain(domain)
    safe_php = validate_php_version(php_version)
    safe_docroot = validate_document_root(document_root)

    cmd_res = _run_sudo_script(
        "create_vhost.sh",
        [safe_user, safe_domain, safe_php, safe_docroot],
    )
    ajenti_sync = AjentiAPIClient().sync_websites()
    return {
        "vhost_created": True,
        "stdout": cmd_res.stdout,
        "ajenti_sync": ajenti_sync,
    }


def create_mariadb_database(
    db_name: str,
    db_user: str,
    db_password: str | None = None,
) -> dict[str, str]:
    """
    Provisionne une base de données MariaDB et son utilisateur dédié.
    Le mot de passe est passé via un script sécurisé (ou généré automatiquement).
    """
    safe_db = validate_db_identifier(db_name)
    safe_user = validate_db_identifier(db_user)
    password = db_password or generate_secure_password(24)

    _run_sudo_script("create_mariadb.sh", [safe_db, safe_user, password])
    return {
        "db_name": safe_db,
        "db_user": safe_user,
        "db_password": password,
    }


def issue_ssl_certificate(domain: str, admin_email: str) -> CommandResult:
    """
    Déclenche Certbot (Let's Encrypt) pour émettre un certificat SSL
    et mettre à jour la configuration Nginx/Ajenti.
    """
    safe_domain = validate_domain(domain)
    if not isinstance(admin_email, str) or not EMAIL_RE.fullmatch(admin_email.strip()):
        raise ValidationError(f"Adresse e-mail administrateur invalide : {admin_email!r}")

    return _run_sudo_script(
        "issue_ssl.sh",
        [safe_domain, admin_email.strip()],
        timeout=120,
    )


# ==============================================================================
# Cycle de Vie Complet : Création -> Suspension -> Résiliation
# ==============================================================================


def provision_client_account(
    username: str,
    domain: str,
    admin_email: str,
    disk_quota_mb: int = 10240,
    php_version: str = "8.3",
    create_default_db: bool = True,
    enable_ssl: bool = False,
) -> ProvisioningResult:
    """
    Provisionne de bout en bout un compte d'hébergement client :
    1. Utilisateur Linux isolé + quota disque
    2. Pool PHP-FPM dédié (open_basedir)
    3. Vhost Nginx compatible Ajenti V
    4. Base de données MariaDB (optionnelle)
    5. Certificat SSL Let's Encrypt via Certbot (optionnel)
    """
    safe_user = validate_username(username)
    safe_domain = validate_domain(domain)
    safe_php = validate_php_version(php_version)

    details: dict[str, Any] = {}

    create_linux_user(safe_user, disk_quota_mb=disk_quota_mb)
    details["linux_user"] = "created"

    configure_php_fpm_pool(safe_user, php_version=safe_php)
    details["php_fpm"] = f"php{safe_php}-fpm"

    vhost_info = create_ajenti_vhost(safe_user, safe_domain, php_version=safe_php)
    details["vhost"] = vhost_info

    db_info: dict[str, str] = {}
    if create_default_db:
        default_db = f"{safe_user}_db"[:63]
        db_info = create_mariadb_database(db_name=default_db, db_user=safe_user)
        details["database"] = {"db_name": db_info["db_name"], "db_user": db_info["db_user"]}

    ssl_issued = False
    if enable_ssl:
        issue_ssl_certificate(safe_domain, admin_email)
        ssl_issued = True
        details["ssl"] = "letsencrypt_active"

    return ProvisioningResult(
        success=True,
        username=safe_user,
        domain=safe_domain,
        db_name=db_info.get("db_name"),
        db_user=db_info.get("db_user"),
        db_password=db_info.get("db_password"),
        ssl_issued=ssl_issued,
        details=details,
    )


def suspend_client_account(username: str, domain: str, reason: str = "unpaid") -> CommandResult:
    """Suspend le vhost Nginx (page 'Compte suspendu') et verrouille le compte."""
    safe_user = validate_username(username)
    safe_domain = validate_domain(domain)
    safe_reason = re.sub(r"[^a-zA-Z0-9_-]", "", reason)[:32] or "suspended"
    return _run_sudo_script("suspend_account.sh", ["suspend", safe_user, safe_domain, safe_reason])


def unsuspend_client_account(username: str, domain: str) -> CommandResult:
    """Réactive un compte client suspendu après régularisation."""
    safe_user = validate_username(username)
    safe_domain = validate_domain(domain)
    return _run_sudo_script("suspend_account.sh", ["unsuspend", safe_user, safe_domain, "active"])


def terminate_client_account(username: str, domain: str) -> CommandResult:
    """Résilie définitivement un compte (vhost, pool PHP-FPM, utilisateur, données)."""
    safe_user = validate_username(username)
    safe_domain = validate_domain(domain)
    return _run_sudo_script("terminate_account.sh", [safe_user, safe_domain], timeout=120)
