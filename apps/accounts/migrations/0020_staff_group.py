"""Staff access through one group (standards S8, decided by James 2026-12-06).

Creates the ``Staff`` group holding ``can_access_staff_dashboard`` and puts into it everyone who had staff
access either way before: holders of the permission given directly, and active ``is_staff`` users (the
approval queue used to check only that flag). Direct grants of the permission are then removed, since
permissions come from groups. Reversing gives the direct grants back and deletes the group.
"""

from django.db import migrations

CODENAME = "can_access_staff_dashboard"


def permission(apps):
    # On a fresh database Meta permissions are only created after migrate finishes, so make it here if needed
    # (the same row Django would create).
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    content_type, _ = ContentType.objects.get_or_create(app_label="accounts", model="user")
    perm, _ = Permission.objects.get_or_create(
        codename=CODENAME, content_type=content_type, defaults={"name": "Can access staff dashboard"}
    )
    return perm


def forwards(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("accounts", "User")
    perm = permission(apps)
    group, _ = Group.objects.get_or_create(name="Staff")
    group.permissions.add(perm)
    direct = list(User.objects.filter(user_permissions=perm))
    flagged = list(User.objects.filter(is_staff=True, is_active=True))
    for user in {u.pk: u for u in direct + flagged}.values():
        user.groups.add(group)
    for user in direct:
        user.user_permissions.remove(perm)


def backwards(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    group = Group.objects.filter(name="Staff").first()
    if group is None:
        return
    perm = permission(apps)
    for user in group.user_set.all():
        user.user_permissions.add(perm)
    group.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0019_legal_versions"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
