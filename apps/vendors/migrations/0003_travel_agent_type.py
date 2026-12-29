"""The vendor type the travel agent's business uses (travel-agent plan TA1)."""

from django.db import migrations


def add_type(apps, schema_editor):
    category, _ = apps.get_model("vendors", "VendorCategory").objects.get_or_create(
        slug="travel-services", defaults={"name": "Travel services"}
    )
    apps.get_model("vendors", "VendorType").objects.get_or_create(
        category=category, name="Travel agent", defaults={"slug": "travel-services-travel-agent"}
    )


class Migration(migrations.Migration):
    dependencies = [("vendors", "0002_address_optional")]

    operations = [migrations.RunPython(add_type, migrations.RunPython.noop)]
