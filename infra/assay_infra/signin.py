"""The certificate for our own sign-in addresses (owner, 2026-12-18).

Each user pool's managed login pages are also served at a name of ours (a Cognito custom
domain; `assay_infra.auth` creates it, and `assay_infra.edge` points the name at it). Cognito
serves a custom domain from a CloudFront distribution that AWS manages, under a public ACM
certificate in us-east-1 that we hand it.

That certificate is this one, and it is a second one on purpose: it lists exactly the two
sign-in hosts and nothing else, so the certificate the portal's distribution and the API's
load balancer use is not touched, and the one AWS's distributions hold covers no portal host.

- Validated by DNS in the stack's own hosted zone; `validated()` waits until ACM has issued
  it, and a custom domain is created only then.
- A public certificate whose private key cannot be exported: ACM's default, said outright.
- Its names are published in Certificate Transparency logs, as the portal certificate's are.

**The minimum TLS version of a custom domain is not set here or anywhere in the program**
(owner, 2026-12-18, "way B"): the locked `pulumi-aws` has no argument for it. AWS refuses
anything weaker than `TLS_V1_2_2021` for a managed login (version 2) domain, and
`scripts/check_deployment.py` and the isolation run each fail unless every domain reads
`TLS_V1_2_2021` or `TLS_V1_3_2025` (`ACCEPTED_TLS`).
"""

from __future__ import annotations

from collections.abc import Sequence

import pulumi
import pulumi_aws as aws

from assay_infra.dns import _option_for, _slug

# Managed login as the pools use it (branding version 2), on the prefix and the custom
# domains alike.
MANAGED_LOGIN_VERSION = 2
# What a custom domain's security policy must read, strictest first. Cognito's third value,
# TLS_V1, permits TLS 1.0.
ACCEPTED_TLS = ("TLS_V1_3_2025", "TLS_V1_2_2021")


class SignInCertificate(pulumi.ComponentResource):
    """One ACM certificate that lists exactly the sign-in hosts, validated in the zone."""

    def __init__(
        self,
        name: str,
        *,
        zone_id: pulumi.Input[str],
        hosts: Sequence[str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        super().__init__("assay:auth:SignInCertificate", name, None, opts)
        if not hosts:
            raise ValueError("at least one sign-in host is required")
        if any("*" in host for host in hosts):
            raise ValueError("the sign-in certificate lists exact names, never a wildcard")
        child = pulumi.ResourceOptions(parent=self)
        self._name = name

        primary, *alternatives = hosts
        self.certificate = aws.acm.Certificate(
            f"{name}-cert",
            domain_name=primary,
            subject_alternative_names=alternatives,
            validation_method="DNS",
            key_algorithm="RSA_2048",
            options=aws.acm.CertificateOptionsArgs(
                certificate_transparency_logging_preference="ENABLED",
                export="DISABLED",
            ),
            opts=child,
        )

        self.validation_records: list[aws.route53.Record] = []
        for host in hosts:
            option = self.certificate.domain_validation_options.apply(_option_for(host))
            self.validation_records.append(
                aws.route53.Record(
                    f"{name}-validation-{_slug(host)}",
                    zone_id=zone_id,
                    name=option.resource_record_name,
                    type=option.resource_record_type,
                    records=[option.resource_record_value],
                    ttl=300,
                    allow_overwrite=False,
                    opts=child,
                )
            )

        self.validation = aws.acm.CertificateValidation(
            f"{name}-cert-validation",
            certificate_arn=self.certificate.arn,
            validation_record_fqdns=[r.fqdn for r in self.validation_records],
            opts=child,
        )
        self.register_outputs({"certificate_arn": self.certificate.arn})

    @property
    def issued_arn(self) -> pulumi.Output[str]:
        """The certificate's ARN, known only once ACM has issued it."""
        return self.validation.certificate_arn
