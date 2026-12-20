"""Seed the development environment (BUILD_SPEC.md sections 5 and 7b). Safe to run again.

Usage (PowerShell, from the repository root, after `pulumi up` and `scripts/migrate.py`):

    uv run scripts/seed.py

Everything comes from the stack's config (`aiModels`, `defaultIngestModel`,
`defaultQueryModel`, `seed`) and outputs. In order:

1. **Models.** One short test call to each `aiModels` inference profile through Bedrock
   (section 7b: verify before seeding), with your credentials, from this machine. The prompt
   is fixed text; no tenant content goes to Bedrock. The call has the shape the pipeline's
   steps use (owner's decision 2, 2026-11-28): one tool, tool choice `auto`, a cap on
   output tokens, and the instruction to call the tool. **The tool is marked `strict` for
   a model whose entry says `strictTools: true`, and not for one that says `false`**
   (owner, 2026-12-04): each model is tested as the pipeline will call it. Every entry
   says one or the other; the seed stops on one that does not. A model that does not
   answer with exactly one call of the tool is asked once more, and then the seed stops:
   such a model could not be used for ingestion. Then the catalog is loaded as
   `migrator` through the migration Lambda (`seed_models`). Refused while any price in
   `aiModels` is blank.

   **The embedding model** (stack config `embeddingModel`; stage 4a) is checked and loaded
   with them: one test call that embeds a fixed word, in the size of the tenants' vector
   indexes (`vectorDimensions`), and a catalog row with the job `embed`. Refused while its
   `priceIn` is blank. It is called by its model ID, in this Region: it has no inference
   profile.

   **Every test call is billed to this account** (a few hundred tokens for each `aiModels`
   entry, a few tokens for the embedding model), each time this script runs.

   **Retiring a model** (owner, 2026-12-13): an `aiModels` entry that says
   `retired: true` is given that status and is sent no test call. Before anything else,
   the script asks the seed Lambda which tenants have such a model selected, and stops
   naming each (tenant ID, name, job) if any has: the database would refuse the load
   anyway. The load also stops if an active catalog model has no entry in `aiModels`:
   put the entry back, retire it, and remove it only after that. An entry with
   `longPromptTokens` must give `longPromptPriceIn` and `longPromptPriceOut`.
2. **Platform tenant and its users.** The Cognito users are created in the platform pool
   with your credentials (no deployed function may create a platform user), then their rows
   and the platform tenant by the seed Lambda. Cognito emails each an invitation; the pool
   requires MFA, so managed login has them set it up at first sign-in.
3. **Business tenants**, through the add-tenant path `POST /admin/tenants` uses (seed
   Lambda), and the script waits for provisioning. Their first admins are invited by the
   provisioning task, as for any new tenant.
4. **Their other users**, through the path `POST /users` uses (seed Lambda).
5. **Default models** for every active business tenant that has none yet (the isolation
   fixture tenants predate the catalog).

You are recorded in audit_log as the operator for every change.
"""

from __future__ import annotations

import argparse
import json
import shutil

# Runs the Pulumi CLI with fixed arguments and no shell.
import subprocess  # nosec B404
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from assay_workers.worker import embedding as worker_embedding
from assay_workers.worker import model as worker_model

if TYPE_CHECKING:
    from mypy_boto3_cognito_idp import CognitoIdentityProviderClient
    from mypy_boto3_lambda import LambdaClient

INFRA_DIR = Path(__file__).resolve().parent.parent / "infra"
DEFAULT_STACK = "pilartech/assay-platform/dev"
PLATFORM_ROLES = ("master-admin", "master-user")
TENANT_ROLES = ("tenant-admin", "tenant-user")
# The test call: fixed words, in the request shape the pipeline's steps use.
TEST_SYSTEM = (
    "You are being checked for reachability. Call the tool `report_status` exactly once "
    'with the status "ok". Do not write prose.'
)
TEST_PROMPT = "Report your status."
TEST_TOOL = worker_model.Tool(
    name="report_status",
    description="Report that the model was reached.",
    schema={
        "type": "object",
        "properties": {"status": {"type": "string"}},
        "required": ["status"],
        "additionalProperties": False,
    },
)
# Room for a model that thinks before its one short call (owner, 2026-12-04; 200 before):
# thinking counts toward the cap, and a test call cut at its cap refuses the model.
TEST_MAX_TOKENS = 1_024
# The embedding model's test call: one fixed word.
TEST_EMBED_TEXT = "ok"
EMBED_JOB = worker_embedding.JOB
# One retry, as a step allows (decision 2).
TEST_TRIES = 2
# How long a test call waits for its answer (owner, 2026-12-04; 60 before): as long as the
# worker's own model client waits. The embedding model's test call uses the same client.
TEST_READ_TIMEOUT_SECONDS = 120
# One try a call at the SDK (owner, 2026-12-04): a test call is billed, and a call that
# timed out is not sent again without anyone knowing. (With no retries named, botocore made
# up to three tries.) A test call that is throttled fails the seed: run it again.
TEST_CLIENT_CONFIG = Config(
    read_timeout=TEST_READ_TIMEOUT_SECONDS,
    retries={"total_max_attempts": 1, "mode": "standard"},
)
POLL_SECONDS = 15
PROVISION_TIMEOUT_SECONDS = 45 * 60


class SeedFailed(RuntimeError):
    pass


def pulumi(*args: str, stack: str) -> str:
    exe = shutil.which("pulumi")
    if exe is None:
        sys.exit("pulumi CLI not found on PATH")
    out = subprocess.run(  # noqa: S603  # nosec B603
        [exe, *args, "--stack", stack, "--cwd", INFRA_DIR.as_posix()],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def config_object(key: str, stack: str) -> Any:
    return json.loads(pulumi("config", "get", key, "--json", stack=stack))["objectValue"]


# --- Checking the config ------------------------------------------------------------------


def embedding_from_config(raw: Any) -> dict[str, Any]:
    """`embeddingModel` as a catalog entry: its model ID where the others have an inference
    profile, the one job `embed`, and no price out (an embedding has no output tokens).
    Refuses a blank price."""
    if not isinstance(raw, dict):
        raise SeedFailed("embeddingModel must be an object with name, modelId and priceIn")
    name = str(raw.get("name") or "")
    price = str(raw.get("priceIn") or "").strip()
    if not price:
        raise SeedFailed(
            "Set the embedding model's price in infra/Pulumi.dev.yaml (embeddingModel priceIn, "
            "US dollars per million input tokens) before seeding."
        )
    return {
        "name": name,
        "profile_id": str(raw.get("modelId") or ""),
        "jobs": [EMBED_JOB],
        "price_in": price,
        "price_out": "0",
    }


def catalog_from_config(raw: Any) -> list[dict[str, Any]]:
    """aiModels as the migration Lambda's seed_models command takes it. Refuses blank prices,
    and an entry that does not say whether its tool is marked `strict` (`strictTools`: true
    or false, no default). `longPromptTokens`, where an entry has it, is passed on as it is
    written: the catalog loader checks it. An entry with it must also give its two
    long-prompt prices (owner, 2026-12-13). `retired`, where an entry says it, is passed
    on too."""
    if not isinstance(raw, list) or not raw:
        raise SeedFailed("aiModels must be a non-empty list")
    models, blank, unmarked = [], [], []
    for entry in raw:
        name = str(entry.get("name") or "")
        if not isinstance(entry.get("strictTools"), bool):
            unmarked.append(name)
        for field in ("priceIn", "priceOut"):
            if str(entry.get(field) or "").strip() == "":
                blank.append(f"{name} {field}")
        if entry.get("longPromptTokens") is not None:
            for field in ("longPromptPriceIn", "longPromptPriceOut"):
                if str(entry.get(field) or "").strip() == "":
                    blank.append(f"{name} {field}")
        models.append(
            {
                "name": name,
                "profile_id": str(entry.get("profileId") or ""),
                "jobs": list(entry.get("jobs") or []),
                "price_in": str(entry.get("priceIn") or "").strip(),
                "price_out": str(entry.get("priceOut") or "").strip(),
                "strict_tools": entry.get("strictTools"),
                "long_prompt_tokens": entry.get("longPromptTokens"),
                "long_price_in": str(entry.get("longPromptPriceIn") or "").strip() or None,
                "long_price_out": str(entry.get("longPromptPriceOut") or "").strip() or None,
                "retired": entry.get("retired"),
            }
        )
    if unmarked:
        raise SeedFailed(
            "Say for every model in infra/Pulumi.dev.yaml (aiModels) whether a request to it "
            "marks its tool strict: strictTools: true or strictTools: false. Not said for: "
            + ", ".join(unmarked)
        )
    if blank:
        raise SeedFailed(
            "Set the model prices in infra/Pulumi.dev.yaml (aiModels, US dollars per million "
            "tokens) before seeding. Blank: " + ", ".join(blank)
        )
    return models


def seed_from_config(raw: Any) -> dict[str, Any]:
    platform = raw.get("platform") if isinstance(raw, dict) else None
    tenants = raw.get("tenants") if isinstance(raw, dict) else None
    if not isinstance(platform, dict) or not isinstance(tenants, list):
        raise SeedFailed("seed must have platform and tenants")
    users = platform.get("users") or []
    if sorted(u.get("role") for u in users) != sorted(PLATFORM_ROLES):
        raise SeedFailed("seed.platform.users must be one master-admin and one master-user")
    for tenant in tenants:
        if not tenant.get("name") or not tenant.get("admin"):
            raise SeedFailed("each seed tenant needs a name and an admin email")
        for user in tenant.get("users") or []:
            if user.get("role") not in TENANT_ROLES:
                raise SeedFailed(
                    f"{tenant['name']}: user roles must be tenant-admin or tenant-user"
                )
    return {"platform": platform, "tenants": tenants}


# --- Steps ---------------------------------------------------------------------------------


def check_embedding_model(bedrock: Any, model: dict[str, Any], dimensions: int) -> None:
    """One test call to the embedding model: a fixed word, in the size of the tenants' vector
    indexes. The reply must be a vector of exactly that size, or the seed stops: a model that
    answers otherwise could not fill those indexes."""
    print(f"  test call: {model['name']} ({model['profile_id']}) ... ", end="", flush=True)
    arguments = worker_embedding.request(
        model_id=model["profile_id"], text=TEST_EMBED_TEXT, dimensions=dimensions
    )
    try:
        worker_embedding.parse(bedrock.invoke_model(**arguments), dimensions)
    except worker_embedding.EmbeddingFailed:
        print("not an embedding of that size")
        raise SeedFailed(
            f"{model['name']} did not answer with a vector of {dimensions} numbers: it cannot "
            "fill the tenants' vector indexes"
        ) from None
    print("ok")


def check_models(
    session: boto3.Session, models: list[dict[str, Any]], dimensions: int | None = None
) -> None:
    bedrock = session.client("bedrock-runtime", config=TEST_CLIENT_CONFIG)
    for model in models:
        if model.get("jobs") == [EMBED_JOB]:
            if dimensions is None:
                raise SeedFailed("vectorDimensions is not set: the embedding model needs it")
            check_embedding_model(bedrock, model, dimensions)
            continue
        if model.get("retired") is True:
            # No tenant may select it: it is not called, and not billed.
            print(f"  no test call: {model['name']} ({model['profile_id']}) is retired")
            continue
        strict = model.get("strict_tools")
        if not isinstance(strict, bool):
            raise SeedFailed(
                f"{model.get('name')}: strictTools is not set (true or false): the test call "
                "is made as the pipeline will call the model"
            )
        print(f"  test call: {model['name']} ({model['profile_id']}) ... ", end="", flush=True)
        arguments = worker_model.request(
            profile_id=model["profile_id"],
            system=TEST_SYSTEM,
            text=TEST_PROMPT,
            tool=TEST_TOOL,
            max_tokens=TEST_MAX_TOKENS,
            # The model's own setting, as the pipeline's steps will send it.
            strict=strict,
        )
        for _ in range(TEST_TRIES):
            reply = worker_model.parse(bedrock.converse(**arguments), TEST_TOOL)
            if reply.single_call is not None:
                break
        else:
            print("no tool call")
            raise SeedFailed(
                f"{model['name']} did not answer with one call of the request's tool, twice: "
                "it cannot be used with "
                + ("a strict tool" if strict else "a tool that is not strict")
                + " and tool choice auto"
            )
        print("ok")


def refuse_models_in_use(client: LambdaClient, function: str, models: list[dict[str, Any]]) -> None:
    """Stops the seed, naming each tenant and job, if a model whose entry says `retired` is
    selected by a tenant. Asked of the seed Lambda, which reads every tenant's row; the
    database refuses such a load in any case."""
    retiring = [str(m["profile_id"]) for m in models if m.get("retired") is True]
    if not retiring:
        return
    found = invoke(client, function, {"command": "models_in_use", "profiles": retiring})
    in_use = found.get("in_use") or []
    if in_use:
        lines = [
            f"  {row['profile_id']}: tenant {row['tenant_id']} ({row['tenant_name']}), "
            f"{row['job']} model"
            for row in in_use
        ]
        raise SeedFailed(
            "A model whose aiModels entry says retired is still selected (model_in_use). "
            "Each tenant below selects another model first, on its Settings page or by a "
            "master admin on its Models panel. Nothing was changed.\n" + "\n".join(lines)
        )


def invoke(client: LambdaClient, function: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = client.invoke(
        FunctionName=function,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode(),
    )
    body: Any = json.loads(response["Payload"].read() or b"null")
    if response.get("FunctionError") or not isinstance(body, dict):
        raise SeedFailed(f"{function} failed: {json.dumps(body)[:500]}")
    if body.get("error"):
        raise SeedFailed(f"{function} refused: {body['error']}")
    return body


def platform_user(cognito: CognitoIdentityProviderClient, pool: str, user: dict[str, Any]) -> str:
    """Create (or find) a platform-pool user in its group. Returns the Cognito sub."""
    email = str(user["email"]).strip()
    try:
        created = cognito.admin_create_user(
            UserPoolId=pool,
            Username=email,
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "email_verified", "Value": "true"},
                {"Name": "name", "Value": str(user.get("name") or email)},
            ],
            DesiredDeliveryMediums=["EMAIL"],
        )
        attributes = created["User"].get("Attributes", [])
        print(f"  invited {email}")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "UsernameExistsException":
            raise
        attributes = cognito.admin_get_user(UserPoolId=pool, Username=email).get(
            "UserAttributes", []
        )
        print(f"  {email} already exists")
    sub = next((a["Value"] for a in attributes if a["Name"] == "sub"), None)
    if not sub:
        raise SeedFailed(f"Cognito returned no sub for {email}")
    cognito.admin_add_user_to_group(UserPoolId=pool, Username=email, GroupName=str(user["role"]))
    return str(sub)


def wait_for_tenants(client: LambdaClient, function: str, names: list[str]) -> dict[str, Any]:
    deadline = time.monotonic() + PROVISION_TIMEOUT_SECONDS
    while True:
        statuses = invoke(client, function, {"command": "status", "names": names})["tenants"]
        pending = [n for n in names if (statuses.get(n) or {}).get("status") == "provisioning"]
        failed = [n for n in names if (statuses.get(n) or {}).get("status") == "failed"]
        if failed:
            raise SeedFailed(
                "Provisioning failed for " + ", ".join(failed) + ". The failed step is in the "
                "provisioning task's log (/aws/ecs/assay-dev-provision). Retry from the Tenants "
                "screen or with scripts/add_tenant.py --retry <tenant id>, then run seed.py again."
            )
        if not pending:
            return dict(statuses)
        if time.monotonic() > deadline:
            raise SeedFailed("Provisioning is taking too long: " + ", ".join(pending))
        print(f"  {time.strftime('%H:%M:%S')}  provisioning: {', '.join(pending)}", flush=True)
        time.sleep(POLL_SECONDS)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--stack", default=DEFAULT_STACK)
    args = parser.parse_args()
    stack = args.stack

    try:
        models = catalog_from_config(config_object("aiModels", stack))
        models.append(embedding_from_config(config_object("embeddingModel", stack)))
        seed = seed_from_config(config_object("seed", stack))
    except SeedFailed as exc:
        print(exc, file=sys.stderr)
        return 1

    profile = pulumi("config", "get", "aws:profile", stack=stack)
    region = pulumi("config", "get", "aws:region", stack=stack)
    dimensions = int(pulumi("config", "get", "vectorDimensions", stack=stack))
    migrate_fn = pulumi("stack", "output", "migrate_function_name", stack=stack)
    seed_fn = pulumi("stack", "output", "seed_function_name", stack=stack)
    platform_pool = pulumi("stack", "output", "platform_user_pool_id", stack=stack)
    session = boto3.Session(profile_name=profile, region_name=region)
    started_by = session.client("sts").get_caller_identity()["Arn"]
    lam = session.client("lambda", config=Config(read_timeout=330, retries={"max_attempts": 0}))
    cognito = session.client("cognito-idp")

    try:
        print("1. Model catalog")
        refuse_models_in_use(lam, seed_fn, models)
        check_models(session, models, dimensions)
        result = invoke(lam, migrate_fn, {"command": "seed_models", "models": models})
        print(f"  catalog: {json.dumps(result.get('models'))}")

        print("2. Platform tenant and users")
        platform = seed["platform"]
        users = []
        for user in platform["users"]:
            sub = platform_user(cognito, platform_pool, user)
            users.append(
                {
                    "email": user["email"],
                    "name": user.get("name") or user["email"],
                    "role": user["role"],
                    "sub": sub,
                }
            )
        result = invoke(
            lam,
            seed_fn,
            {
                "command": "platform",
                "tenant_name": platform["name"],
                "users": users,
                "started_by": started_by,
            },
        )
        print(f"  platform tenant {result['tenant_id']}; new user rows: {result['users_created']}")

        print("3. Business tenants")
        tenants = [
            {
                "name": t["name"],
                "admin": {"name": t.get("adminName") or t["admin"], "email": t["admin"]},
            }
            for t in seed["tenants"]
        ]
        result = invoke(
            lam, seed_fn, {"command": "tenants", "tenants": tenants, "started_by": started_by}
        )
        for tenant in result["tenants"]:
            state = "added" if tenant["created"] else f"exists ({tenant['status']})"
            print(f"  {tenant['name']}: {state}")
        wait_for_tenants(lam, seed_fn, [t["name"] for t in tenants])
        print("  all active")

        print("4. Tenant users")
        for tenant in seed["tenants"]:
            tenant_users = [
                {"email": u["email"], "name": u.get("name") or u["email"], "role": u["role"]}
                for u in tenant.get("users") or []
            ]
            if not tenant_users:
                continue
            result = invoke(
                lam,
                seed_fn,
                {
                    "command": "invite_users",
                    "tenant_name": tenant["name"],
                    "users": tenant_users,
                    "started_by": started_by,
                },
            )
            for user in result["users"]:
                state = "invited" if user["created"] else "exists"
                print(f"  {tenant['name']}: {user['email']} {state}")

        print("5. Default models")
        result = invoke(lam, seed_fn, {"command": "defaults"})
        print(f"  tenants given the defaults: {result['tenants_given_defaults'] or 'none'}")
    except (SeedFailed, ClientError) as exc:
        print(f"\nSeeding stopped: {exc}", file=sys.stderr)
        return 1
    print("\nSeeded. Every step can be run again safely.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
