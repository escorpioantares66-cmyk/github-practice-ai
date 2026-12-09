import io
import json

import pytest

from stage2_sdk_ai import approval, audit_checkpoint_store


class FakeS3:
    def __init__(self, payload):
        self.payload = payload
        self.request = None
        self.body = io.BytesIO(payload)

    def get_object(self, **kwargs):
        self.request = kwargs
        return {"Body": self.body}


def test_s3_checkpoint_fetch_uses_configured_bucket_and_key(monkeypatch):
    checkpoint = {
        "version": 1,
        "sequence": 2,
        "legacy_entries": 0,
        "head_hash": "a" * 64,
        "created_at": 123.0,
    }
    client = FakeS3(json.dumps(checkpoint).encode())
    verified = []
    monkeypatch.setattr(
        approval, "verify_audit_log",
        lambda supplied: verified.append(supplied) or {"valid": True},
    )

    result = audit_checkpoint_store.load_s3_checkpoint(
        client, bucket="private-checkpoints", key="audit/latest.json"
    )

    assert result == checkpoint
    assert verified == [checkpoint]
    assert client.request == {
        "Bucket": "private-checkpoints", "Key": "audit/latest.json"
    }
    assert client.body.closed


def test_s3_checkpoint_rejects_duplicate_json_keys(monkeypatch):
    client = FakeS3(
        b'{"version":1,"version":1,"sequence":0,"legacy_entries":0,'
        b'"head_hash":"' + b"0" * 64 + b'","created_at":123.0}'
    )
    with pytest.raises(audit_checkpoint_store.AuditCheckpointStoreError):
        audit_checkpoint_store.load_s3_checkpoint(
            client, bucket="private-checkpoints", key="audit/latest.json"
        )


def test_s3_checkpoint_rejects_oversized_response():
    client = FakeS3(b"x" * (audit_checkpoint_store.MAX_CHECKPOINT_BYTES + 1))
    with pytest.raises(audit_checkpoint_store.AuditCheckpointStoreError, match="size"):
        audit_checkpoint_store.load_s3_checkpoint(
            client, bucket="private-checkpoints", key="audit/latest.json"
        )


def test_s3_checkpoint_requires_bucket_configuration(monkeypatch):
    monkeypatch.delenv("AGENT_AUDIT_CHECKPOINT_S3_BUCKET", raising=False)
    with pytest.raises(audit_checkpoint_store.AuditCheckpointStoreError, match="not configured"):
        audit_checkpoint_store.load_s3_checkpoint(FakeS3(b"{}"))


def test_export_checkpoint_writes_private_file(monkeypatch, tmp_path):
    monkeypatch.setattr(
        approval, "create_audit_checkpoint",
        lambda: {
            "version": 1,
            "sequence": 0,
            "legacy_entries": 0,
            "head_hash": "0" * 64,
            "created_at": 123.0,
        },
    )
    destination = tmp_path / "private" / "checkpoint.json"

    result = audit_checkpoint_store.export_audit_checkpoint(destination)

    assert json.loads(destination.read_text(encoding="utf-8")) == result
    assert destination.stat().st_mode & 0o777 == 0o600
    assert destination.parent.stat().st_mode & 0o777 == 0o700


def test_s3_checkpoint_closes_response_body_when_oversized():
    client = FakeS3(b"x" * (audit_checkpoint_store.MAX_CHECKPOINT_BYTES + 1))
    with pytest.raises(audit_checkpoint_store.AuditCheckpointStoreError, match="size"):
        audit_checkpoint_store.load_s3_checkpoint(
            client, bucket="private-checkpoints", key="audit/latest.json"
        )
    assert client.body.closed



def test_sandbox_s3_verifier_uses_shared_future_clock_skew(monkeypatch):
    from stage2_sdk_ai import (
        audit_checkpoint_integrity as integrity,
    )
    from stage2_sdk_ai import (
        dynamodb_monotonic_anchor as anchor_store,
    )
    from stage2_sdk_ai import (
        external_monotonic_anchor as anchor,
    )

    store_id = "sandbox-store-test"
    candidate = {
        "format_version": 1,
        "authority": integrity.SANDBOX_AUTHORITY,
        "store_id": store_id,
        "sequence": 5,
        "head_hash": "5" * 64,
        "legacy_entries": 0,
        "created_at": 1_020.0,
        "checkpoint_id": "c" * 32,
    }
    floor = {
        "authority": integrity.SANDBOX_AUTHORITY,
        "store_id": store_id,
        "sequence": 4,
        "head_hash": "4" * 64,
        "legacy_entries": 0,
        "created_at": 980.0,
        "checkpoint_id": "b" * 32,
        "candidate_version_id": "candidate-v1",
        "candidate_sequence": 5,
        "candidate_head_hash": "5" * 64,
        "candidate_legacy_entries": 0,
        "candidate_created_at": 1_020.0,
        "candidate_checkpoint_id": "c" * 32,
    }
    current_floor = {
        "authority": integrity.SANDBOX_AUTHORITY,
        "store_id": store_id,
        "sequence": 3,
        "head_hash": "3" * 64,
        "legacy_entries": 0,
        "created_at": 900.0,
        "checkpoint_id": "a" * 32,
        "candidate_version_id": "candidate-old",
        "candidate_sequence": 4,
        "candidate_head_hash": "4" * 64,
        "candidate_legacy_entries": 0,
        "candidate_created_at": 980.0,
        "candidate_checkpoint_id": "b" * 32,
    }
    trusted_anchor = anchor.build_anchor(
        current_floor,
        authority=integrity.SANDBOX_AUTHORITY,
        store_id=store_id,
        generation=1,
    )
    proposed_anchor = anchor.build_anchor(
        floor,
        authority=integrity.SANDBOX_AUTHORITY,
        store_id=store_id,
        generation=2,
    )

    class FakeS3:
        def __init__(self):
            self.calls = []

        def get_object(self, **kwargs):
            self.calls.append(dict(kwargs))
            payload = (
                json.dumps(floor).encode()
                if kwargs["Key"] == "trusted-floor.json"
                else json.dumps(candidate).encode()
            )
            response = {"Body": io.BytesIO(payload)}
            if "VersionId" in kwargs:
                response["VersionId"] = kwargs["VersionId"]
            return response

    class FakeAnchorStore:
        def read(self, *, store_id):
            assert store_id == "sandbox-store-test"
            return trusted_anchor

    monkeypatch.setattr(
        anchor_store, "get_configured_anchor_store", lambda: FakeAnchorStore()
    )
    captured = {}
    verified_history = []
    monkeypatch.setattr(
        integrity,
        "verify_checkpoint",
        lambda checkpoint, **kwargs: verified_history.append(checkpoint)
        or {"valid": True},
    )
    monkeypatch.setattr(
        integrity,
        "verify_checkpoint_with_policy",
        lambda checkpoint, **kwargs: captured.update(kwargs)
        or {"policy_accepted": True},
    )
    s3 = FakeS3()

    result = audit_checkpoint_store.verify_sandbox_audit_log_from_s3(
        s3,
        bucket="trust-bucket",
        checkpoint_key="candidate.json",
        trusted_floor_key="trusted-floor.json",
        store_id=store_id,
        now=1_000.0,
        max_age_seconds=100.0,
        max_future_skew_seconds=30.0,
        max_unanchored_suffix=10,
        anchor_store=FakeAnchorStore(),
        proposed_anchor=proposed_anchor,
    )

    assert result["external_anchor_verified"] is True
    assert result["anchor_advancement_verified"] is True
    assert [item["sequence"] for item in verified_history] == [3, 4, 4, 5]
    assert captured["max_future_skew_seconds"] == 30.0
    assert s3.calls[1] == {
        "Bucket": "trust-bucket",
        "Key": "candidate.json",
        "VersionId": "candidate-v1",
    }
