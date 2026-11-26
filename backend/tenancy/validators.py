import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator, URLValidator

hex_color_validator = RegexValidator(
    regex=r"^#[0-9a-fA-F]{6}$",
    message="Enter a colour as #RRGGBB.",
)

# Letters, digits, spaces, commas, hyphens and quotes: enough for any CSS
# font-family list, nothing that could break out of a CSS declaration.
font_family_validator = RegexValidator(
    regex=r"^[A-Za-z0-9 ,'\"\-]{1,120}$",
    message="Use a CSS font-family list (letters, digits, spaces, commas, quotes, hyphens).",
)

_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$")


def validate_tenant_slug(value: str) -> None:
    if not _SLUG_RE.match(value):
        raise ValidationError(
            "Use 1-50 lowercase letters, digits or hyphens; no leading or trailing hyphen."
        )
    if value in settings.TENANT_RESERVED_SLUGS:
        raise ValidationError(f"'{value}' is reserved.")


# Logos are rendered as <img src>, so only plain web URLs are accepted.
http_url_validator = URLValidator(schemes=["http", "https"])
