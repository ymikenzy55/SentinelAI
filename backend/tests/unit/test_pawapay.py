import asyncio
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from sentinelai.core.config import PawaPaySettings, load_pawapay_settings
from sentinelai.integrations.pawapay.__main__ import initiate, probe
from sentinelai.integrations.pawapay.client import (
    PawaPayAuthenticationError,
    PawaPayClient,
    PawaPayResponseError,
    PawaPayUnavailableError,
)
from sentinelai.integrations.pawapay.schemas import (
    DEPOSIT_CALLBACK_ADAPTER,
    DepositCallback,
    DepositFound,
    DepositInitiation,
    DepositNotFound,
)


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch):
    for name in ("PAWAPAY_API_TOKEN", "PAWAPAY_BASE_URL", "HTTP_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)


def settings(**overrides):
    return PawaPaySettings(pawapay_api_token="test-token", **overrides)


def lookup(handler, deposit_id, **overrides):
    async def run():
        async with PawaPayClient(
            settings(**overrides), transport=httpx.MockTransport(handler)
        ) as client:
            return await client.get_deposit(deposit_id)

    return asyncio.run(run())


def found_payload(deposit_id):
    return {
        "status": "FOUND",
        "data": {
            "depositId": str(deposit_id),
            "status": "COMPLETED",
            "amount": "250.50",
            "currency": "GHS",
            "payer": {"accountDetails": {"phoneNumber": "synthetic-test-only"}},
        },
    }


def test_initiate_deposit_contract_and_accepted_response():
    deposit_id = uuid4()

    def handler(request):
        assert request.method == "POST"
        assert str(request.url) == "https://api.sandbox.pawapay.io/v2/deposits"
        assert request.headers["Authorization"] == "Bearer test-token"
        assert request.headers["Content-Type"] == "application/json"
        assert request.content == (
            b'{"depositId":"' + str(deposit_id).encode() + b'",'
            b'"amount":"250.50","currency":"GHS","payer":'
            b'{"type":"MMO","accountDetails":{"provider":"MTN_MOMO_GHA",'
            b'"phoneNumber":"233123456789"}}}'
        )
        return httpx.Response(
            200,
            json={
                "depositId": str(deposit_id),
                "status": "ACCEPTED",
            },
        )

    async def run():
        async with PawaPayClient(
            settings(), transport=httpx.MockTransport(handler)
        ) as client:
            return await client.initiate_deposit(
                deposit_id=deposit_id,
                amount=Decimal("250.5000"),
                currency="GHS",
                provider="MTN_MOMO_GHA",
                phone_number="233123456789",
            )

    result = asyncio.run(run())
    assert isinstance(result, DepositInitiation)
    assert result.status == "ACCEPTED"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"depositId": "not-a-uuid", "status": "ACCEPTED"},
        {"depositId": str(uuid4()), "status": "UNKNOWN"},
        {"depositId": str(uuid4()), "status": "ACCEPTED", "failureReason": 1},
    ],
)
def test_invalid_initiation_responses_are_rejected(payload):
    async def run():
        async with PawaPayClient(
            settings(),
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)),
        ) as client:
            return await client.initiate_deposit(
                deposit_id=uuid4(),
                amount=Decimal("1.00"),
                currency="GHS",
                provider="MTN_MOMO_GHA",
                phone_number="233123456789",
            )

    with pytest.raises(PawaPayResponseError):
        asyncio.run(run())


def test_initiation_mismatched_deposit_id_is_rejected():
    requested_id = uuid4()
    returned_id = uuid4()

    async def run():
        async with PawaPayClient(
            settings(),
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "depositId": str(returned_id),
                        "status": "ACCEPTED",
                    },
                )
            ),
        ) as client:
            return await client.initiate_deposit(
                deposit_id=requested_id,
                amount=Decimal("1.00"),
                currency="GHS",
                provider="MTN_MOMO_GHA",
                phone_number="233123456789",
            )

    with pytest.raises(PawaPayResponseError, match="different deposit"):
        asyncio.run(run())


def test_callback_projection_drops_payer_and_metadata():
    deposit_id = uuid4()
    result = DEPOSIT_CALLBACK_ADAPTER.validate_python(
        {
            "depositId": str(deposit_id),
            "status": "COMPLETED",
            "amount": "250.50",
            "currency": "GHS",
            "payer": {
                "accountDetails": {
                    "phoneNumber": "233123456789",
                }
            },
            "metadata": {"customerId": "sensitive@example.invalid"},
        }
    )
    assert isinstance(result, DepositCallback)
    assert result.deposit_id == deposit_id
    assert result.status == "COMPLETED"
    assert "payer" not in result.model_dump()
    assert "metadata" not in result.model_dump()


def test_request_contract_and_minimal_response():
    deposit_id = uuid4()

    def handler(request):
        assert request.method == "GET"
        assert (
            str(request.url)
            == f"https://api.sandbox.pawapay.io/v2/deposits/{deposit_id}"
        )
        assert request.headers["Authorization"] == "Bearer test-token"
        assert request.extensions["timeout"]["read"] == 15
        return httpx.Response(200, json=found_payload(deposit_id))

    result = lookup(handler, deposit_id)
    assert isinstance(result, DepositFound)
    assert result.data.amount == Decimal("250.50")
    assert "payer" not in result.data.model_dump()


def test_not_found_is_not_a_payment_failure():
    result = lookup(
        lambda _: httpx.Response(200, json={"status": "NOT_FOUND"}), uuid4()
    )
    assert isinstance(result, DepositNotFound)
    assert result.data is None


@pytest.mark.parametrize("status_code", [401, 403])
def test_authentication_errors_do_not_leak_provider_content(status_code):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status_code, text="sensitive-provider-content")

    with pytest.raises(PawaPayAuthenticationError) as error:
        lookup(handler, uuid4())
    assert "sensitive-provider-content" not in str(error.value)
    assert len(calls) == 1


@pytest.mark.parametrize("status_code", [429, 500, 502, 503])
def test_temporary_http_errors_are_explicit(status_code):
    with pytest.raises(PawaPayUnavailableError):
        lookup(lambda _: httpx.Response(status_code), uuid4())


@pytest.mark.parametrize("status_code", [301, 302, 307, 400, 404])
def test_unexpected_http_status_is_not_not_found_or_followed(status_code):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status_code, headers={"Location": "https://example.com"})

    with pytest.raises(PawaPayResponseError):
        lookup(handler, uuid4())
    assert len(calls) == 1


@pytest.mark.parametrize("exception", [httpx.ConnectError, httpx.ReadTimeout])
def test_transport_failures_are_redacted(exception):
    def handler(request):
        raise exception("sensitive-details", request=request)

    with pytest.raises(PawaPayUnavailableError) as error:
        lookup(handler, uuid4())
    assert "sensitive-details" not in str(error.value)


def test_total_deadline_cancels_slow_request():
    async def handler(request):
        await asyncio.sleep(1)
        return httpx.Response(200, json={"status": "NOT_FOUND"})

    with pytest.raises(PawaPayUnavailableError):
        lookup(handler, uuid4(), http_timeout_seconds=0.01)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        [],
        {"status": "FOUND"},
        {"status": "UNKNOWN"},
        {"status": "NOT_FOUND", "data": {"status": "COMPLETED"}},
    ],
)
def test_invalid_envelopes_are_rejected(payload):
    with pytest.raises(PawaPayResponseError):
        lookup(lambda _: httpx.Response(200, json=payload), uuid4())


@pytest.mark.parametrize(
    "field,value",
    [
        ("amount", 250.5),
        ("amount", "NaN"),
        ("amount", "0"),
        ("amount", "-1"),
        ("currency", "ghs"),
        ("status", ""),
        ("depositId", "not-a-uuid"),
    ],
)
def test_invalid_records_are_rejected(field, value):
    deposit_id = uuid4()
    payload = found_payload(deposit_id)
    payload["data"][field] = value
    with pytest.raises(PawaPayResponseError):
        lookup(lambda _: httpx.Response(200, json=payload), deposit_id)


def test_future_payment_status_is_preserved_without_success_inference():
    deposit_id = uuid4()
    payload = found_payload(deposit_id)
    payload["data"]["status"] = "FUTURE_STATUS"
    result = lookup(lambda _: httpx.Response(200, json=payload), deposit_id)
    assert result.data.status == "FUTURE_STATUS"


def test_mismatched_id_is_rejected():
    with pytest.raises(PawaPayResponseError, match="different deposit"):
        lookup(lambda _: httpx.Response(200, json=found_payload(uuid4())), uuid4())


@pytest.mark.parametrize("body", [b"not json", b"x" * 262145])
def test_invalid_or_oversized_body_is_rejected(body):
    with pytest.raises(PawaPayResponseError):
        lookup(lambda _: httpx.Response(200, content=body), uuid4())


def test_invalid_id_never_sends_request():
    calls = []
    with pytest.raises(TypeError, match="UUID"):
        lookup(lambda request: calls.append(request), "../other")
    assert not calls


@pytest.mark.parametrize("token", ["", " ", "invalid\nvalue", "nonascii-\u00e9"])
def test_invalid_token_is_rejected(token):
    with pytest.raises(ValidationError):
        PawaPaySettings(pawapay_api_token=token)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.pawapay.io",
        "http://api.sandbox.pawapay.io",
        "https://example.com",
        "https://api.sandbox.pawapay.io.evil.example",
    ],
)
def test_credentials_cannot_be_sent_to_unapproved_hosts(url):
    with pytest.raises(ValidationError):
        settings(pawapay_base_url=url)


@pytest.mark.parametrize("timeout", [0, -1, 61, float("nan"), float("inf")])
def test_timeout_is_bounded(timeout):
    with pytest.raises(ValidationError):
        settings(http_timeout_seconds=timeout)


def test_explicit_dotenv_and_environment_precedence(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("PAWAPAY_API_TOKEN=file-token\nGROQ_API_KEY=unused\n")
    monkeypatch.setenv("PAWAPAY_API_TOKEN", "environment-token")
    result = load_pawapay_settings(env_file)
    assert result.pawapay_api_token.get_secret_value() == "environment-token"
    assert "environment-token" not in repr(result)


def test_missing_credentials_have_no_fallback():
    with pytest.raises(ValidationError):
        load_pawapay_settings()


def test_probe_missing_configuration_is_clear_and_redacted(tmp_path, capsys):
    assert asyncio.run(probe(tmp_path / "missing.env", None)) == 2
    assert "CONFIGURATION REQUIRED" in capsys.readouterr().out


def test_probe_reads_explicit_env_and_reports_not_found(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("PAWAPAY_API_TOKEN=probe-test-token\n")
    calls = []

    async def get_deposit(self, deposit_id):
        calls.append(deposit_id)
        return DepositNotFound(status="NOT_FOUND")

    monkeypatch.setattr(PawaPayClient, "get_deposit", get_deposit)
    assert asyncio.run(probe(env_file, None)) == 0
    output = capsys.readouterr().out
    assert "NOT_FOUND" in output
    assert "no payment was initiated" in output
    assert "probe-test-token" not in output
    assert len(calls) == 1 and calls[0].version == 4


def test_probe_provider_error_returns_nonzero(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("PAWAPAY_API_TOKEN=probe-test-token\n")

    async def get_deposit(self, deposit_id):
        raise PawaPayAuthenticationError("PawaPay rejected the credentials.")

    monkeypatch.setattr(PawaPayClient, "get_deposit", get_deposit)
    assert asyncio.run(probe(env_file, None)) == 1
    assert "probe-test-token" not in capsys.readouterr().out


def test_initiate_cli_reports_only_safe_status(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("PAWAPAY_API_TOKEN=initiate-test-token\n")
    calls = []

    async def initiate_deposit(self, **kwargs):
        calls.append(kwargs)
        return DepositInitiation(
            depositId=uuid4(),
            status="ACCEPTED",
        )

    monkeypatch.setattr(PawaPayClient, "initiate_deposit", initiate_deposit)
    deposit_id = uuid4()
    assert (
        asyncio.run(
            initiate(
                env_file,
                deposit_id=deposit_id,
                amount=Decimal("1.00"),
                provider="MTN_MOMO_GHA",
                phone_number="233593456789",
            )
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "Initiation result: ACCEPTED" in output
    assert "initiate-test-token" not in output
    assert calls[0]["deposit_id"] == deposit_id
