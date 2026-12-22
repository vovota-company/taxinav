from .models import AdminActionLog


def log_action(request, action, target, **details):
    AdminActionLog.objects.create(
        admin=request.user,
        action=action,
        target_type=type(target).__name__,
        target_id=str(target.pk),
        details=details,
        ip_address=client_ip(request),
    )


def client_ip(request):
    """The address nginx saw. Anything a client put in the header itself comes earlier in the list."""
    forwarded = [p.strip() for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    return forwarded[-1] if forwarded else request.META.get("REMOTE_ADDR") or None
