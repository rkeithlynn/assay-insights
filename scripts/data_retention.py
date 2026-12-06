"""Read, and on request set, the account's Bedrock data-retention settings (owner, 2026-12-06).

Usage (PowerShell, from the repository root; the owner's own AWS sign-in):

    uv run scripts/data_retention.py              # reads only
    uv run scripts/data_retention.py --set-none   # sets one setting, then reads again

The account has two settings that both say how Bedrock retains requests, and on 2026-12-05
they did not agree: Bedrock's control plane read `none` and the models endpoint read
`inherit`. AWS's pages do not say whether they are one setting. For each Region the stack
names (`zeroDataRetentionRegions`) this prints:

- the control plane's account setting (`GetAccountDataRetention` on `bedrock`);
- the models endpoint's own account setting (`GET /v1/data_retention` on `bedrock-mantle`);
- for each catalog model the models endpoint lists, its own record: the effective mode,
  where that mode comes from, and the modes the model allows. A catalog model it does not
  list is said to be not listed: nothing can be read of it there.

**`--set-none` changes one thing**: the models endpoint's account setting, to `none`, in
each of those Regions (`PUT /v1/data_retention`). It asks first, unless `--yes` is given.
Then it reads everything again and prints both readings. It changes nothing else: not the
control plane's setting, no project, no model, nothing outside those Regions.

The Regions and the catalog are the stack's own config; no account, Region or model is
written here. Permissions it uses, all the caller's own: `bedrock:GetAccountDataRetention`,
`bedrock:GetInferenceProfile` (to find the catalog's models, as the deployment check does),
`bedrock-mantle:GetAccountDataRetention`, `bedrock-mantle:ListModels`, and with
`--set-none` only, `bedrock-mantle:PutAccountDataRetention`. No deployed role is used or
changed.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Callable, Iterable, Sequence
from http import HTTPStatus
from pathlib import Path
from typing import Any

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.exceptions import BotoCoreError, ClientError
from botocore.httpsession import URLLib3Session

sys.path.insert(0, str(Path(__file__).resolve().parent))
# The deployment check's own readers of the stack's config and catalog, as it runs them.
cd: Any = importlib.import_module("check_deployment")

ZERO = "none"
SETTING_PATH = "/v1/data_retention"
TIMEOUT_SECONDS = 30
# A mode, a source or a model name as Bedrock writes one. Anything else it sends is not
# printed: these answers are AWS's, and still not ours to echo blindly.
_SAFE = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._:-")

# One request to the models endpoint: (method, Region, path, JSON body or None) to (status,
# body). The real one signs it with the caller's own credentials.
Request = Callable[[str, str, str, dict[str, Any] | None], tuple[int, bytes]]


def word(value: Any) -> str:
    text = value if isinstance(value, str) else ""
    return text if text and len(text) <= 80 and set(text) <= _SAFE else "not given"


def signed_request(session: Any) -> Request:
    def send(method: str, region: str, path: str, body: dict[str, Any] | None) -> tuple[int, bytes]:
        url = f"https://{cd.MODELS_SERVICE}.{region}.api.aws{path}"
        data = None if body is None else json.dumps(body).encode()
        headers = {} if body is None else {"Content-Type": "application/json"}
        request = AWSRequest(method=method, url=url, data=data, headers=headers)
        SigV4Auth(session.get_credentials(), cd.MODELS_SERVICE, region).add_auth(request)
        reply = URLLib3Session(timeout=TIMEOUT_SECONDS).send(request.prepare())
        return reply.status_code, reply.content

    return send


def control_plane_line(bedrock: Any) -> str:
    try:
        answer = bedrock.get_account_data_retention()
    except (BotoCoreError, ClientError) as error:
        return f"control plane: could not be read ({type(error).__name__})"
    updated = answer.get("updatedAt")
    when = "" if updated is None else f", set {updated:%Y-%m-%d %H:%M:%S %Z}".rstrip()
    return f"control plane: {word(answer.get('mode'))}{when}"


def _json(request: Request, region: str, path: str) -> tuple[Any, str | None]:
    try:
        status, body = request("GET", region, path, None)
    except BotoCoreError as error:
        return None, f"could not be read ({type(error).__name__})"
    if status != HTTPStatus.OK:
        return None, f"could not be read (HTTP {status})"
    try:
        return json.loads(body), None
    except ValueError:
        return None, "could not be read (not JSON)"


def endpoint_setting_line(request: Request, region: str) -> str:
    answer, problem = _json(request, region, SETTING_PATH)
    if problem is not None:
        return f"models endpoint, account setting: {problem}"
    mode = word(answer.get("mode")) if isinstance(answer, dict) else "not given"
    return f"models endpoint, account setting: {mode}"


def model_lines(request: Request, region: str, catalog: Iterable[Any]) -> list[str]:
    answer, problem = _json(request, region, cd.MODELS_PATH)
    if problem is not None:
        return [f"models endpoint, catalog models: {problem}"]
    try:
        listed = {str(model["id"]): model for model in answer["data"]}
    except KeyError, TypeError:
        return ["models endpoint, catalog models: not in the form this script reads"]
    lines = []
    if answer.get("has_more"):
        lines.append("models endpoint, catalog models: the list has more than one page")
    for model in catalog:
        name = cd.listed_as(model.model_id, listed)
        if name is None:
            lines.append(f"  {model.name}: not listed: nothing can be read of it here")
            continue
        record = listed[name].get("data_retention")
        record = record if isinstance(record, dict) else {}
        allowed = record.get("allowed_modes")
        modes = (
            ", ".join(sorted(word(m) for m in allowed))
            if isinstance(allowed, list)
            else "not given"
        )
        lines.append(
            f"  {model.name} ({word(name)}): effective mode {word(record.get('mode'))}, "
            f"source {word(record.get('source'))}, allows {modes}"
        )
    return lines


def reading(
    regions: Sequence[str],
    bedrock_in: Callable[[str], Any],
    request: Request,
    catalog: Sequence[Any],
) -> list[str]:
    lines: list[str] = []
    for region in regions:
        lines += [
            f"{region}:",
            f"  {control_plane_line(bedrock_in(region))}",
            f"  {endpoint_setting_line(request, region)}",
            *(f"  {line}" for line in model_lines(request, region, catalog)),
        ]
    return lines


def set_none(regions: Sequence[str], request: Request) -> tuple[bool, list[str]]:
    """The models endpoint's account setting, to `none`, in each Region. Nothing else."""
    passed, lines = True, []
    for region in regions:
        try:
            status, body = request("PUT", region, SETTING_PATH, {"mode": ZERO})
        except BotoCoreError as error:
            passed = False
            lines.append(f"{region}: NOT SET ({type(error).__name__})")
            continue
        if status != HTTPStatus.OK:
            passed = False
            lines.append(f"{region}: NOT SET (HTTP {status})")
            continue
        try:
            mode = word(json.loads(body).get("mode"))
        except ValueError, AttributeError:
            mode = "not given"
        lines.append(f"{region}: set; the endpoint answered mode {mode}")
        passed = passed and mode == ZERO
    return passed, lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stack", default=cd.DEFAULT_STACK)
    parser.add_argument(
        "--set-none",
        action="store_true",
        help="set the models endpoint's account setting to none in the stack's Regions",
    )
    parser.add_argument("--yes", action="store_true", help="do not ask before setting")
    args = parser.parse_args(argv)

    region = cd.pulumi("config", "get", "aws:region", stack=args.stack)
    session = boto3.Session(
        profile_name=cd.pulumi("config", "get", "aws:profile", stack=args.stack),
        region_name=region,
    )
    regions, wrong = cd.retention_regions(
        cd.stack_values(args.stack).get(cd.RETENTION_REGIONS_KEY), region
    )
    if wrong is not None:
        print(f"FAILED: {wrong}")
        return 1
    objects = cd.config_objects(args.stack)
    catalog = cd.catalog_models(
        session.client("bedrock"), objects[cd.CATALOG_KEY], objects[cd.EMBEDDING_KEY], region
    )
    request = signed_request(session)

    def bedrock_in(name: str) -> Any:
        return session.client("bedrock", region_name=name)

    before = reading(regions, bedrock_in, request, catalog)
    print("Bedrock data retention, as read now:")
    print("\n".join(before))
    if not args.set_none:
        return 0
    print(
        f"\n--set-none sets the models endpoint's account setting to {ZERO} in "
        f"{', '.join(regions)}, and changes nothing else."
    )
    if not args.yes and input(f"Type {ZERO} to go ahead: ").strip() != ZERO:
        print("Nothing was set.")
        return 1
    passed, done = set_none(regions, request)
    print("\n".join(done))
    after = reading(regions, bedrock_in, request, catalog)
    print("\nBefore:")
    print("\n".join(before))
    print("\nAfter:")
    print("\n".join(after))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
