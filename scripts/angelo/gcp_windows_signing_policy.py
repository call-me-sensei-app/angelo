# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate signing IAM snapshots and run the admission-only Cloud Asset queries."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlencode


PERMISSIONS = {
    "bucket": ("storage.objects.create", "storage.objects.delete", "storage.objects.update",
               "storage.objects.setIamPolicy", "storage.objects.restore", "storage.buckets.update",
               "storage.buckets.delete", "storage.buckets.setIamPolicy", "storage.managedFolders.create",
               "storage.managedFolders.setIamPolicy", "storage.folders.create", "storage.folders.delete",
               "storage.folders.rename"),
    "account": ("iam.serviceAccounts.actAs", "iam.serviceAccounts.getAccessToken", "iam.serviceAccounts.signBlob",
                "iam.serviceAccounts.signJwt", "iam.serviceAccounts.implicitDelegation",
                "iam.serviceAccounts.getOpenIdToken", "iam.serviceAccounts.setIamPolicy",
                "iam.serviceAccountKeys.create", "iam.serviceAccountKeys.upload"),
    "vm": ("compute.instances.setMetadata", "compute.instances.setServiceAccount", "compute.instances.setIamPolicy",
           "compute.instances.attachDisk", "compute.instances.detachDisk", "compute.disks.setIamPolicy",
           "compute.disks.update", "compute.disks.use", "compute.disks.useReadOnly", "compute.disks.createSnapshot",
           "compute.snapshots.create", "compute.images.create"),
    "project": ("resourcemanager.projects.setIamPolicy", "resourcemanager.folders.setIamPolicy",
                "resourcemanager.organizations.setIamPolicy", "resourcemanager.projects.move", "iam.roles.create",
                "iam.roles.update", "compute.projects.setCommonInstanceMetadata", "orgpolicy.policy.set"),
}
SCOPES = {"project": "projects", "folder": "folders", "organization": "organizations"}
# Fixed Google-owned service-agent hosts only. A gcp-sa-* address is not exempt by pattern (2.2.0 review r3): the
# agents that hold writer permissions are named, each by exact address, in ANGELO_GCP_SIGNING_ACCEPTED_WRITERS.
AGENT_HOSTS = r"(?:compute-system|dataflow-service-producer-prod|container-engine-robot)"
SERVICE_AGENT = r"serviceAccount:service-[0-9]+@gcp-sa-[a-z0-9-]+\.iam\.gserviceaccount\.com"
SERVICE_ACCOUNT = r"serviceAccount:[a-z0-9-]+@[a-z0-9.-]+\.gserviceaccount\.com"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "ambiguous JSON response with duplicate keys")
    return fields


def invalid_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def decode_json(raw):
    return json.loads(raw, object_pairs_hook=unique_keys, parse_constant=invalid_constant)


def read_json(path):
    return decode_json(path.read_bytes())


def record_field(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[!-~]+", value)) and "|" not in value


def list_field(obj, key):
    values = obj.get(key, [])
    require(isinstance(values, list), f"invalid {key} list")
    return values


def convenience_members(project_id, number):
    return {f"{kind}:{ref}" for kind in ("projectOwner", "projectEditor", "projectViewer")
            for ref in (project_id, number)}


def check_bucket(project_id, name, builder, bucket, policy, project):
    number = str(project["projectNumber"])
    require(project["projectId"] == project_id and re.fullmatch(r"[1-9][0-9]*", number)
            and str(bucket["projectNumber"]) == number, "signing bucket does not belong to the builder project")
    iam = bucket["iamConfiguration"]
    require(bucket["name"] == name and iam["uniformBucketLevelAccess"]["enabled"] is True
            and iam["publicAccessPrevention"] == "enforced", "expected the private builder bucket")
    allowed = {builder} | convenience_members(project_id, number)
    bindings = list_field(policy, "bindings")
    for binding in bindings:
        require(record_field(binding["role"]), "bucket IAM has an invalid role")
        members = list_field(binding, "members")
        require(all(record_field(member) for member in members), "bucket IAM has an invalid member")
        require(set(members) <= allowed,
                "bucket IAM includes a principal outside the builder and its project convenience members")
    require(any(binding["role"] == "roles/storage.objectAdmin" and builder in binding["members"]
                and "condition" not in binding for binding in bindings),
            "bucket IAM must grant the builder unconditional Storage Object Admin")
    require(record_field(policy.get("etag")), "bucket IAM has no valid etag")
    return number


def ancestors(project_id, number, path):
    rows = [tuple(line.split()) for line in path.read_text().splitlines()]
    require(rows and rows[0] in (("project", project_id), ("project", number)), "invalid project ancestry")
    parent_kinds = []
    for kind, ref in rows[1:]:
        require(kind in ("folder", "organization") and re.fullmatch(r"[1-9][0-9]*", ref), "invalid project ancestor")
        parent_kinds.append(kind)
    require(len(set(rows)) == len(rows) and parent_kinds == sorted(parent_kinds)
            and parent_kinds.count("organization") <= 1, "ambiguous project ancestry")
    return rows


def etag(path):
    lines = path.read_text().splitlines()
    require(len(lines) == 1 and record_field(lines[0]), f"{path.name} has no valid IAM etag")
    return lines[0]


def roles(path):
    rows = [tuple(line.split()) for line in path.read_text().splitlines()]
    require(all(len(row) == 2 and all(map(record_field, row)) for row in rows)
            and len(set(row[0] for row in rows)) == len(rows), f"{path.name} has invalid custom roles")
    return sorted(rows)


def accepted_writers(raw):
    members = [member for member in raw.split(",") if member]
    require(all(re.fullmatch(SERVICE_ACCOUNT, member) for member in members),
            "ANGELO_GCP_SIGNING_ACCEPTED_WRITERS names something other than service accounts")
    return frozenset(members)


def snapshot_inputs(project, bucket, account, accepted, directory):
    # Validate all prerequisites that need no analysis, before spending any quota.
    accepted_writers(accepted)
    settings = read_json(directory / "bucket")
    bucket_iam = read_json(directory / "bucket-iam")
    number = check_bucket(project, bucket, f"serviceAccount:{account}", settings, bucket_iam,
                          read_json(directory / "project"))
    policy = read_json(directory / "org-policy")
    require(policy.get("constraint") == "constraints/iam.disableCrossProjectServiceAccountUsage"
            and policy.get("booleanPolicy", {}).get("enforced") is True,
            "cross-project service account use is not prohibited for the builder project")
    chain = ancestors(project, number, directory / "ancestors")
    kind, ref = chain[-1]
    scope = f"{SCOPES[kind]}/{ref if kind != 'project' else project}"
    folders = read_json(directory / "managed-folders")
    require(folders == [], "the builder bucket has managed folders or the list is invalid")
    keys = read_json(directory / "account-keys")
    require(keys == [], "the builder service account has user-managed keys or the list is invalid")
    return scope, dict(project_number=number, bucket=settings, bucket_iam=bucket_iam,
                       org_policy=policy, ancestors=chain, managed_folders=folders, user_managed_keys=keys)


def write_snapshot(project, bucket, account, accepted, raw_directory):
    directory = Path(raw_directory)
    scope, inputs = snapshot_inputs(project, bucket, account, accepted, directory)
    policies = [(kind, ref, etag(directory / f"{kind}-{ref}.etag")) for kind, ref in inputs["ancestors"]]
    custom_roles = [(kind, ref, roles(directory / f"{kind}-{ref}.roles"))
                    for kind, ref in inputs["ancestors"] if kind in ("organization", "project")]
    inputs.update(policies=policies, custom_roles=custom_roles,
                  account_etag=etag(directory / "account.etag"), vm_etag=etag(directory / "vm.etag"))
    canonical = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode("ascii")
    (directory / "canonical").write_bytes(canonical)
    print(scope, inputs["project_number"], hashlib.sha256(canonical).hexdigest(), sep="|")


def operator(identity, number, project, builder):
    return (identity == builder or identity.startswith(("user:", "group:"))
            or identity in convenience_members(project, number)
            or bool(re.fullmatch(rf"serviceAccount:(?:service-{number}@{AGENT_HOSTS}\.iam\.gserviceaccount\.com"
                                 rf"|{number}@cloudservices\.gserviceaccount\.com)", identity)))


def analyzed_values(rows, field):
    values = []
    require(rows, f"IAM analysis result has no {field} entries")
    for row in rows:
        value = row[field]
        state = row.get("analysisState", {})
        require(record_field(value) and state.get("code", "OK") == "OK", f"incomplete IAM analysis {field}")
        values.append(value)
    return values


def writer_exceptions(response, kind, scope, target, number, project, builder, accepted):
    main = response["mainAnalysis"]
    require(response.get("fullyExplored") is True and main.get("fullyExplored") is True
            and not list_field(main, "nonCriticalErrors"), f"{kind} IAM analysis was not fully explored")
    query = main["analysisQuery"]
    scopes = {scope, f"projects/{number}"} if scope == f"projects/{project}" else {scope}
    targets = {target, re.sub(rf"/projects/{re.escape(project)}(?=/|$)", f"/projects/{number}", target)}
    require(query["scope"] in scopes and query["options"]["expandGroups"] is True
            and query["resourceSelector"]["fullResourceName"] in targets
            and set(list_field(query["accessSelector"], "permissions")) == set(PERMISSIONS[kind]),
            "IAM analysis does not match the requested scope, resource and permissions")
    exceptions = set()
    for result in list_field(main, "analysisResults"):
        require(result.get("fullyExplored") is True, f"{kind} IAM binding analysis was not fully explored")
        binding = result["iamBinding"]
        resource, role = result["attachedResourceFullName"], binding["role"]
        require(record_field(resource) and resource.startswith("//") and record_field(role),
                "invalid IAM binding resource or role")
        members = list_field(binding, "members")
        require(members and all(map(record_field, members)), "IAM analysis binding has no valid members")
        identities = set(members) | set(analyzed_values(list_field(result["identityList"], "identities"), "name"))
        acls = list_field(result, "accessControlLists")
        require(acls, "IAM binding analysis has no access control lists")
        for acl in acls:
            analyzed_values(list_field(acl, "resources"), "fullResourceName")
            permissions = sorted(set(analyzed_values(list_field(acl, "accesses"), "permission")))
            require(set(permissions) <= set(PERMISSIONS[kind]), "IAM analysis contains an unrequested permission")
            # Conditions can change without a policy update. Count every reported binding, for any evaluation.
            evaluated_role = role + " (conditional)" if "condition" in binding or "conditionEvaluation" in acl else role
            for identity in sorted(identities):
                if operator(identity, number, project, builder):
                    continue
                agent = " (a Google service agent address, not exempt by pattern: read the project IAM policy, " \
                        "review the agent and name its exact address)" if re.fullmatch(SERVICE_AGENT, identity) else ""
                require(identity in accepted, f"{identity} can {','.join(permissions)} on {resource} through "
                        f"{evaluated_role}{agent}; accept it only by review (ANGELO_GCP_SIGNING_ACCEPTED_WRITERS)")
                exceptions.add(f"{identity}|{resource}|{evaluated_role}")
    return exceptions


def analyze_once(scope, resource, permissions, headers):
    query = [
        ("analysisQuery.resourceSelector.fullResourceName", resource),
        ("analysisQuery.options.expandGroups", "true"),
        *(("analysisQuery.accessSelector.permissions", permission) for permission in permissions),
    ]
    url = f"https://cloudasset.googleapis.com/v1/{scope}:analyzeIamPolicy?{urlencode(query)}"
    # Disable curlrc, retries and redirects. A fresh HTTP/1.1 connection per query avoids HTTP/2 stream retries.
    result = subprocess.run(["curl", "--disable", "--silent", "--show-error", "--http1.1", "--proto", "=https",
                             "--retry", "0", "--max-time", "60", "--header", "@-", "--write-out", "\n%{http_code}", url],
                            input=headers, capture_output=True)
    require(result.returncode == 0, "IAM analysis transport failed before a complete HTTP response")
    body, _, status = result.stdout.rpartition(b"\n")
    if status != b"200":
        # Report only the API status tag. Error bodies and transport diagnostics can contain request details.
        try:
            tag = decode_json(body)["error"]["status"]
        except (KeyError, TypeError, ValueError):
            tag = ""
        detail = f" ({tag})" if isinstance(tag, str) and re.fullmatch(r"[A-Z_]+", tag) else ""
        status_label = status.decode("ascii") if re.fullmatch(rb"[0-9]{3}", status) else "unknown"
        raise ValueError(f"IAM analysis HTTP {status_label}{detail}")
    return decode_json(body)


def admit(project, zone, vm, bucket, account, raw_accepted, scope, number):
    accepted = accepted_writers(raw_accepted)
    auth = subprocess.run(["gcloud", f"--project={project}", "auth", "print-access-token"],
                          stdin=subprocess.DEVNULL, capture_output=True)
    token = auth.stdout.removesuffix(b"\n")
    require(auth.returncode == 0 and re.fullmatch(rb"[-a-zA-Z0-9._~+/]+=*", token),
            "could not obtain an access token for IAM analysis")
    # Send the token via stdin so it never appears in a process argument or a diagnostic file.
    headers = b"Authorization: Bearer " + token + b"\nX-Goog-User-Project: " + project.encode("ascii") + b"\n"
    resources = {
        "bucket": f"//storage.googleapis.com/projects/_/buckets/{bucket}",
        "account": f"//iam.googleapis.com/projects/{project}/serviceAccounts/{account}",
        "vm": f"//compute.googleapis.com/projects/{project}/zones/{zone}/instances/{vm}",
        "project": f"//cloudresourcemanager.googleapis.com/projects/{project}",
    }
    exceptions = set()
    for kind, resource in resources.items():
        try:
            response = analyze_once(scope, resource, PERMISSIONS[kind], headers)
            exceptions.update(writer_exceptions(response, kind, scope, resource, number, project,
                                                f"serviceAccount:{account}", accepted))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f"{kind} query: {error}") from error
    print("\n".join(sorted(exceptions)) or "-")


def check_sealed(raw_accepted, sealed_path):
    accepted = accepted_writers(raw_accepted)
    raw = Path(sealed_path).read_bytes()
    if raw == b"-\n":
        return
    lines = raw.decode("ascii").splitlines()
    require(lines and lines == sorted(set(lines)) and raw == ("\n".join(lines) + "\n").encode("ascii"),
            "sealed writer exceptions are incomplete or noncanonical")
    for line in lines:
        identity, resource, role = line.split("|")
        require(re.fullmatch(SERVICE_ACCOUNT, identity) and record_field(resource) and resource.startswith("//")
                and record_field(role.removesuffix(" (conditional)")), "invalid sealed writer exception")
        require(identity in accepted, f"sealed exception {line} is no longer an accepted writer")


if __name__ == "__main__":
    try:
        mode, *args = sys.argv[1:]
        if mode == "snapshot":
            write_snapshot(*args)
        elif mode == "analyze-admission":
            admit(*args)
        elif mode == "sealed":
            check_sealed(*args)
        else:
            raise ValueError(f"unknown mode {mode}")
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        sys.exit(f"REFUSED: signing IAM policy: {error}")
