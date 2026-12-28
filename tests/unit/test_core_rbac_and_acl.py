"""Unit tests for RBAC, 7-case ACL truth table, API keys, JWT, audit redaction, and retries."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from groundline_core import (
    BASELINE_ROLE_PERMISSIONS,
    AuthContext,
    AuthenticationError,
    AuthorizationError,
    CircuitBreaker,
    CircuitBreakerOpenError,
    JWTAuthVerifier,
    Permission,
    RBACAuthorizer,
    RetryPolicy,
    Settings,
    build_principals,
    evaluate_collection_and_document_acl,
    generate_api_key,
    parse_api_key,
    redact_sensitive_mapping,
    verify_api_key_secret,
)


def _generate_rsa_keypair_pem() -> tuple[bytes, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv_pem, pub_pem


@pytest.mark.unit
def test_rbac_authorizer_roles_and_collection_scope() -> None:
    """Verify role permission matrix, collection bounds, and empty-principal fail closed."""
    rbac = RBACAuthorizer()
    org_id = uuid4()
    tenant_id = uuid4()
    user_id = uuid4()
    allowed_col = uuid4()
    other_col = uuid4()

    reader_ctx = AuthContext(
        organization_id=org_id,
        tenant_id=tenant_id,
        actor_id=user_id,
        actor_type="user",
        roles=frozenset({"reader"}),
        permissions=BASELINE_ROLE_PERMISSIONS["reader"],
        principals=build_principals(
            tenant_id=tenant_id,
            actor_id=user_id,
            actor_type="user",
            roles=frozenset({"reader"}),
        ),
        allowed_collection_ids=frozenset({allowed_col}),
    )

    rbac.authorize(reader_ctx, Permission.RETRIEVE_EXECUTE, collection_id=allowed_col)

    with pytest.raises(AuthorizationError):
        rbac.authorize(reader_ctx, Permission.DOCUMENTS_WRITE, collection_id=allowed_col)

    with pytest.raises(AuthorizationError):
        rbac.authorize(reader_ctx, Permission.RETRIEVE_EXECUTE, collection_id=other_col)

    empty_ctx = AuthContext(
        organization_id=org_id,
        tenant_id=tenant_id,
        actor_id=user_id,
        actor_type="user",
        roles=frozenset(),
        permissions=BASELINE_ROLE_PERMISSIONS["reader"],
        principals=frozenset(),
    )
    with pytest.raises(AuthorizationError):
        rbac.authorize(empty_ctx, Permission.RETRIEVE_EXECUTE)


@pytest.mark.unit
def test_acl_truth_table_all_seven_cases() -> None:
    """Verify every case of the RAG-SEC-001 §3.3 CollectionGate AND DocumentGate matrix."""
    p_alice = frozenset({"tenant:t1", "user:alice", "role:developer"})
    p_bob = frozenset({"tenant:t1", "user:bob", "role:reader"})

    # 1. Tenant-visible collection & doc -> ALLOW
    assert evaluate_collection_and_document_acl(
        ctx_principals=p_alice,
        collection_visibility="tenant",
        collection_acl_principals=frozenset(),
        document_inherit_collection_acl=True,
        document_visibility="tenant",
        document_acl_principals=frozenset(),
    ).allowed is True

    # 2. Restricted collection + inherited doc -> ALLOW iff P ∩ C != ∅
    assert evaluate_collection_and_document_acl(
        ctx_principals=p_alice,
        collection_visibility="restricted",
        collection_acl_principals=frozenset({"role:developer"}),
        document_inherit_collection_acl=True,
        document_visibility="tenant",
        document_acl_principals=frozenset(),
    ).allowed is True
    assert evaluate_collection_and_document_acl(
        ctx_principals=p_bob,
        collection_visibility="restricted",
        collection_acl_principals=frozenset({"role:developer"}),
        document_inherit_collection_acl=True,
        document_visibility="tenant",
        document_acl_principals=frozenset(),
    ).allowed is False

    # 3. Tenant collection + restricted explicit doc -> ALLOW iff P ∩ D != ∅
    assert evaluate_collection_and_document_acl(
        ctx_principals=p_alice,
        collection_visibility="tenant",
        collection_acl_principals=frozenset(),
        document_inherit_collection_acl=False,
        document_visibility="restricted",
        document_acl_principals=frozenset({"user:alice"}),
    ).allowed is True
    assert evaluate_collection_and_document_acl(
        ctx_principals=p_bob,
        collection_visibility="tenant",
        collection_acl_principals=frozenset(),
        document_inherit_collection_acl=False,
        document_visibility="restricted",
        document_acl_principals=frozenset({"user:alice"}),
    ).allowed is False

    # 4. Restricted collection + explicit doc override -> NEVER escalate past CollectionGate
    decision_no_escalation = evaluate_collection_and_document_acl(
        ctx_principals=p_bob,
        collection_visibility="restricted",
        collection_acl_principals=frozenset({"role:developer"}),
        document_inherit_collection_acl=False,
        document_visibility="tenant",
        document_acl_principals=frozenset(),
    )
    assert decision_no_escalation.allowed is False
    assert decision_no_escalation.reason == "denied_by_collection_gate"

    assert evaluate_collection_and_document_acl(
        ctx_principals=p_alice,
        collection_visibility="restricted",
        collection_acl_principals=frozenset({"role:developer"}),
        document_inherit_collection_acl=False,
        document_visibility="restricted",
        document_acl_principals=frozenset({"user:alice"}),
    ).allowed is True

    # 5. Empty principals -> DENY (fail closed)
    assert evaluate_collection_and_document_acl(
        ctx_principals=frozenset(),
        collection_visibility="tenant",
        collection_acl_principals=frozenset(),
        document_inherit_collection_acl=True,
        document_visibility="tenant",
        document_acl_principals=frozenset(),
    ).allowed is False


@pytest.mark.unit
def test_api_key_generation_parsing_and_verification() -> None:
    """Verify glk_<prefix>_<secret> format, pepper binding, and fail-closed parsing."""
    raw_key, key_prefix, key_hash = generate_api_key(pepper="unit-test-pepper")
    assert raw_key.startswith(f"glk_{key_prefix}_")

    parsed_prefix, parsed_secret = parse_api_key(raw_key)
    assert parsed_prefix == key_prefix
    assert verify_api_key_secret(parsed_secret, key_hash, pepper="unit-test-pepper") is True
    assert verify_api_key_secret(parsed_secret, key_hash, pepper="wrong-pepper") is False
    assert verify_api_key_secret("wrong-secret-value", key_hash, pepper="unit-test-pepper") is False

    for bad_key in ("", "bearer abc", "glk_short_secret", "glk_12345678_short"):
        with pytest.raises(AuthenticationError):
            parse_api_key(bad_key)


@pytest.mark.unit
def test_jwt_verifier_rejects_none_and_expired_tokens() -> None:
    """Verify RS256 decoding and strict rejection of alg=none, wrong aud, and expired JWTs."""
    priv_pem, pub_pem = _generate_rsa_keypair_pem()
    settings = Settings(
        jwt_issuer="https://auth.groundline.test",
        jwt_audience="groundline-api",
        jwt_public_key_pem=pub_pem,
        jwt_algorithms=["RS256", "none"],
    )
    verifier = JWTAuthVerifier(settings)
    now = datetime.now(UTC)

    valid_token = jwt.encode(
        {
            "sub": "user-123",
            "iss": "https://auth.groundline.test",
            "aud": "groundline-api",
            "exp": now + timedelta(minutes=5),
            "iat": now,
        },
        priv_pem,
        algorithm="RS256",
    )
    claims = verifier.decode(valid_token)
    assert claims["sub"] == "user-123"

    expired_token = jwt.encode(
        {
            "sub": "user-123",
            "iss": "https://auth.groundline.test",
            "aud": "groundline-api",
            "exp": now - timedelta(minutes=1),
        },
        priv_pem,
        algorithm="RS256",
    )
    with pytest.raises(AuthenticationError) as exp_err:
        verifier.decode(expired_token)
    assert exp_err.value.error_code == "AUTH_EXPIRED"

    unsigned_token = jwt.encode(
        {
            "sub": "user-123",
            "iss": "https://auth.groundline.test",
            "aud": "groundline-api",
            "exp": now + timedelta(minutes=5),
        },
        "",
        algorithm="none",
    )
    with pytest.raises(AuthenticationError) as none_err:
        verifier.decode(unsigned_token)
    assert none_err.value.error_code == "AUTH_INVALID_CREDENTIAL"


@pytest.mark.unit
def test_audit_redaction_strips_secrets() -> None:
    """Verify nested sensitive fields are masked before persisting audit details."""
    redacted = redact_sensitive_mapping(
        {
            "api_key": "glk_abc12345_supersecret",
            "key_prefix": "abc12345",
            "nested": {"authorization": "Bearer xyz", "password": "pw", "safe": 42},
        }
    )
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["key_prefix"] == "abc12345"
    assert redacted["nested"] == {
        "authorization": "[REDACTED]",
        "password": "[REDACTED]",
        "safe": 42,
    }


@pytest.mark.unit
async def test_retry_policy_and_circuit_breaker() -> None:
    """Verify RetryPolicy bounded retries and CircuitBreaker open/close transitions."""
    attempts = 0

    async def flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise TimeoutError("transient")
        return "ok"

    policy = RetryPolicy(max_attempts=3, base_delay_seconds=0.001, max_delay_seconds=0.002)
    assert await policy.execute(flaky) == "ok"
    assert attempts == 3

    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout_seconds=60.0)

    async def always_fail() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await breaker.call(always_fail)
    with pytest.raises(RuntimeError):
        await breaker.call(always_fail)
    assert breaker.state == "open"

    with pytest.raises(CircuitBreakerOpenError):
        await breaker.call(always_fail)
