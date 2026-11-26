from django.contrib import admin

from apps.hosting_panel.models import (
    BackupArchive,
    DNSRecord,
    Database,
    Domain,
    EmailAccount,
    ResourceUsageSnapshot,
)

admin.site.register(Domain)
admin.site.register(DNSRecord)
admin.site.register(Database)
admin.site.register(EmailAccount)
admin.site.register(ResourceUsageSnapshot)
admin.site.register(BackupArchive)
