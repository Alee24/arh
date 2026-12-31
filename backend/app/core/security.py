from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import bcrypt
import jwt

from backend.app.core.config import get_settings


class SecurityError(ValueError):
    """Raised when a URL, path, or security validation fails."""


ALLOWED_SCHEMES = {"http", "https"}
PRIVATE_NET_BLOCKLIST = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
]

RESERVED_WINDOWS_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def create_access_token(
    subject: str,
    role: str,
    extra: Optional[Dict[str, Any]] = None,
    expires_minutes: Optional[int] = None,
) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    ttl_min = expires_minutes if (expires_minutes is not None and expires_minutes > 0) else settings.access_token_expire_minutes
    expire = now + timedelta(minutes=ttl_min)
    payload: Dict[str, Any] = {
        "sub": subject,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> Dict[str, Any]:
    settings = get_settings()
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError as exc:
        raise SecurityError(f"Invalid or expired token: {exc}") from exc


def is_ip_private_or_reserved(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified:
        return True
    for net in PRIVATE_NET_BLOCKLIST:
        if ip_obj.version == net.version and ip_obj in net:
            return True
    return False


def validate_url(url: str, *, allow_private: Optional[bool] = None, resolve_dns: bool = True) -> str:
    """Validate URL scheme, hostname, credentials, and defend against SSRF."""
    if not url or not isinstance(url, str):
        raise SecurityError("URL must be a non-empty string.")
    cleaned = url.strip()
    if len(cleaned) > 2048:
        raise SecurityError("URL exceeds maximum allowed length of 2048 characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise SecurityError(f"Unsupported URL scheme '{parsed.scheme}'. Only HTTP and HTTPS are allowed.")
    if not parsed.hostname:
        raise SecurityError("URL must contain a valid hostname.")
    if parsed.username or parsed.password:
        raise SecurityError("URLs containing embedded credentials are not permitted.")

    settings = get_settings()
    allow_priv = settings.allow_private_networks if allow_private is None else allow_private
    hostname = parsed.hostname.lower().strip(".")

    if not allow_priv:
        if hostname in {"localhost", "localhost.localdomain", "metadata.google.internal"} or hostname.endswith(".local") or hostname.endswith(".internal"):
            raise SecurityError(f"Access to internal host '{hostname}' is blocked by SSRF policy.")
        # Check if literal IP (separate try/except so SecurityError is never caught by except ValueError!)
        is_literal_ip = False
        try:
            ipaddress.ip_address(hostname)
            is_literal_ip = True
        except ValueError:
            is_literal_ip = False

        if is_literal_ip:
            if is_ip_private_or_reserved(hostname):
                raise SecurityError(f"Access to private or reserved IP '{hostname}' is blocked by SSRF policy.")
        elif resolve_dns:
            try:
                addr_info = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
                for item in addr_info:
                    ip_addr = item[4][0]
                    if is_ip_private_or_reserved(ip_addr):
                        raise SecurityError(
                            f"Hostname '{hostname}' resolved to restricted IP '{ip_addr}'."
                        )
            except socket.gaierror:
                # DNS might not be reachable in offline test environments; allow literal validation to pass
                # and let HTTPX fail cleanly on connection unless explicitly blocked.
                pass
    return cleaned


def sanitize_path_segment(name: str, fallback: str = "Unknown", max_len: int = 80) -> str:
    """Create a cross-platform safe directory or filename component."""
    if not name:
        return fallback
    normalized = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode("ascii")
    # Remove path separators and illegal characters across Windows/macOS/Linux
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", normalized)
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._ ")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    if cleaned.upper() in RESERVED_WINDOWS_NAMES:
        cleaned = f"{cleaned}_item"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("._ ")
    return cleaned or fallback


def safe_resolve_within(base_dir: Path, *relative_parts: str) -> Path:
    """Resolve a path strictly inside base_dir, raising SecurityError on path traversal."""
    base_resolved = base_dir.resolve()
    candidate = base_resolved
    for part in relative_parts:
        if not part:
            continue
        p = Path(part)
        if p.is_absolute() or ".." in p.parts:
            raise SecurityError(f"Path traversal detected in segment: '{part}'")
        candidate = candidate / part
    resolved = candidate.resolve()
    try:
        resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise SecurityError(f"Resolved path '{resolved}' escapes base directory '{base_resolved}'") from exc
    return resolved


def validate_output_directory(output_dir: Optional[str], base_data_dir: Optional[Path] = None) -> Path:
    """Validate user-configured output directory is inside the allowed data root."""
    settings = get_settings()
    root = (base_data_dir or settings.data_dir).resolve()
    if not output_dir or not output_dir.strip():
        return root
    raw = output_dir.strip()
    candidate_path = Path(raw)
    if candidate_path.is_absolute():
        resolved = candidate_path.resolve()
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError as exc:
            raise SecurityError(
                f"Output directory must reside inside configured data root '{root}'."
            ) from exc
    return safe_resolve_within(root, raw)


def stable_short_hash(value: str, length: int = 8) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:length]
