from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from .models import User


class SignupForm(UserCreationForm):
    class Meta:
        model = User
        fields = ("email", "full_name", "phone")  # phone optional (blank=True on model)


class EmailLoginForm(AuthenticationForm):
    """Same as Django's, but the identity is an email (USERNAME_FIELD='email')."""
