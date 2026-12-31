from fastapi import APIRouter

from sentinelai.api.v1.admin import router as admin_router
from sentinelai.api.v1.auth import router as auth_router
from sentinelai.api.v1.payments import router as payment_router
from sentinelai.api.v1.support import router as support_router
from sentinelai.api.v1.voice import router as voice_router
from sentinelai.api.v1.webhooks import router as webhook_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(payment_router)
router.include_router(support_router)
router.include_router(voice_router)
router.include_router(webhook_router)
router.include_router(admin_router)
