"""OpenAPI description of the tenant-aware JWT authentication (drf-spectacular)."""

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.plumbing import build_bearer_security_scheme_object


class TenantJWTAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "accounts.authentication.TenantJWTAuthentication"
    name = ["jwtAuth", "tenantHeader"]

    def get_security_requirement(self, auto_schema):
        # The bearer token is required; X-Tenant is optional (the token's claim
        # decides when it is missing), so both combinations are valid.
        return [{"jwtAuth": []}, {"jwtAuth": [], "tenantHeader": []}]

    def get_security_definition(self, auto_schema):
        from django.conf import settings

        return [
            build_bearer_security_scheme_object(
                header_name="Authorization", token_prefix="Bearer", bearer_format="JWT"
            ),
            {
                "type": "apiKey",
                "in": "header",
                "name": settings.TENANT_HEADER,
                "description": "Tenant slug. Must match the access token's `tenant` claim.",
            },
        ]
