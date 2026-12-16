from fastapi import APIRouter

from app.api.auth import router as auth_router
from app.api.cart import router as cart_router
from app.api.categories import router as categories_router
from app.api.me import router as profile_router
from app.api.orders import router as orders_router
from app.api.products import router as products_router
from app.api.promotions import router as promotions_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(cart_router)
router.include_router(profile_router)
router.include_router(orders_router)
router.include_router(categories_router)
router.include_router(products_router)
router.include_router(promotions_router)
