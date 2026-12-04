"""DynamoDB-backed independent monotonic checkpoint anchor.

The publisher uses read-only DynamoDB access and sends all lifecycle writes to
a separately authenticated publication-intent broker. Genesis bootstrap is a
separate operation and must run only under its separately authorized principal.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable

from .external_monotonic_anchor import (
    MonotonicAnchorUnavailable,
    build_anchor,
    validate_advancement,
    verify_candidate_bundle,
)
from .publication_intent_broker import PublicationIntentBrokerClient

TABLE_ENV = "AGENT_SANDBOX_AUDIT_ANCHOR_DYNAMODB_TABLE"
REGION_ENV = "AGENT_SANDBOX_AUDIT_ANCHOR_AWS_REGION"
INTENT_TABLE_ENV = "AGENT_SANDBOX_AUDIT_PUBLICATION_INTENT_DYNAMODB_TABLE"
BROKER_URL_ENV = "AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_URL"
BROKER_CA_ENV = "AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_CA_FILE"
BROKER_CLIENT_CERT_ENV = "AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_CLIENT_CERT_FILE"
BROKER_CLIENT_KEY_ENV = "AGENT_SANDBOX_AUDIT_PUBLICATION_BROKER_CLIENT_KEY_FILE"


class DynamoDBAnchorBootstrapper:
    """One-time genesis writer intended only for a separately authorized identity."""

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
        """Initialize an empty namespace using caller-supplied bootstrap credentials."""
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


class DynamoDBAnchorStore:
    """Strongly-consistent reader and conditional-CAS publisher."""

    def __init__(
        self, client: Any | None = None, *, table_name: str | None = None,
        intent_table_name: str | None = None,
        publication_broker: Any | None = None,
    ):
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
        self.intent_table_name = intent_table_name or os.getenv(INTENT_TABLE_ENV, "").strip()
        self.publication_broker = publication_broker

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

    def advance(
        self,
        current: dict[str, Any],
        new_floor: dict[str, Any],
        *,
        authority: str,
        store_id: str,
        candidate_checkpoint: Any,
        intent_id: str | None = None,
        transition_proof_factory: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Advance only through a signed publication intent transaction."""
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
        # Direct conditional PutItem is retired. Advancement must use the
        # transaction adapter so no publisher can bypass the intent fence.
        broker = self.publication_broker
        if not all(
            callable(getattr(broker, method, None))
            for method in ("open_intent", "commit_intent")
        ):
            raise MonotonicAnchorUnavailable(
                "a separately authenticated publication-intent broker is required"
            )
        if not isinstance(intent_id, str) or not intent_id:
            raise MonotonicAnchorUnavailable("publication intent ID is required")
        if not callable(transition_proof_factory):
            raise MonotonicAnchorUnavailable("signed transition proof factory is required")
        current_item = self.client.get_item(
            TableName=self.table_name, Key={"store_id": {"S": store_id}},
            ConsistentRead=True,
        ).get("Item")
        if not current_item or not isinstance(current_item.get("anchor_json", {}).get("S"), str):
            raise MonotonicAnchorUnavailable("current anchor payload unavailable")
        reservation = broker.open_intent(
            store_id=store_id, intent_id=intent_id,
            expected_generation=current["generation"],
            expected_anchor_json=current_item["anchor_json"]["S"],
            proposed_anchor=validated,
            authority=authority,
            candidate_checkpoint=candidate_checkpoint,
        )
        if (
            not isinstance(reservation, dict)
            or reservation.get("status") != "OPEN"
            or reservation.get("store_id") != store_id
            or reservation.get("intent_id") != intent_id
            or reservation.get("expected_generation") != current["generation"]
            or isinstance(reservation.get("fencing_token"), bool)
            or not isinstance(reservation.get("fencing_token"), int)
            or isinstance(reservation.get("transition_version"), bool)
            or not isinstance(reservation.get("transition_version"), int)
        ):
            raise MonotonicAnchorUnavailable("broker reservation response failed scope validation")
        try:
            transition_proof = transition_proof_factory(reservation)
        except Exception as exc:
            # Leave the durable OPEN reservation blocking other writers.
            # Recovery/fencing must be explicit; do not auto-abandon.
            raise MonotonicAnchorUnavailable("transition proof issuance failed; intent remains open") from exc  # noqa: E501
        committed = broker.commit_intent(
            store_id=store_id, intent_id=intent_id,
            expected_generation=current["generation"], proof=transition_proof,
        )
        if (
            not isinstance(committed, dict)
            or committed.get("status") != "COMMITTED"
            or committed.get("store_id") != store_id
            or committed.get("intent_id") != intent_id
        ):
            raise MonotonicAnchorUnavailable("broker commit response failed scope validation")
        return validated

def get_configured_anchor_store(
    client: Any | None = None,
    *,
    publication_broker: Any | None = None,
) -> DynamoDBAnchorStore:
    """Build a read-only publisher store and its configured remote broker client."""
    if publication_broker is None:
        values = {
            "url": os.getenv(BROKER_URL_ENV, "").strip(),
            "ca": os.getenv(BROKER_CA_ENV, "").strip(),
            "cert": os.getenv(BROKER_CLIENT_CERT_ENV, "").strip(),
            "key": os.getenv(BROKER_CLIENT_KEY_ENV, "").strip(),
        }
        if any(values.values()) and not all(values.values()):
            raise MonotonicAnchorUnavailable(
                "all publication broker URL/CA/client certificate settings are required"
            )
        if all(values.values()):
            publication_broker = PublicationIntentBrokerClient(
                values["url"],
                ca_file=values["ca"],
                client_cert_file=values["cert"],
                client_key_file=values["key"],
            )
    return DynamoDBAnchorStore(client, publication_broker=publication_broker)
