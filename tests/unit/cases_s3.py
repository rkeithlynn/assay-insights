"""A stand-in for what S3 answers about a tenant's cases bucket, as the tenant program makes
it (temporary packages, slice 1). Shared by the provisioning probe's tests.

A cases bucket is `<prefix>-c-<8 hex>`. With nothing changed, `CasesBucket.answer` gives the
settings the program writes, and refuses every object call. Each field can be set to what a
broken bucket would answer, so a test can show the probe's check failing by name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import ClientError

from assay_tss import keys

KEY_ARN = "arn:aws:kms:us-east-1:000000000000:key/the-tenants-key"
ORIGINS = ("https://portal.example.test",)
_CASES = re.compile(r"-c-[0-9a-f]{8}$")


def is_cases(kwargs: dict[str, Any]) -> bool:
    return bool(_CASES.search(str(kwargs.get("Bucket", ""))))


def error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "Operation")


def rules(days: dict[str, int] | None = None, status: str = "Enabled") -> list[dict[str, Any]]:
    """Lifecycle rules as S3 returns them, one a prefix."""
    return [
        {
            "ID": f"expire-{prefix.rstrip('/')}",
            "Status": status,
            "Filter": {"Prefix": prefix},
            "Expiration": {"Days": count},
            "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1},
        }
        for prefix, count in (keys.CASES_BACKSTOP_DAYS if days is None else days).items()
    ]


@dataclass
class CasesBucket:
    exists: bool = True
    versioning: str | None = None
    object_lock: bool = False
    algorithm: str = "aws:kms"
    key: str = KEY_ARN
    bucket_key: bool = True
    public: dict[str, bool] = field(
        default_factory=lambda: {
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        }
    )
    lifecycle: list[dict[str, Any]] | None = field(default_factory=rules)
    cors_methods: tuple[str, ...] = ("PUT",)
    cors_origins: tuple[str, ...] = ORIGINS
    # Object calls that succeed, which none may.
    allowed: frozenset[str] = frozenset()

    def answer(self, name: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        if not self.exists:
            raise error("NoSuchBucket")
        if name == "get_bucket_versioning":
            return {"Status": self.versioning} if self.versioning else {}
        if name == "get_object_lock_configuration":
            if not self.object_lock:
                raise error("ObjectLockConfigurationNotFoundError")
            return {"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled"}}
        if name == "get_bucket_encryption":
            default = {"SSEAlgorithm": self.algorithm, "KMSMasterKeyID": self.key}
            rule = {"ApplyServerSideEncryptionByDefault": default}
            return {
                "ServerSideEncryptionConfiguration": {
                    "Rules": [{**rule, "BucketKeyEnabled": self.bucket_key}]
                }
            }
        if name == "get_public_access_block":
            return {"PublicAccessBlockConfiguration": dict(self.public)}
        if name == "get_bucket_lifecycle_configuration":
            if self.lifecycle is None:
                raise error("NoSuchLifecycleConfiguration")
            return {"Rules": self.lifecycle}
        if name == "get_bucket_cors":
            return {
                "CORSRules": [
                    {
                        "AllowedMethods": list(self.cors_methods),
                        "AllowedOrigins": list(self.cors_origins),
                    }
                ]
            }
        if name in self.allowed:
            return {}
        raise error("AccessDenied")
