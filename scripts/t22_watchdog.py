"""GitHub-hosted teardown of a reviewed, initially empty T22 stack and inventory."""

import argparse
from fnmatch import fnmatchcase
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from t22_deadline import Run, utc


class Unavailable(RuntimeError):
    """A provider could not establish resource state."""


def fingerprint(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate(manifest, expected_hash, *, run_type=Run):
    if fingerprint(manifest) != expected_hash:
        raise ValueError("reviewed manifest hash differs")
    run = run_type.from_record(manifest["run"])
    rows = manifest["resources"]
    prefix = f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/"
    if not isinstance(rows, list) or not rows:
        raise ValueError("reviewed resource inventory required")
    seen = set()
    for row in rows:
        resource, version = row["id"], row["apiVersion"]
        if (not isinstance(resource, str) or not resource.lower().startswith(prefix.lower())
                or not re.fullmatch(r"/[A-Za-z0-9_./()-]+", resource)
                or any(part in (".", "..", "") for part in resource.split("/")[1:])
                or "/providers/microsoft.resources/deploymentstacks/" in resource.lower()
                or not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}(?:-preview)?", version)
                or resource.casefold() in seen):
            raise ValueError("invalid or duplicate inventory entry")
        seen.add(resource.casefold())
    return run


def _json(request):
    try:
        with urlopen(request, timeout=30) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                raise Unavailable("provider response too large")
            return json.loads(raw) if raw else {}
    except HTTPError as error:
        status = error.code
        error.close()
        if status == 404:
            return None
        raise Unavailable(f"provider HTTP {status}") from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise Unavailable("provider request failed") from None


class GitHubArm:
    """Exchange a fresh GitHub OIDC assertion on every ARM call; retain no credentials."""

    def __init__(self):
        self.tenant = os.environ["T22_TEARDOWN_TENANT_ID"]
        self.client = os.environ["T22_TEARDOWN_CLIENT_ID"]
        for value in (self.tenant, self.client):
            if not re.fullmatch(r"[a-f0-9-]{36}", value):
                raise ValueError("invalid cleanup identity")

    def call(self, method, resource, version, query=None):
        # GitHub controls this endpoint. Never take it from a dispatch input.
        issuer = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
        assertion = _json(Request(issuer + "&" + urlencode({"audience": "api://AzureADTokenExchange"}),
                                  headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]}))
        if assertion is None or not isinstance(assertion.get("value"), str):
            raise Unavailable("GitHub assertion unavailable")
        payload = urlencode({"client_id": self.client, "scope": "https://management.azure.com/.default",
                             "grant_type": "client_credentials",
                             "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                             "client_assertion": assertion["value"]}).encode()
        token = _json(Request(f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/token",
                              data=payload, headers={"Content-Type": "application/x-www-form-urlencoded"}))
        if token is None or not isinstance(token.get("access_token"), str):
            raise Unavailable("Azure assertion exchange unavailable")
        args = {"api-version": version, **(query or {})}
        return _json(Request("https://management.azure.com" + resource + "?" + urlencode(args),
                             method=method, headers={"Authorization": "Bearer " + token["access_token"]}))


def stack_id(run):
    return (f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}"
            f"/providers/Microsoft.Resources/deploymentStacks/{run.stack}")


def verify_permissions(run, rows, azure):
    group = f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}"
    permissions = azure.call("GET", group + "/providers/Microsoft.Authorization/permissions", "2022-04-01")
    if not isinstance(permissions, dict) or not isinstance(permissions.get("value"), list):
        raise ValueError("effective cleanup permissions unavailable")
    actions = {"Microsoft.Resources/deploymentStacks/read", "Microsoft.Resources/deploymentStacks/delete"}
    for row in rows:
        parts = row["id"].split("/providers/")[-1].split("/")
        resource_type = "/".join([parts[0], *parts[1::2]])
        actions.add(resource_type + "/read")
        if not any(row["id"].casefold().startswith(parent["id"].casefold() + "/")
                   for parent in rows if parent is not row):
            actions.add(resource_type + "/delete")
    for action in actions:
        def matches(pattern):
            return fnmatchcase(action.casefold(), pattern.casefold())
        if not any(any(matches(p) for p in grant.get("actions", []))
                   and not any(matches(p) for p in grant.get("notActions", []))
                   for grant in permissions["value"]):
            raise ValueError("cleanup identity lacks a required read or delete action")


def arm(manifest, expected_hash, azure, now, *, run_type=Run, preflight=timedelta(minutes=2)):
    run = validate(manifest, expected_hash, run_type=run_type)
    if (not timedelta(0) < preflight <= timedelta(minutes=5)
            or not utc(now) < utc(run.started) <= utc(now) + preflight):
        raise ValueError("arm before the run clock starts")
    if azure.call("GET", stack_id(run), "2024-03-01") is not None:
        raise ValueError("run stack already exists")
    for row in manifest["resources"]:
        if azure.call("GET", row["id"], row["apiVersion"]) is not None:
            raise ValueError("reviewed inventory collides with existing resource")
    verify_permissions(run, manifest["resources"], azure)
    return {"manifest_sha256": expected_hash, "run_id": run.run_id,
            "cleanup_at": run.watch_at, "hard_deadline": run.expires,
            "runner": os.environ.get("GITHUB_RUN_ID", "local-rehearsal")}


def tick(manifest, azure, now, *, run_type=Run):
    run = validate(manifest, fingerprint(manifest), run_type=run_type)
    stack = azure.call("GET", stack_id(run), "2024-03-01")
    if utc(now) < utc(run.watch_at):
        return "waiting"
    if stack is not None:
        run.verify_stack(stack)
        resources = stack.get("properties", {}).get("resources")
        if not isinstance(resources, list):
            raise ValueError("stack inventory unavailable")
        actual = {row["id"].casefold() for row in resources}
        expected = {row["id"].casefold() for row in manifest["resources"]}
        # A failed deployment or prior deletion can leave a subset. Unknown IDs always stop deletion.
        if not actual <= expected:
            raise ValueError("unreviewed resource in stack")
        state = stack.get("properties", {}).get("provisioningState")
        if str(state).casefold() != "deleting":
            azure.call("DELETE", stack_id(run), "2024-03-01",
                       {"unmanageAction.Resources": "delete", "unmanageAction.ResourceGroups": "detach",
                        "unmanageAction.ManagementGroups": "detach"})
        return "deleting"
    remaining = [row["id"] for row in manifest["resources"]
                 if azure.call("GET", row["id"], row["apiVersion"]) is not None]
    if remaining:
        raise Unavailable("stack absent but reviewed resources remain")
    return "verified-absent"


def watch(manifest, azure, clock=lambda: datetime.now(timezone.utc), pause=time.sleep, *, run_type=Run):
    run = validate(manifest, fingerprint(manifest), run_type=run_type)
    while True:
        now = clock()
        try:
            state = tick(manifest, azure, now, run_type=run_type)
            print(json.dumps({"phase": state, "at": now.isoformat()}), flush=True)
            if state == "verified-absent":
                return
        except Unavailable as error:
            print(json.dumps({"phase": "retry", "reason": str(error)}), flush=True)
        if utc(clock()) >= utc(run.expires):
            raise RuntimeError("hard deadline reached without verified cleanup")
        pause(20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("arm", "watch"))
    args = parser.parse_args()
    manifest = json.loads(os.environ["T22_MANIFEST"])
    expected_hash = os.environ["T22_MANIFEST_SHA256"]
    validate(manifest, expected_hash)
    azure = GitHubArm()
    if args.action == "arm":
        evidence = arm(manifest, expected_hash, azure, datetime.now(timezone.utc))
        if datetime.now(timezone.utc) >= utc(manifest["run"]["started"]):
            raise ValueError("arming checks missed the run start")
        Path("teardown-armed.json").write_text(json.dumps(evidence) + "\n")
        print(json.dumps(evidence), flush=True)
    else:
        evidence = json.loads(Path("teardown-armed.json").read_text())
        if evidence["manifest_sha256"] != expected_hash or evidence["runner"] != os.environ["GITHUB_RUN_ID"]:
            raise ValueError("arming evidence belongs to a different run")
        watch(manifest, azure)


if __name__ == "__main__":
    main()
