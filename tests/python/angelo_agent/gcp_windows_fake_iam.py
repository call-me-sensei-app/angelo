# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline Cloud IAM and single-request Cloud Asset REST fixtures."""

import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit


SIGNING_PROJECT_NUMBER = "123456789012"
TOKEN = "fixture-iam-token"
ANALYSIS_ACTION = ":analyzeIamPolicy?"


def option(args, name):
    prefix = f"--{name}="
    return next((arg[len(prefix):] for arg in args if arg.startswith(prefix)), "")


def emit(text):
    """Print a listing the way gcloud does: an empty one prints nothing at all, not a blank line."""
    sys.stdout.write(text + "\n" if text else "")


def value(root, kind, default):
    if os.environ.get("FAKE_SIGNING_POLICY_DENIED") == kind:
        sys.exit("signing authority read denied")
    first = os.environ.get(f"FAKE_SIGNING_{kind}", default)
    later = os.environ.get(f"FAKE_SIGNING_NEXT_{kind}")
    if later is not None:
        marker = root / f"first-signing-iam-{kind}"
        if marker.exists():
            return later
        marker.touch()
    return first


def etag(root, kind, default):
    field = f"ETAG_{kind}"
    if os.environ.get("FAKE_SIGNING_POLICY_DENIED") == field:
        sys.exit("ERROR: (gcloud) PERMISSION_DENIED: getIamPolicy")
    current = value(root, field, default)
    if kind == "VM" and (root / "signing-iam-drift").exists():
        current += "Drift="
    print(current)


def http_response(status, body):
    sys.stdout.write(f"{body}\n{status}")


def run_analysis_http():
    args = sys.argv[1:]
    project = os.environ["ANGELO_GCP_PROJECT"]
    vm = os.environ["ANGELO_GCP_NAME"]
    account = os.environ.get("FAKE_SIGNING_ACCOUNT", f"{vm}-build@{project}.iam.gserviceaccount.com")
    # These are the flags that make the call a single attempt. Accept any explicit positive timeout.
    expected = ["--disable", "--silent", "--show-error", "--http1.1", "--proto", "=https", "--retry", "0", "--max-time"]
    if (args[:len(expected)] != expected or len(args) != len(expected) + 6
            or not re.fullmatch(r"[1-9][0-9]*", args[len(expected)])
            or args[-5:-1] != ["--header", "@-", "--write-out", "\n%{http_code}"]):
        sys.exit("invalid single-attempt curl invocation")
    headers = f"Authorization: Bearer {TOKEN}\nX-Goog-User-Project: {project}\n"
    if sys.stdin.read() != headers:
        sys.exit("analysis needs the access token via stdin and the explicit quota project")
    url = urlsplit(args[-1])
    scope = url.path.removeprefix("/v1/").removesuffix(":analyzeIamPolicy")
    if (url.scheme != "https" or url.netloc != "cloudasset.googleapis.com" or url.fragment
            or url.path != f"/v1/{scope}:analyzeIamPolicy"
            or not re.fullmatch(r"(organizations/[0-9]+|folders/[0-9]+|projects/[a-z0-9-]+)", scope)):
        sys.exit("invalid Cloud Asset scope URL")
    with Path(os.environ["FAKE_CALLS"]).open("a") as log:
        print(f"GET {args[-1]}", file=log)
    query = parse_qs(url.query, strict_parsing=True)
    [resource] = query.pop("analysisQuery.resourceSelector.fullResourceName")
    if query.pop("analysisQuery.options.expandGroups") != ["true"]:
        sys.exit("analysis requires group expansion")
    permissions = query.pop("analysisQuery.accessSelector.permissions")
    host = resource.removeprefix("//").partition("/")[0].removesuffix(".googleapis.com")
    kind = {"storage": "bucket", "iam": "account", "compute": "vm", "cloudresourcemanager": "project"}.get(host)
    if query or not kind or not permissions or len(set(permissions)) != len(permissions):
        sys.exit("invalid analysis resource or permissions")

    if os.environ.get("FAKE_SIGNING_ANALYSIS_QUOTA") == kind:
        http_response(429, json.dumps({"error": {"status": "RESOURCE_EXHAUSTED"}}))
        return
    if os.environ.get("FAKE_SIGNING_POLICY_DENIED") == f"ANALYSIS_{kind.upper()}":
        http_response(403, json.dumps({"error": {"status": "PERMISSION_DENIED"}}))
        return
    members = [f"serviceAccount:{account}", "user:operator@example.invalid", f"projectOwner:{project}",
               f"projectEditor:{SIGNING_PROJECT_NUMBER}",
               f"serviceAccount:service-{SIGNING_PROJECT_NUMBER}@compute-system.iam.gserviceaccount.com"]
    binding = {"role": "roles/owner", "members": members}
    on_target = {"bucket": "storage.objects.create", "account": "iam.serviceAccounts.actAs",
                 "vm": "compute.instances.setMetadata", "project": "resourcemanager.projects.setIamPolicy"}[kind]
    acl = {"accesses": [{"permission": on_target}],
           "resources": [{"fullResourceName": resource}]}
    default = [{"attachedResourceFullName": resource, "iamBinding": binding, "fullyExplored": True,
                "identityList": {"identities": [{"name": member} for member in members]},
                "accessControlLists": [acl]}] if on_target in permissions else []
    raw = os.environ.get(f"FAKE_SIGNING_ANALYSIS_{kind.upper()}", json.dumps(default))
    partial = os.environ.get("FAKE_SIGNING_ANALYSIS_PARTIAL") == kind
    main = {"analysisQuery": {"scope": scope, "options": {"expandGroups": True},
                              "resourceSelector": {"fullResourceName": resource},
                              "accessSelector": {"permissions": permissions}}, "fullyExplored": not partial}
    # Insert the fixture at the repeated field without repairing truncated or malformed response bytes.
    payload = json.dumps({"fullyExplored": not partial, "mainAnalysis": main})[:-2]
    status = 503 if os.environ.get("FAKE_SIGNING_ANALYSIS_HTTP_ERROR") == kind else 200
    http_response(status, f'{payload}, "analysisResults": {raw}' + "}}")
    if os.environ.get("FAKE_SIGNING_ANALYSIS_TRANSPORT_FAILURE") == kind:
        sys.exit(18)  # An interrupted response must fail even if the captured bytes look complete.


def handle_signing_iam(root, args, project, name, signing_account):
    """Answer one signing IAM read or token acquisition."""
    words = [arg for arg in args if not arg.startswith("--")]
    op = words[:3]
    if words == ["auth", "print-access-token"]:
        emit(value(root, "ACCESS_TOKEN", TOKEN))
    elif op == ["storage", "buckets", "describe"]:
        if "--raw" not in args:
            sys.exit("the formatted signing bucket response has no project number")
        emit(value(root, "BUCKET_INFO", json.dumps(dict(
            name=words[-1].removeprefix("gs://"), projectNumber=SIGNING_PROJECT_NUMBER,
            iamConfiguration=dict(uniformBucketLevelAccess={"enabled": True}, publicAccessPrevention="enforced")))))
    elif op == ["storage", "buckets", "get-iam-policy"]:
        emit(value(root, "BUCKET_IAM", json.dumps({"bindings": [
            {"role": "roles/storage.objectAdmin", "members": [f"serviceAccount:{signing_account}"]}], "etag": "CAE="})))
    elif op == ["storage", "managed-folders", "list"]:
        if option(args, "format") != "json":
            sys.exit("managed-folder list needs structured output")
        emit(value(root, "MANAGED_FOLDERS", "[]"))
    elif words[:2] == ["projects", "describe"]:
        emit(value(root, "PROJECT_INFO", json.dumps(dict(projectId=words[-1], projectNumber=int(SIGNING_PROJECT_NUMBER)))))
    elif words[:2] == ["projects", "get-ancestors"]:
        emit(value(root, "ANCESTORS", f"project\t{project}\norganization\t967537515409").rstrip("\n"))
    elif op == ["resource-manager", "org-policies", "describe"]:
        emit(value(root, "ORG_POLICY", json.dumps(
            {"booleanPolicy": {"enforced": True}, "constraint": f"constraints/{words[-1]}"})))
    elif words[:2] == ["asset", "analyze-iam-policy"]:
        sys.exit("analysis must bypass the retrying SDK client")
    elif words[:2] == ["organizations", "get-iam-policy"]:
        etag(root, "ORGANIZATION", "BwOrg=")
    elif op == ["resource-manager", "folders", "get-iam-policy"]:
        etag(root, "FOLDER", "BwFolder=")
    elif words[:2] == ["projects", "get-iam-policy"]:
        etag(root, "PROJECT", "BwProject=")
    elif op == ["iam", "service-accounts", "get-iam-policy"]:
        etag(root, "ACCOUNT", "ACAB")
    elif words == ["iam", "service-accounts", "keys", "list"]:
        if set(args) != {*words, f"--project={project}", f"--iam-account={signing_account}",
                         "--managed-by=user", "--format=json"}:
            sys.exit("list every user-managed builder key without filtering disabled keys")
        emit(value(root, "ACCOUNT_KEYS", "[]"))
    elif op == ["compute", "instances", "get-iam-policy"]:
        etag(root, "VM", "ACAB")
    elif op == ["iam", "roles", "list"]:
        scopes = {arg.partition("=")[0] for arg in args} & {"--organization", "--project"}
        if len(scopes) != 1 or "--show-deleted" not in args:
            sys.exit("ERROR: (gcloud.iam.roles.list) one scope and --show-deleted are required")
        kind = scopes.pop().removeprefix("--").upper()
        default = f"projects/{project}/roles/fixtureOperator\tBwRole=" if kind == "PROJECT" else ""
        emit(value(root, f"ROLES_{kind}", default))
    else:
        return False
    return True
