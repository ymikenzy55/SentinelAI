from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from sentinelai.api.dependencies import get_session
from sentinelai.api.v1 import router as api_router
from sentinelai.core.config import (
    AuthSettings,
    GeminiLiveSettings,
    PawaPayCallbackSettings,
    load_auth_settings,
    load_database_settings,
)
from sentinelai.db.session import create_engine
from sentinelai.db.session import session_factory as make_session_factory
from sentinelai.integrations.pawapay.callback_signatures import (
    PawaPayCallbackVerifier,
)
from sentinelai.integrations.pawapay.client import PawaPayClient
from sentinelai.voice.live import GeminiLiveProvider


def create_app(
    *,
    auth_settings: AuthSettings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    pawapay_client: PawaPayClient | None = None,
    pawapay_callback_settings: PawaPayCallbackSettings | None = None,
    pawapay_callback_verifier: PawaPayCallbackVerifier | None = None,
    gemini_live_settings: GeminiLiveSettings | None = None,
    gemini_live_provider: GeminiLiveProvider | None = None,
) -> FastAPI:
    settings = auth_settings or load_auth_settings()
    engine = None
    if session_factory is None:
        engine = create_engine(load_database_settings())
        session_factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if engine is not None:
            await engine.dispose()

    app = FastAPI(
        title="SentinelAI API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.auth_settings = settings
    app.state.session_factory = session_factory
    app.state.pawapay_client = pawapay_client
    app.state.pawapay_callback_settings = pawapay_callback_settings
    app.state.pawapay_callback_verifier = (
        pawapay_callback_verifier or PawaPayCallbackVerifier()
    )
    app.state.gemini_live_settings = gemini_live_settings
    app.state.gemini_live_provider = gemini_live_provider

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _: Request, error: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Invalid request.",
                "errors": [
                    {
                        "location": [str(part) for part in item["loc"]],
                        "type": item["type"],
                    }
                    for item in error.errors()
                ],
            },
        )

    @app.get("/health")
    async def health(
        session: Annotated[AsyncSession, Depends(get_session)],
    ) -> dict[str, str]:
        await session.execute(text("SELECT 1"))
        return {"status": "ok"}

    app.include_router(api_router, prefix="/api/v1")
    return app
