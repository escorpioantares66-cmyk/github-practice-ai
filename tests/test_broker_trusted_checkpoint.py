"""Broker-side independent checkpoint pin verification tests."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
import yaml

from stage2_sdk_ai import (
    external_monotonic_anchor as anchor,
)
from stage2_sdk_ai import (
    publication_intent_broker as broker,
)
from stage2_sdk_ai.publication_intent_security import CertificateScopeRegistry

AUTHORITY = "sandbox"
STORE_ID = "broker-store-test"
NOW = 1_000.0


def _floor(
    *, sequence, created_at, head_hash, checkpoint_id,
    candidate_version_id, candidate_sequence, candidate_created_at,
    candidate_head_hash, candidate_checkpoint_id,
):
    return {
        "authority": AUTHORITY,
        "store_id": STORE_ID,
        "sequence": sequence,
        "head_hash": head_hash,
        "legacy_entries": 0,
        "created_at": created_at,
        "checkpoint_id": checkpoint_id,
        "candidate_version_id": candidate_version_id,
        "candidate_sequence": candidate_sequence,
        "candidate_head_hash": candidate_head_hash,
        "candidate_legacy_entries": 0,
        "candidate_created_at": candidate_created_at,
        "candidate_checkpoint_id": candidate_checkpoint_id,
    }


def _scenario(*, candidate_created_at=1_020.0):
    current_floor = _floor(
        sequence=3,
        created_at=900.0,
        head_hash="3" * 64,
        checkpoint_id="a" * 32,
        candidate_version_id="candidate-v1",
        candidate_sequence=4,
        candidate_created_at=950.0,
        candidate_head_hash="4" * 64,
        candidate_checkpoint_id="b" * 32,
    )
    proposed_floor = _floor(
        sequence=4,
        created_at=980.0,
        head_hash="4" * 64,
        checkpoint_id="b" * 32,
        candidate_version_id="candidate-v2",
        candidate_sequence=5,
        candidate_created_at=candidate_created_at,
        candidate_head_hash="5" * 64,
        candidate_checkpoint_id="c" * 32,
    )
    current = anchor.build_anchor(
        current_floor, authority=AUTHORITY, store_id=STORE_ID, generation=1
    )
    proposed = anchor.build_anchor(
        proposed_floor, authority=AUTHORITY, store_id=STORE_ID, generation=2
    )
    candidate = {
        "format_version": 1,
        "authority": AUTHORITY,
        "store_id": STORE_ID,
        "sequence": 5,
        "head_hash": "5" * 64,
        "legacy_entries": 0,
        "created_at": candidate_created_at,
        "checkpoint_id": "c" * 32,
    }
    payload = {
        "store_id": STORE_ID,
        "intent_id": "intent-test",
        "authority": AUTHORITY,
        "expected_generation": 1,
        "expected_anchor_json": json.dumps(
            current, sort_keys=True, separators=(",", ":")
        ),
        "proposed_anchor": proposed,
        "candidate_checkpoint": candidate,
    }
    return current, proposed_floor, candidate, payload


class _FakeAdapter:
    anchor_table = "anchor-table"

    def __init__(self, current):
        self.current = current
        self.calls = []

    def open_intent(self, **kwargs):
        self.calls.append(kwargs)
        return {"status": "OPEN", "store_id": kwargs["store_id"]}

    @staticmethod
    def _anchor_key(store_id):
        return {"store_id": {"S": store_id}}

    def _read(self, table, key):
        assert table == self.anchor_table
        return {
            "generation": {"N": str(self.current["generation"])},
            "anchor_json": {
                "S": json.dumps(self.current, sort_keys=True, separators=(",", ":"))
            },
        }


class _FakeBody(io.BytesIO):
    pass


class _FakeS3:
    def __init__(self, floor, candidate, *, returned_version="candidate-v2"):
        self.objects = {
            "trusted-floor.json": json.dumps(floor).encode(),
            "candidate.json": json.dumps(candidate).encode(),
        }
        self.returned_version = returned_version
        self.calls = []

    def get_object(self, **kwargs):
        self.calls.append(dict(kwargs))
        key = kwargs["Key"]
        return {
            "Body": _FakeBody(self.objects[key]),
            **({"VersionId": self.returned_version} if "VersionId" in kwargs else {}),
        }


def _authz():
    registry = CertificateScopeRegistry({"c" * 64: frozenset({(AUTHORITY, STORE_ID)})})
    return {"scope_registry": registry, "client_cert_sha256": "c" * 64}


def _validator(adapter, s3):
    return broker.make_anchor_advancement_validator(
        adapter,
        s3_client=s3,
        bucket="broker-trust-bucket",
        checkpoint_key="candidate.json",
        trusted_floor_key="trusted-floor.json",
        store_id=STORE_ID,
        now=lambda: NOW,
        max_future_skew_seconds=30.0,
        audit_history_verifier=lambda **kwargs: {
            "valid": True,
            "policy_accepted": True,
            "external_anchor_verified": True,
            "anchor_advancement_verified": True,
            "trusted_floor_verified": True,
            "candidate_version_pinned": True,
            "authority": AUTHORITY,
            "store_id": STORE_ID,
            "unanchored_suffix": 0,
        },
    )


def _assert_rejected_without_reservation(current, payload, s3):
    adapter = _FakeAdapter(current)
    validator = _validator(adapter, s3)
    with pytest.raises(broker.BrokerRequestError):
        broker.dispatch_broker_request(
            adapter,
            "/v1/intents/open",
            payload,
            open_intent_validator=validator,
            **_authz(),
        )
    assert adapter.calls == []


def test_broker_requires_all_trusted_store_settings(monkeypatch):
    current, _, _, _ = _scenario()
    for name in (
        "AGENT_AUDIT_CHECKPOINT_S3_BUCKET",
        "AGENT_SANDBOX_AUDIT_CHECKPOINT_S3_KEY",
        "AGENT_SANDBOX_AUDIT_CHECKPOINT_FLOOR_S3_KEY",
        "AGENT_SANDBOX_AUDIT_STORE_ID",
        "AGENT_SANDBOX_AUDIT_CHECKPOINT_MAX_FUTURE_SKEW_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(broker.BrokerRequestError):
        broker.make_anchor_advancement_validator(
            _FakeAdapter(current), s3_client=object()
        )


def test_broker_rejects_audit_history_failure_before_reservation():
    current, floor, candidate, payload = _scenario()
    adapter = _FakeAdapter(current)
    validator = broker.make_anchor_advancement_validator(
        adapter,
        s3_client=_FakeS3(floor, candidate),
        bucket="broker-trust-bucket",
        checkpoint_key="candidate.json",
        trusted_floor_key="trusted-floor.json",
        store_id=STORE_ID,
        now=lambda: NOW,
        max_future_skew_seconds=30.0,
        audit_history_verifier=lambda **kwargs: {
            "valid": True,
            "policy_accepted": False,
            "external_anchor_verified": True,
            "anchor_advancement_verified": True,
            "trusted_floor_verified": True,
            "candidate_version_pinned": True,
            "authority": AUTHORITY,
            "store_id": STORE_ID,
            "unanchored_suffix": 0,
        },
    )
    with pytest.raises(broker.BrokerRequestError, match="audit-history"):
        broker.dispatch_broker_request(
            adapter, "/v1/intents/open", payload,
            open_intent_validator=validator, **_authz(),
        )
    assert adapter.calls == []


def test_broker_reads_trusted_floor_and_exact_pinned_candidate_version():
    current, floor, candidate, payload = _scenario()
    s3 = _FakeS3(floor, candidate)
    validator = _validator(_FakeAdapter(current), s3)

    assert validator(payload) is True
    assert s3.calls == [
        {"Bucket": "broker-trust-bucket", "Key": "trusted-floor.json"},
        {
            "Bucket": "broker-trust-bucket",
            "Key": "candidate.json",
            "VersionId": "candidate-v2",
        },
    ]


def test_broker_fails_closed_when_trusted_s3_storage_is_unavailable():
    current, _, _, payload = _scenario()

    class UnavailableS3:
        def get_object(self, **kwargs):
            raise OSError("offline test")

    adapter = _FakeAdapter(current)
    validator = _validator(adapter, UnavailableS3())
    with pytest.raises(broker.IntentUnavailable):
        broker.dispatch_broker_request(
            adapter,
            "/v1/intents/open",
            payload,
            open_intent_validator=validator,
            **_authz(),
        )
    assert adapter.calls == []


def test_broker_rejects_s3_returning_a_different_candidate_version():
    current, floor, candidate, payload = _scenario()
    s3 = _FakeS3(floor, candidate, returned_version="attacker-version")

    _assert_rejected_without_reservation(current, payload, s3)


def test_broker_rejects_candidate_content_that_does_not_match_anchor_pin():
    current, floor, candidate, payload = _scenario()
    altered = dict(candidate, checkpoint_id="f" * 32)
    s3 = _FakeS3(floor, altered)

    _assert_rejected_without_reservation(current, payload, s3)


def test_broker_rejects_trusted_floor_id_substitution():
    current, floor, candidate, payload = _scenario()
    altered = dict(floor, checkpoint_id="f" * 32)
    s3 = _FakeS3(altered, candidate)

    _assert_rejected_without_reservation(current, payload, s3)


def test_broker_rejects_trusted_floor_timestamp_substitution():
    current, floor, candidate, payload = _scenario()
    altered = dict(floor, created_at=floor["created_at"] + 1.0)
    s3 = _FakeS3(altered, candidate)

    _assert_rejected_without_reservation(current, payload, s3)


def test_broker_rejects_candidate_timestamp_beyond_clock_skew():
    current, floor, candidate, payload = _scenario(candidate_created_at=1_031.0)
    s3 = _FakeS3(floor, candidate)

    with pytest.raises(broker.BrokerRequestError):
        _validator(_FakeAdapter(current), s3)(payload)


def test_broker_rejects_future_trusted_floor_timestamp_beyond_clock_skew():
    current, floor, candidate, payload = _scenario(candidate_created_at=1_040.0)
    floor["created_at"] = 1_031.0
    payload["proposed_anchor"] = anchor.build_anchor(
        floor, authority=AUTHORITY, store_id=STORE_ID, generation=2
    )
    s3 = _FakeS3(floor, candidate)

    _assert_rejected_without_reservation(current, payload, s3)




def test_audit_verifier_role_is_separate_and_read_only():
    class CloudFormationLoader(yaml.SafeLoader):
        pass

    CloudFormationLoader.add_constructor(
        "!Ref", lambda loader, node: loader.construct_scalar(node)
    )
    CloudFormationLoader.add_constructor(
        "!GetAtt", lambda loader, node: loader.construct_scalar(node)
    )
    root = Path(__file__).parents[1] / "infra" / "monotonic-anchor"
    verifier = yaml.load(
        (root / "publication-intent-audit-verifier-role.yaml").read_text(
            encoding="utf-8"
        ),
        Loader=CloudFormationLoader,
    )
    role = verifier["Resources"]["PublicationIntentAuditVerifierRole"]["Properties"]
    assert role["RoleName"] == "AuditVerifierRoleName"
    trust = role["AssumeRolePolicyDocument"]["Statement"]
    assert len(trust) == 1
    assert trust[0]["Principal"]["AWS"] == "BrokerExecutionRoleArn"
    assert trust[0]["Action"] == "sts:AssumeRole"
    assert trust[0]["Condition"]["StringEquals"]["sts:ExternalId"] == (
        "AuditVerifierExternalId"
    )
    statements = role["Policies"][0]["PolicyDocument"]["Statement"]
    allowed = {
        (action, resource)
        for statement in statements
        for action in (
            statement["Action"]
            if isinstance(statement["Action"], list)
            else [statement["Action"]]
        )
        for resource in (
            statement["Resource"]
            if isinstance(statement["Resource"], list)
            else [statement["Resource"]]
        )
    }
    assert allowed == {
        ("s3:GetObject", "TrustedFloorObjectArn"),
        ("s3:GetObjectVersion", "CandidateCheckpointObjectArn"),
        ("dynamodb:GetItem", "AnchorTableArn"),
    }

    broker_role = yaml.load(
        (root / "publication-intent-broker-role.yaml").read_text(
            encoding="utf-8"
        ),
        Loader=CloudFormationLoader,
    )
    broker_properties = broker_role["Resources"]["PublicationIntentBrokerRole"][
        "Properties"
    ]
    assert broker_properties["RoleName"] == "BrokerExecutionRoleName"
    broker_statements = broker_properties["Policies"][0]["PolicyDocument"]["Statement"]
    assert broker_statements == [{
        "Sid": "AssumeReadOnlyAuditVerifier",
        "Effect": "Allow",
        "Action": ["sts:AssumeRole"],
        "Resource": ["AuditVerifierRoleArn"],
    }]


def test_broker_and_publisher_s3_policy_scopes_are_read_only_and_separated():
    class CloudFormationLoader(yaml.SafeLoader):
        pass

    CloudFormationLoader.add_constructor(
        "!Ref", lambda loader, node: loader.construct_scalar(node)
    )
    root = Path(__file__).parents[1] / "infra" / "monotonic-anchor"
    runtime = yaml.load(
        (root / "publication-intent-runtime-policy.yaml").read_text(encoding="utf-8"),
        Loader=CloudFormationLoader,
    )
    publisher = yaml.load(
        (root / "publication-intent-publisher-read-policy.yaml").read_text(
            encoding="utf-8"
        ),
        Loader=CloudFormationLoader,
    )
    runtime_statements = runtime["Resources"]["PublicationIntentRuntimePolicy"][
        "Properties"
    ]["PolicyDocument"]["Statement"]
    publisher_statements = publisher["Resources"][
        "PublicationIntentPublisherReadPolicy"
    ]["Properties"]["PolicyDocument"]["Statement"]

    floor_read = next(
        item for item in runtime_statements
        if item["Sid"] == "BrokerReadTrustedFloorManifest"
    )
    candidate_read = next(
        item for item in runtime_statements
        if item["Sid"] == "BrokerReadPinnedCandidateVersion"
    )
    assert floor_read["Effect"] == "Allow"
    assert floor_read["Action"] == ["s3:GetObject"]
    assert floor_read["Resource"] == ["TrustedFloorObjectArn"]
    assert candidate_read["Effect"] == "Allow"
    assert candidate_read["Action"] == ["s3:GetObjectVersion"]
    assert candidate_read["Resource"] == ["CandidateCheckpointObjectArn"]
    assert not [
        action
        for statement in runtime_statements
        for action in (
            statement["Action"]
            if isinstance(statement["Action"], list)
            else [statement["Action"]]
        )
        if action.startswith("s3:") and statement["Effect"] != "Allow"
    ]
    assert {
        action
        for statement in runtime_statements
        if statement["Effect"] == "Allow"
        for action in (
            statement["Action"]
            if isinstance(statement["Action"], list)
            else [statement["Action"]]
        )
        if action.startswith("s3:")
    } == {"s3:GetObject", "s3:GetObjectVersion"}

    publisher_s3_allows = [
        action
        for statement in publisher_statements
        if statement["Effect"] == "Allow"
        for action in (
            statement["Action"]
            if isinstance(statement["Action"], list)
            else [statement["Action"]]
        )
        if action.startswith("s3:")
    ]
    assert publisher_s3_allows == []
    trust_store_deny = next(
        item for item in publisher_statements
        if item["Sid"] == "DenyPublisherAnyTrustedCheckpointAccess"
    )
    assert trust_store_deny["Effect"] == "Deny"
    assert trust_store_deny["Action"] == ["s3:*"]
    assert set(trust_store_deny["Resource"]) == {
        "TrustedCheckpointBucketArn",
        "TrustedFloorObjectArn",
        "CandidateCheckpointObjectArn",
    }
    operator_deny = next(
        item for item in publisher_statements
        if item["Sid"] == "DenyPublisherTrustStoreOperatorAccess"
    )
    assert operator_deny["Effect"] == "Deny"
    assert {
        "sts:AssumeRole", "iam:PassRole", "iam:UpdateAssumeRolePolicy",
        "iam:AttachRolePolicy", "iam:PutRolePolicy",
    }.issubset(set(operator_deny["Action"]))
    assert operator_deny["Resource"] == ["TrustedCheckpointOperatorRoleArn"]
