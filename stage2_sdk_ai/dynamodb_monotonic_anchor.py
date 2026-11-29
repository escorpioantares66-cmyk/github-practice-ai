"""DynamoDB-backed independent monotonic checkpoint anchor.

Deploy this table in a separately governed AWS account. The application role
is read-only; the operator publisher uses conditional writes for advancement.
"""
from __future__ import annotations

import json
import os
from typing import Any

from .external_monotonic_anchor import (
    MonotonicAnchorUnavailable,
    build_anchor,
    validate_advancement,
    verify_candidate_bundle,
)

TABLE_ENV = "AGENT_SANDBOX_AUDIT_ANCHOR_DYNAMODB_TABLE"
REGION_ENV = "AGENT_SANDBOX_AUDIT_ANCHOR_AWS_REGION"


class DynamoDBAnchorStore:
    """Strongly-consistent reader and conditional-CAS publisher."""

    def __init__(self, client: Any | None = None, *, table_name: str | None = None):
        self.table_name = table_name or os.getenv(TABLE_ENV, "").strip()
        if not self.table_name:
            raise MonotonicAnchorUnavailable("independent anchor table is not configured")
        if client is None:
            try:
                import boto3
            except ImportError as exc:
                raise MonotonicAnchorUnavailable(
                    "DynamoDB anchor support requires boto3"
                ) from exc
            region = (
                os.getenv(REGION_ENV)
                or os.getenv("AWS_REGION")
                or os.getenv("AWS_DEFAULT_REGION")
            )
            client = boto3.client("dynamodb", region_name=region)
        self.client = client

    def read(self, *, store_id: str) -> dict[str, Any]:
        try:
            response = self.client.get_item(
                TableName=self.table_name,
                Key={"store_id": {"S": store_id}},
                ConsistentRead=True,
            )
            item = response.get("Item")
            if not item:
                raise MonotonicAnchorUnavailable("independent anchor record is absent")
            if item.get("store_id", {}).get("S") != store_id:
                raise MonotonicAnchorUnavailable("anchor key identity mismatch")
            anchor = json.loads(item["anchor_json"]["S"])
            generation = int(item["generation"]["N"])
            if anchor.get("generation") != generation:
                raise MonotonicAnchorUnavailable("anchor record generation mismatch")
            return anchor
        except MonotonicAnchorUnavailable:
            raise
        except Exception as exc:
            raise MonotonicAnchorUnavailable("independent anchor read failed") from exc

    @staticmethod
    def _require_candidate_pin(floor: dict[str, Any]) -> None:
        version = floor.get("candidate_version_id")
        if not isinstance(version, str) or not version or version == "null":
            raise MonotonicAnchorUnavailable(
                "anchor publication requires an exact pinned candidate S3 VersionId"
            )

    def bootstrap(
        self, floor: dict[str, Any], *, authority: str, store_id: str,
        candidate_checkpoint: Any,
    ) -> dict[str, Any]:
        """One-time initialization. Never overwrite an existing anchor."""
        self._require_candidate_pin(floor)
        verify_candidate_bundle(
            floor, candidate_checkpoint, authority=authority, store_id=store_id
        )
        anchor = build_anchor(
            floor, authority=authority, store_id=store_id, generation=1
        )
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item={
                    "store_id": {"S": store_id},
                    "generation": {"N": "1"},
                    "anchor_json": {
                        "S": json.dumps(anchor, sort_keys=True, separators=(",", ":"))
                    },
                },
                ConditionExpression="attribute_not_exists(store_id)",
            )
        except Exception as exc:
            raise MonotonicAnchorUnavailable(
                "anchor bootstrap failed or already initialized"
            ) from exc
        return anchor

    def advance(
        self,
        current: dict[str, Any],
        new_floor: dict[str, Any],
        *,
        authority: str,
        store_id: str,
        candidate_checkpoint: Any,
    ) -> dict[str, Any]:
        """Atomic payload-and-generation CAS; stale state is rejected."""
        self._require_candidate_pin(new_floor)
        live = self.read(store_id=store_id)
        if live != current:
            raise MonotonicAnchorUnavailable("publisher state is stale or mismatched")
        proposed = build_anchor(
            new_floor,
            authority=authority,
            store_id=store_id,
            generation=current["generation"] + 1,
        )
        validated = validate_advancement(
            current, proposed, authority=authority, store_id=store_id,
            candidate_checkpoint=candidate_checkpoint,
        )
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item={
                    "store_id": {"S": store_id},
                    "generation": {"N": str(validated["generation"])},
                    "anchor_json": {
                        "S": json.dumps(validated, sort_keys=True, separators=(",", ":"))
                    },
                },
                ConditionExpression="generation = :expected AND anchor_json = :current_anchor",
                ExpressionAttributeValues={
                    ":expected": {"N": str(current["generation"])},
                    ":current_anchor": {
                        "S": json.dumps(current, sort_keys=True, separators=(",", ":"))
                    },
                },
            )
        except Exception as exc:
            raise MonotonicAnchorUnavailable(
                "anchor CAS advancement rejected or failed"
            ) from exc
        return validated


def get_configured_anchor_store(client: Any | None = None) -> DynamoDBAnchorStore:
    return DynamoDBAnchorStore(client)
