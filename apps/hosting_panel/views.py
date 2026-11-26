from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from apps.billing.models import HostingService, Invoice


def _get_client_service(request: HttpRequest, service_id: int | None = None) -> HostingService | None:
    qs = HostingService.objects.select_related("plan").filter(client=request.user)
    if service_id is not None:
        return get_object_or_404(qs, pk=service_id)
    return qs.order_by("-status", "-created_at").first()


def _build_resource_metrics(service: HostingService | None) -> dict:
    if not service:
        return {
            "disk_used_mb": 0,
            "disk_quota_mb": 0,
            "disk_percent": 0,
            "bandwidth_used_mb": 0,
            "bandwidth_quota_mb": 0,
            "bandwidth_percent": 0,
            "cpu_percent": 0,
            "ram_used_mb": 0,
            "domains_count": 0,
            "max_domains": 0,
            "databases_count": 0,
            "max_databases": 0,
            "emails_count": 0,
            "max_emails": 0,
            "ssl_active_count": 0,
        }

    latest_snapshot = service.usage_snapshots.first()
    disk_used = float(latest_snapshot.disk_used_mb) if latest_snapshot else 0.0
    bw_used = float(latest_snapshot.bandwidth_used_mb) if latest_snapshot else 0.0

    disk_quota = service.plan.disk_quota_mb or 1
    bw_quota = service.plan.bandwidth_quota_mb or 1

    domains_qs = service.domains.all()
    return {
        "disk_used_mb": round(disk_used, 1),
        "disk_quota_mb": service.plan.disk_quota_mb,
        "disk_percent": min(100, round((disk_used / disk_quota) * 100, 1)),
        "bandwidth_used_mb": round(bw_used, 1),
        "bandwidth_quota_mb": service.plan.bandwidth_quota_mb,
        "bandwidth_percent": min(100, round((bw_used / bw_quota) * 100, 1)),
        "cpu_percent": float(latest_snapshot.cpu_percent) if latest_snapshot else 0.0,
        "ram_used_mb": latest_snapshot.ram_used_mb if latest_snapshot else 0,
        "domains_count": domains_qs.count(),
        "max_domains": service.plan.max_domains,
        "databases_count": service.databases.count(),
        "max_databases": service.plan.max_databases,
        "emails_count": service.email_accounts.count(),
        "max_emails": service.plan.max_emails,
        "ssl_active_count": domains_qs.filter(ssl_enabled=True).count(),
    }


@login_required
@require_GET
def dashboard(request: HttpRequest) -> HttpResponse:
    """Tableau de bord client principal (ergonomie moderne type cPanel)."""
    service_param = request.GET.get("service")
    service_id = int(service_param) if service_param and service_param.isdigit() else None

    services = HostingService.objects.select_related("plan").filter(client=request.user)
    active_service = _get_client_service(request, service_id=service_id)
    metrics = _build_resource_metrics(active_service)

    unpaid_invoices_count = Invoice.objects.filter(
        client=request.user,
        status__in=[Invoice.Status.UNPAID, Invoice.Status.OVERDUE],
    ).count()

    primary_domain = (
        active_service.domains.filter(domain_type="PRIMARY").first()
        if active_service
        else None
    )

    context = {
        "services": services,
        "service": active_service,
        "primary_domain": primary_domain,
        "metrics": metrics,
        "unpaid_invoices_count": unpaid_invoices_count,
    }
    return render(request, "panel/dashboard.html", context)


@login_required
@require_GET
def resource_gauges_partial(request: HttpRequest, service_id: int) -> HttpResponse:
    """Fragment HTMX rafraîchi périodiquement pour les jauges de ressources."""
    service = _get_client_service(request, service_id=service_id)
    metrics = _build_resource_metrics(service)
    return render(
        request,
        "panel/partials/resource_gauges.html",
        {"service": service, "metrics": metrics},
    )


@login_required
@require_POST
def trigger_ssl_issue(request: HttpRequest, service_id: int) -> HttpResponse:
    """Action HTMX en 1 clic pour lancer Certbot (Let's Encrypt) sur le domaine principal."""
    service = _get_client_service(request, service_id=service_id)
    if not service:
        return HttpResponse(
            '<span class="text-xs text-rose-600 font-medium">Service introuvable.</span>',
            status=404,
        )

    # En production : enqueue tâche Celery `issue_ssl_task.delay(service.id)`
    return HttpResponse(
        '<div class="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 '
        'text-xs font-medium text-emerald-700 border border-emerald-200">'
        '<span class="h-2 w-2 rounded-full bg-emerald-500 animate-pulse"></span>'
        'Provisionnement SSL Let\'s Encrypt en cours…</div>'
    )
