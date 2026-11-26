from django.contrib import admin

from apps.billing.models import (
    HostingPlan,
    HostingService,
    Invoice,
    InvoiceItem,
    PaymentTransaction,
)

admin.site.register(HostingPlan)
admin.site.register(HostingService)
admin.site.register(Invoice)
admin.site.register(InvoiceItem)
admin.site.register(PaymentTransaction)
