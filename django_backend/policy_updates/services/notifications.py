"""Create in-app notifications for authorized policy reviewers."""
import logging
from functools import partial

from django.conf import settings
from django.core.mail import send_mail
from django.contrib.auth import get_user_model
from django.db import transaction

from ..models import Notification, PolicyChange

logger = logging.getLogger(__name__)


def send_notification_email(notification_id):
    """Best-effort delivery after the database transaction commits."""
    if not getattr(settings, "POLICY_UPDATE_EMAIL_ENABLED", False):
        return
    try:
        notification = Notification.objects.select_related("recipient").get(pk=notification_id)
        recipient = notification.recipient
        required = (
            "policy_updates.view_policychange",
            "policy_updates.change_policychange",
            "policy_updates.view_notification",
        )
        if not recipient.is_active or not recipient.is_staff or not recipient.has_perms(required) or not recipient.email.strip():
            return
        send_mail(
            subject=notification.title.replace("\r", " ").replace("\n", " "),
            message=notification.message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient.email],
            fail_silently=False,
        )
    except Exception:
        # Do not expose SMTP credentials, addresses or message content in logs.
        logger.error("Policy notification email delivery failed (notification=%s).", notification_id)


def get_notification_recipients():
    """Only active staff who can review policies and view their inbox."""
    users = get_user_model().objects.filter(is_active=True, is_staff=True)
    required = (
        'policy_updates.view_policychange',
        'policy_updates.change_policychange',
        'policy_updates.view_notification',
    )
    return [user for user in users if user.has_perms(required)]


@transaction.atomic
def create_policy_notifications(change: PolicyChange) -> int:
    """Return newly created notification count; repeated calls are safe."""
    if change._state.adding:
        raise ValueError('Save the policy change before creating notifications.')
    # Serialize calls for the same change and read its current review state.
    change = PolicyChange.objects.select_for_update().get(pk=change.pk)
    if change.review_status != PolicyChange.ReviewStatus.PENDING:
        return 0

    kind = change.get_change_type_display()
    title = f'[{kind}] {change.policy_name}'[:255]
    message = (
        f'정책명: {change.policy_name}\n'
        f'정책 ID: {change.policy_id}\n'
        f'출처: {change.check_run.source}\n'
        f'변경 유형: {kind}\n'
        'Django Admin에서 변경 내역을 검토해 주세요.'
    )
    count = 0
    for recipient in get_notification_recipients():
        notification, created = Notification.objects.get_or_create(
            policy_change=change,
            recipient=recipient,
            defaults={'title': title, 'message': message},
        )
        count += int(created)
        if created and getattr(settings, "POLICY_UPDATE_EMAIL_ENABLED", False):
            transaction.on_commit(partial(send_notification_email, notification.pk))
    return count
