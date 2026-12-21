from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import time

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel

from .db import connect


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class AuthRequest(BaseModel):
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    iterations = 600_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    return f"pbkdf2_sha256${iterations}${_b64url_encode(salt)}${_b64url_encode(digest)}"


def _password_hash_valid(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), _b64url_decode(salt), int(iterations), dklen=32
        )
        return hmac.compare_digest(_b64url_encode(digest), expected)
    except (ValueError, TypeError):
        return False


def auth_credential() -> dict:
    """Return the persisted credential, bootstrapping once from APP_PASSWORD."""
    try:
        with connect() as conn:
            row = conn.execute("SELECT password_hash, session_version FROM auth_credentials WHERE id=1").fetchone()
            if row:
                return {"password_hash": str(row["password_hash"]), "session_version": int(row["session_version"]), "source": "database"}
            bootstrap = os.environ.get("APP_PASSWORD", "")
            if not bootstrap:
                return {"password_hash": "", "session_version": 0, "source": "disabled"}
            encoded = _password_hash(bootstrap)
            conn.execute(
                "INSERT OR IGNORE INTO auth_credentials(id, password_hash, session_version) VALUES (1, ?, 1)",
                (encoded,),
            )
            row = conn.execute("SELECT password_hash, session_version FROM auth_credentials WHERE id=1").fetchone()
            return {"password_hash": str(row["password_hash"]), "session_version": int(row["session_version"]), "source": "database"}
    except Exception:
        bootstrap = os.environ.get("APP_PASSWORD", "")
        return {"password_hash": _password_hash(bootstrap, b"tgmm-env-fallback") if bootstrap else "", "session_version": 1 if bootstrap else 0, "source": "environment"}


def verify_auth_password(password: str) -> bool:
    credential = auth_credential()
    return bool(credential["password_hash"]) and _password_hash_valid(password, credential["password_hash"])


def auth_enabled() -> bool:
    return bool(auth_credential()["password_hash"])


def auth_session_ttl() -> int:
    try:
        return max(300, min(int(os.environ.get("APP_SESSION_TTL_SECONDS", "43200")), 2_592_000))
    except ValueError:
        return 43_200


def auth_signing_key() -> bytes:
    secret = os.environ.get("APP_SECRET", "").strip()
    if secret:
        return secret.encode("utf-8")
    return hashlib.sha256(f"tgmm-session:{auth_credential()['password_hash']}".encode("utf-8")).digest()


def issue_auth_token(now: int | None = None) -> str:
    credential = auth_credential()
    if not credential["password_hash"]:
        return ""
    issued_at = int(time.time() if now is None else now)
    payload = _b64url_encode(
        json.dumps(
            {"v": 1, "sv": credential["session_version"], "iat": issued_at, "exp": issued_at + auth_session_ttl()},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )
    signature = hmac.new(auth_signing_key(), payload.encode("ascii"), hashlib.sha256).digest()
    return f"{payload}.{_b64url_encode(signature)}"


def auth_session_valid(token: str, now: int | None = None) -> bool:
    credential = auth_credential()
    if not credential["password_hash"] or not token or "." not in token:
        return False
    try:
        payload, supplied_signature = token.rsplit(".", 1)
        expected_signature = _b64url_encode(hmac.new(auth_signing_key(), payload.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(supplied_signature, expected_signature):
            return False
        data = json.loads(_b64url_decode(payload))
        current = int(time.time() if now is None else now)
        return (
            data.get("v") == 1
            and int(data.get("sv", 0)) == credential["session_version"]
            and int(data["iat"]) <= current <= int(data["exp"])
        )
    except (ValueError, TypeError, KeyError, UnicodeError):
        return False


def auth_security_status() -> dict:
    credential = auth_credential()
    enabled = bool(credential["password_hash"])
    local_only = env_bool("APP_LOCAL_ONLY", False)
    warnings = []
    if not enabled:
        warnings.append("Authentication is disabled; anyone who can reach this service has full access.")
    elif not os.environ.get("APP_SECRET", "").strip():
        warnings.append("APP_SECRET is not configured; the session key is derived from APP_PASSWORD.")
    if not local_only and not enabled:
        warnings.append("The service is not declared local-only and has no password protection.")
    return {
        "enabled": enabled,
        "credential_source": credential["source"],
        "local_only": local_only,
        "cookie_secure": env_bool("APP_COOKIE_SECURE", False),
        "session_ttl_seconds": auth_session_ttl(),
        "security_warnings": warnings,
        "exposed_without_auth": not enabled and not local_only,
    }


def _trusted_proxy_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    raw = os.environ.get("APP_TRUSTED_PROXIES", "")
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in raw.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            if "/" in candidate:
                networks.append(ipaddress.ip_network(candidate, strict=False))
            else:
                addr = ipaddress.ip_address(candidate)
                prefix = 32 if addr.version == 4 else 128
                networks.append(ipaddress.ip_network(f"{addr}/{prefix}", strict=False))
        except ValueError:
            continue
    return networks


def _is_trusted_proxy(host: str) -> bool:
    if not host:
        return False
    networks = _trusted_proxy_networks()
    if not networks:
        return False
    try:
        addr = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return any(addr in net for net in networks)


def _login_client_key(request: Request | None, scope: str = "login") -> str:
    if request is None:
        return f"{scope}:global"
    client_host = str(request.client.host if request.client else "unknown")
    resolved = client_host
    if _is_trusted_proxy(client_host):
        forwarded_for = request.headers.get("x-forwarded-for", "").strip() if hasattr(request, "headers") else ""
        real_ip = request.headers.get("x-real-ip", "").strip() if hasattr(request, "headers") else ""
        if forwarded_for:
            resolved = forwarded_for.split(",", 1)[0].strip() or client_host
        elif real_ip:
            resolved = real_ip
    return f"{scope}:{resolved}"[:120] if scope != "login" else resolved[:120]


def _login_rate_limit(client_key: str, success: bool | None = None) -> int:
    now = int(time.time())
    window = 300
    with connect() as conn:
        row = conn.execute(
            "SELECT failures, window_started, locked_until FROM auth_login_attempts WHERE client_key=?", (client_key,)
        ).fetchone()
        failures = int(row["failures"]) if row else 0
        started = int(row["window_started"]) if row else now
        locked_until = int(row["locked_until"]) if row else 0
        if success is None:
            return max(0, locked_until - now)
        if success:
            conn.execute("DELETE FROM auth_login_attempts WHERE client_key=?", (client_key,))
            return 0
        if now - started > window:
            failures, started = 0, now
        failures += 1
        locked_until = now + min(900, 30 * (2 ** max(0, failures - 5))) if failures >= 5 else 0
        conn.execute(
            """
            INSERT INTO auth_login_attempts(client_key, failures, window_started, locked_until, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(client_key) DO UPDATE SET failures=excluded.failures,
                window_started=excluded.window_started, locked_until=excluded.locked_until, updated_at=CURRENT_TIMESTAMP
            """,
            (client_key, failures, started, locked_until),
        )
        return max(0, locked_until - now)


def _set_auth_cookie(response: Response) -> None:
    ttl = auth_session_ttl()
    response.set_cookie(
        "tgmm_auth",
        issue_auth_token(),
        max_age=ttl,
        expires=ttl,
        httponly=True,
        secure=env_bool("APP_COOKIE_SECURE", False),
        samesite="strict",
        path="/",
    )


def perform_login(req: AuthRequest, request: Request, response: Response) -> dict:
    if not auth_enabled():
        return {"ok": True, "enabled": False}
    client_key = _login_client_key(request, scope="login")
    retry_after = _login_rate_limit(client_key)
    if retry_after:
        raise HTTPException(status_code=429, detail=f"Too many attempts; retry in {retry_after} seconds")
    if not verify_auth_password(req.password):
        _login_rate_limit(client_key, False)
        raise HTTPException(status_code=401, detail="Invalid password")
    _login_rate_limit(client_key, True)
    _set_auth_cookie(response)
    return {"ok": True, "enabled": True}


def perform_change_password(
    req: PasswordChangeRequest,
    response: Response,
    request: Request | None = None,
) -> dict:
    client_key = _login_client_key(request, scope="change-password")
    retry_after = _login_rate_limit(client_key)
    if retry_after:
        raise HTTPException(status_code=429, detail=f"Too many attempts; retry in {retry_after} seconds")
    if not verify_auth_password(req.current_password):
        _login_rate_limit(client_key, False)
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    if len(req.new_password) < 10 or len(req.new_password) > 256:
        raise HTTPException(status_code=400, detail="New password must contain 10 to 256 characters")
    if hmac.compare_digest(req.current_password, req.new_password):
        raise HTTPException(status_code=400, detail="New password must be different")
    _login_rate_limit(client_key, True)
    encoded = _password_hash(req.new_password)
    with connect() as conn:
        conn.execute(
            "UPDATE auth_credentials SET password_hash=?, session_version=session_version+1, updated_at=CURRENT_TIMESTAMP WHERE id=1",
            (encoded,),
        )
        conn.execute(
            "INSERT INTO media_operations(operation, detail) VALUES ('auth_password_changed', 'all previous sessions invalidated')"
        )
    _set_auth_cookie(response)
    return {"ok": True, "sessions_invalidated": True}


def perform_logout(response: Response) -> dict:
    response.delete_cookie(
        "tgmm_auth",
        secure=env_bool("APP_COOKIE_SECURE", False),
        httponly=True,
        samesite="strict",
        path="/",
    )
    return {"ok": True}
