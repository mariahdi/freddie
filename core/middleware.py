"""Sets the RLS user for the lifetime of each request, then clears it."""
from .db import set_app_user


class CurrentUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Keep liveness checks DB-free so a transient DB/DNS issue does not
        # make Render mark the instance unhealthy.
        if request.path.startswith("/healthz"):
            return self.get_response(request)
        user = getattr(request, "user", None)
        set_app_user(user.pk if (user and user.is_authenticated) else None)
        try:
            return self.get_response(request)
        finally:
            # never let one request's identity bleed into the next on a
            # persistent connection
            set_app_user(None)
