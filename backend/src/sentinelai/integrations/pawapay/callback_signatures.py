"""Verification of PawaPay's RFC 9421 signed HTTP callbacks."""

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from collections.abc import Callable, Mapping
from urllib.parse import urlsplit

import httpx
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Request

_PUBLIC_KEYS_URL = "https://api.sandbox.pawapay.io/v2/public-key/http"
_KEY_CACHE_SECONDS = 24 * 60 * 60
_UNKNOWN_KEY_REFRESH_SECONDS = 5 * 60
_CALLBACK_SIGNATURE_LIFETIME_SECONDS = 60
_REQUIRED_COMPONENTS = {
    "@method",
    "@authority",
    "@path",
    "signature-date",
    "content-digest",
    "content-type",
}


class InvalidPawaPaySignature(Exception):
    """The callback did not pass PawaPay's signature checks."""


class PawaPayKeysUnavailable(Exception):
    """PawaPay signing keys could not be obtained."""


def _dictionary_members(value: str) -> list[str]:
    members: list[str] = []
    start = 0
    depth = 0
    quoted = False
    escaped = False
    for index, character in enumerate(value):
        if escaped:
            escaped = False
        elif quoted and character == "\\":
            escaped = True
        elif character == '"':
            quoted = not quoted
        elif not quoted and character == "(":
            depth += 1
        elif not quoted and character == ")":
            depth -= 1
            if depth < 0:
                raise InvalidPawaPaySignature
        elif not quoted and depth == 0 and character == ",":
            members.append(value[start:index].strip())
            start = index + 1
    if quoted or depth != 0:
        raise InvalidPawaPaySignature
    members.append(value[start:].strip())
    return [member for member in members if member]


def _signature_input(value: str) -> tuple[list[str], str, str, int, int]:
    member = next(
        (item for item in _dictionary_members(value) if item.startswith("sig-pp=")),
        None,
    )
    if member is None:
        raise InvalidPawaPaySignature
    match = re.fullmatch(
        r'sig-pp=(\("(?:[^"\\]|\\.)*"(?:\s+'
        r'"(?:[^"\\]|\\.)*")*\))(.*)',
        member,
    )
    if match is None:
        raise InvalidPawaPaySignature

    component_block, parameters = match.groups()
    components = re.findall(r'"([^"]+)"', component_block)
    if len(components) != len(set(components)):
        raise InvalidPawaPaySignature
    if not parameters.startswith(";"):
        raise InvalidPawaPaySignature

    def parameter(name: str) -> str:
        matches = re.findall(rf';{name}="([^"\\]*)"', parameters)
        if len(matches) != 1:
            raise InvalidPawaPaySignature
        return matches[0]

    def integer_parameter(name: str) -> int:
        matches = re.findall(rf";{name}=([0-9]+)(?=;|$)", parameters)
        if len(matches) != 1 or len(matches[0]) > 12:
            raise InvalidPawaPaySignature
        return int(matches[0])

    algorithm = parameter("alg")
    key_id = parameter("keyid")
    created = integer_parameter("created")
    expires = integer_parameter("expires")
    if (
        algorithm != "ecdsa-p256-sha256"
        or not key_id
        or len(key_id) > 255
        or not key_id.isascii()
        or key_id.strip() != key_id
        or '"' in key_id
        or "\\" in key_id
        or any(ord(character) < 32 or ord(character) > 126 for character in key_id)
        or not _REQUIRED_COMPONENTS.issubset(components)
        or set(components) - (_REQUIRED_COMPONENTS | {"@query"})
    ):
        raise InvalidPawaPaySignature
    return components, component_block + parameters, key_id, created, expires


def _signature_value(value: str) -> bytes:
    member = next(
        (item for item in _dictionary_members(value) if item.startswith("sig-pp=")),
        None,
    )
    match = re.fullmatch(r"sig-pp=:([A-Za-z0-9+/]+={0,2}):", member or "")
    if match is None:
        raise InvalidPawaPaySignature
    try:
        return base64.b64decode(match.group(1), validate=True)
    except binascii.Error:
        raise InvalidPawaPaySignature from None


def _callback_target(callback_url: str) -> tuple[str, str, str]:
    parsed = urlsplit(callback_url)
    hostname = parsed.hostname
    if hostname is None:
        raise InvalidPawaPaySignature
    default_port = 443 if parsed.scheme == "https" else 80
    port = parsed.port
    authority = hostname.lower()
    if ":" in authority and not authority.startswith("["):
        authority = f"[{authority}]"
    if port is not None and port != default_port:
        authority = f"{authority}:{port}"
    return authority, parsed.path or "/", f"?{parsed.query}" if parsed.query else "?"


def _header_value(request: Request, name: str) -> str:
    values = request.headers.getlist(name)
    if not values:
        raise InvalidPawaPaySignature
    return ", ".join(value.strip() for value in values)


class PawaPayCallbackVerifier:
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._transport = transport
        self._clock = clock
        self._keys: Mapping[str, ec.EllipticCurvePublicKey] = {}
        self._keys_fetched_at = 0.0
        self._last_refresh_attempt = 0.0
        self._refresh_lock = asyncio.Lock()

    async def verify(
        self, request: Request, *, raw_body: bytes, callback_url: str
    ) -> None:
        components, signature_params, key_id, created, expires = _signature_input(
            _header_value(request, "signature-input")
        )
        signature = _signature_value(_header_value(request, "signature"))
        digest_header = _header_value(request, "content-digest")
        digest_match = re.fullmatch(r"sha-512=:([A-Za-z0-9+/]+={0,2}):", digest_header)
        if digest_match is None:
            raise InvalidPawaPaySignature
        try:
            supplied_digest = base64.b64decode(digest_match.group(1), validate=True)
        except binascii.Error:
            raise InvalidPawaPaySignature from None
        if not hmac.compare_digest(hashlib.sha512(raw_body).digest(), supplied_digest):
            raise InvalidPawaPaySignature

        now = self._clock()
        if (
            created > now + 60
            or expires <= now
            or expires <= created
            or expires - created > _CALLBACK_SIGNATURE_LIFETIME_SECONDS
        ):
            raise InvalidPawaPaySignature

        authority, path, query = _callback_target(callback_url)
        configured_url = urlsplit(callback_url)
        try:
            actual_query = request.scope.get("query_string", b"").decode("ascii")
        except UnicodeDecodeError:
            raise InvalidPawaPaySignature from None
        if (
            request.url.path != path
            or actual_query != configured_url.query
            or (configured_url.query and "@query" not in components)
        ):
            raise InvalidPawaPaySignature
        if "@query" in components and not urlsplit(callback_url).query:
            query = "?"
        derived = {
            "@method": request.method.upper(),
            "@authority": authority,
            "@path": path,
            "@query": query,
        }
        signature_lines: list[str] = []
        for component in components:
            if component in derived:
                value = derived[component]
            else:
                value = _header_value(request, component)
            signature_lines.append(f'"{component}": {value}')
        signature_lines.append(f'"@signature-params": {signature_params}')
        signature_base = "\n".join(signature_lines).encode("utf-8")

        key = await self._public_key(key_id)
        try:
            key.verify(signature, signature_base, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            raise InvalidPawaPaySignature from None

    async def _public_key(self, key_id: str) -> ec.EllipticCurvePublicKey:
        now = self._clock()
        refresh_allowed = (
            now - self._last_refresh_attempt >= _UNKNOWN_KEY_REFRESH_SECONDS
        )
        needs_daily_refresh = now - self._keys_fetched_at >= _KEY_CACHE_SECONDS
        needs_refresh = refresh_allowed and (
            not self._keys or needs_daily_refresh or key_id not in self._keys
        )
        if needs_refresh:
            async with self._refresh_lock:
                now = self._clock()
                refresh_allowed = (
                    now - self._last_refresh_attempt >= _UNKNOWN_KEY_REFRESH_SECONDS
                )
                needs_daily_refresh = now - self._keys_fetched_at >= _KEY_CACHE_SECONDS
                needs_refresh = refresh_allowed and (
                    not self._keys or needs_daily_refresh or key_id not in self._keys
                )
                if needs_refresh:
                    self._last_refresh_attempt = now
                    await self._refresh_keys()
        key = self._keys.get(key_id)
        if key is None:
            if not self._keys:
                raise PawaPayKeysUnavailable
            raise InvalidPawaPaySignature
        return key

    async def _refresh_keys(self) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=10,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = await client.get(_PUBLIC_KEYS_URL)
                response.raise_for_status()
            if len(response.content) > 65536:
                raise PawaPayKeysUnavailable
            payload = response.json()
            if not isinstance(payload, list) or not payload:
                raise PawaPayKeysUnavailable
            keys: dict[str, ec.EllipticCurvePublicKey] = {}
            for item in payload:
                if not isinstance(item, dict):
                    raise PawaPayKeysUnavailable
                key_id = item.get("id")
                pem = item.get("key")
                if (
                    not isinstance(key_id, str)
                    or not key_id
                    or not isinstance(pem, str)
                    or len(pem) > 8192
                    or key_id in keys
                ):
                    raise PawaPayKeysUnavailable
                public_key = serialization.load_pem_public_key(pem.encode("ascii"))
                if not isinstance(
                    public_key, ec.EllipticCurvePublicKey
                ) or not isinstance(public_key.curve, ec.SECP256R1):
                    raise PawaPayKeysUnavailable
                keys[key_id] = public_key
        except (
            httpx.HTTPError,
            ValueError,
            TypeError,
            UnicodeEncodeError,
            UnsupportedAlgorithm,
            PawaPayKeysUnavailable,
            json.JSONDecodeError,
        ):
            if not self._keys:
                raise PawaPayKeysUnavailable from None
            return
        self._keys = keys
        self._keys_fetched_at = self._clock()
