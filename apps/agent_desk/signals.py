"""A message's PDF goes when its row does: retention, account deletion and any other route."""

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import HelpRequest, Message
from .services import end_access


@receiver(post_delete, sender=HelpRequest, dispatch_uid="agent_desk_end_access")
def end_access_with_request(sender, instance, **kwargs):
    """A deleted request (the member's account going, say) takes the agent's trip access with it,
    unless another open request for the trip still holds it."""
    others = HelpRequest.objects.filter(trip_id=instance.trip_id, agent_id=instance.agent_id)
    if instance.is_open and not others.exclude(stage=HelpRequest.Stage.CLOSED).exists():
        end_access(instance)


@receiver(post_delete, sender=Message, dispatch_uid="agent_desk_delete_attachment")
def delete_attachment(sender, instance, **kwargs):
    if instance.attachment:
        name, storage = instance.attachment.name, instance.attachment.storage
        transaction.on_commit(lambda: storage.delete(name))
