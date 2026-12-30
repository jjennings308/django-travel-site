"""A message's PDF goes when its row does: retention, account deletion and any other route."""

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Message


@receiver(post_delete, sender=Message, dispatch_uid="agent_desk_delete_attachment")
def delete_attachment(sender, instance, **kwargs):
    if instance.attachment:
        name, storage = instance.attachment.name, instance.attachment.storage
        transaction.on_commit(lambda: storage.delete(name))
