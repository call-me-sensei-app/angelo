#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Builds, signs, and verifies Angelo's remote Media Studio model catalog (``models.json``).

Uses the same Ed25519 key infrastructure as ``sign_update_feed.py`` (Cloud KMS in production, local
PKCS#8 PEM key file for rehearsals/tests), separated cryptographically by
``model_catalog_feed.SIGNING_CONTEXT`` (``angelo-model-catalog-v1\\n``). Every built payload and
signed envelope is validated through ``model_catalog_feed`` before writing.

Commands, from the repository root::

    python3 scripts/angelo/sign_model_catalog.py build catalog_models.json --sequence 1 \\
        --out payload.json
    python3 scripts/angelo/sign_model_catalog.py sign payload.json --key-id 2026-10 \\
        --kms "$ANGELO_UPDATE_FEED_KMS_KEY" --out models.json
    python3 scripts/angelo/sign_model_catalog.py verify models.json
"""

import argparse
import base64
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import ed25519, model_catalog_feed, update_feed  # noqa: E402
import sign_update_feed  # noqa: E402


class CatalogToolError(Exception):
    pass


def previous_sequence(path):
    """Read the integer sequence from a previously published signed catalog envelope."""
    envelope = json.loads(Path(path).read_text(encoding="utf-8"))
    payload = json.loads(base64.b64decode(envelope["payload"]))
    seq = payload.get("sequence")
    if type(seq) is not int or seq < 1:
        raise CatalogToolError("%s does not contain a valid catalog sequence" % path)
    return seq


def build_payload(source_path, sequence, *, previous=None, expires_days=180, as_of="", now=None, allow_skipped=False):
    """Build and validate a canonical model-catalog payload JSON document (bytes)."""
    if previous is not None and sequence <= previous:
        raise CatalogToolError("--sequence %d must be greater than previous catalog sequence %d" % (sequence, previous))
    raw = json.loads(Path(source_path).read_text(encoding="utf-8"))
    if isinstance(raw, list):
        models, source_as_of = raw, ""
    elif isinstance(raw, dict) and isinstance(raw.get("models"), list):
        models, source_as_of = raw["models"], str(raw.get("as_of") or "")
    else:
        raise CatalogToolError("%s must be a JSON array of models or an object with a 'models' array" % source_path)
    stamp = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    document = {
        "schema": 1,
        "sequence": sequence,
        "issued": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires": (stamp + timedelta(days=expires_days)).strftime("%Y-%m-%dT%H:%M:%SZ") if expires_days > 0 else "",
        "as_of": as_of or source_as_of or stamp.strftime("%Y-%m-%d"),
        "models": models,
    }
    payload = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")
    try:
        catalog = model_catalog_feed.parse_payload(payload, now=stamp, min_sequence=(previous or 0) + 1)
    except model_catalog_feed.CatalogFeedError as error:
        raise CatalogToolError("the app would refuse this catalog (%s): %s" % (error.code, error)) from None
    if catalog.skipped and not allow_skipped:
        names = ", ".join("%s (%s)" % item for item in catalog.skipped)
        raise CatalogToolError("models were skipped by current client schema (pass --allow-skipped if intended): %s" % names)
    return payload


def sign_payload(payload, key_id, sign_with, *, now=None):
    """Sign canonical catalog payload bytes and verify via ``model_catalog_feed.open_catalog``."""
    if len(payload) > model_catalog_feed.MAX_PAYLOAD:
        raise CatalogToolError("the catalog payload is larger than %d bytes" % model_catalog_feed.MAX_PAYLOAD)
    message = model_catalog_feed.SIGNING_CONTEXT + payload
    signature = sign_with.sign(message)
    public = sign_with.public_key()
    if not ed25519.verify(public, message, signature):
        raise CatalogToolError("the signature does not verify with the key's public key: nothing was written")
    envelope = {
        "format": model_catalog_feed.FORMAT,
        "version": 1,
        "key_id": key_id,
        "payload": base64.b64encode(payload).decode("ascii"),
        "signature": base64.b64encode(signature).decode("ascii"),
    }
    raw = (json.dumps(envelope, indent=2) + "\n").encode("utf-8")
    try:
        model_catalog_feed.open_catalog(raw, keys={key_id: public}, now=now)
    except model_catalog_feed.CatalogFeedError as error:
        raise CatalogToolError("signed catalog failed verification (%s): %s" % (error.code, error)) from None
    return raw


def verify(raw, keys, *, min_sequence=0, now=None):
    """Verify and parse signed catalog envelope bytes using the app's own verifier."""
    return model_catalog_feed.open_catalog(raw, keys=keys, now=now, min_sequence=min_sequence)


def main(argv=None, out=sys.stdout):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="build and validate a model catalog payload")
    build.add_argument("source", help="JSON file containing models list or {models, as_of}")
    build.add_argument("--sequence", type=int, required=True, help="strictly increasing catalog sequence")
    build.add_argument("--previous", help="previously published signed models.json (enforces sequence > previous)")
    build.add_argument("--expires-days", type=int, default=180)
    build.add_argument("--as-of", default="", help="YYYY-MM-DD pricing snapshot date")
    build.add_argument("--allow-skipped", action="store_true", help="allow entries gated out on current client schema")
    build.add_argument("--out", required=True)

    sign = commands.add_parser("sign", help="sign a catalog payload with Cloud KMS or a rehearsal key file")
    sign.add_argument("payload")
    sign.add_argument("--key-id", required=True)
    sign.add_argument("--kms", help="Cloud KMS Ed25519 key version resource name")
    sign.add_argument("--key-file", help="local PKCS#8 Ed25519 private key PEM (rehearsal/tests only)")
    sign.add_argument("--out", required=True)

    check = commands.add_parser("verify", help="verify a signed models.json exactly as the app does")
    check.add_argument("catalog")
    check.add_argument("--keys", default=str(update_feed.KEYS_FILE))
    check.add_argument("--min-sequence", type=int, default=0)

    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            prev = previous_sequence(args.previous) if args.previous else None
            payload = build_payload(
                args.source, args.sequence, previous=prev, expires_days=args.expires_days,
                as_of=args.as_of, allow_skipped=args.allow_skipped,
            )
            sign_update_feed._write(args.out, payload + b"\n")
            parsed = model_catalog_feed.parse_payload(payload)
            print("built %s (sequence %d, %d models, %d skipped)" % (
                args.out, parsed.sequence, len(parsed.models), len(parsed.skipped)), file=out)
        elif args.command == "sign":
            payload = Path(args.payload).read_bytes()
            raw = sign_payload(payload, args.key_id, sign_update_feed.signer(args))
            sign_update_feed._write(args.out, raw)
            print("signed %s with key %s" % (args.out, args.key_id), file=out)
        elif args.command == "verify":
            keys = update_feed.load_keys(args.keys)
            catalog = verify(Path(args.catalog).read_bytes(), keys, min_sequence=args.min_sequence)
            print("ok: model catalog sequence %d (%d models, %d skipped, as_of %s, expires %s)" % (
                catalog.sequence, len(catalog.models), len(catalog.skipped), catalog.as_of, catalog.expires or "none"),
                file=out)
    except (CatalogToolError, sign_update_feed.FeedToolError, model_catalog_feed.CatalogFeedError, OSError, ValueError) as error:
        print("error: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
