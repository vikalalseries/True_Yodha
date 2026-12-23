from fastapi import APIRouter, Depends, Query
from supabase import Client

from app.database import get_supabase_admin
from app.deps import Principal, get_principal, get_user_db
from app.schemas.xp import CoinHistoryResponse, XPBalanceResponse
from app.services import coin_history, xp_service

# Read-only. There is deliberately no generic "spend N coins" endpoint: a charge
# is owned by the surface that did the paid work, and it happens only after that
# work landed. See CONTEXT.md "Coin balance".
# Both reads are the caller's own wallet, so they go through their token
# (DECISIONS OQ2); only job titles come from the service client.
router = APIRouter(prefix="/users/me", tags=["xp"])


@router.get("/xp", response_model=XPBalanceResponse)
async def get_xp_balance(
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> XPBalanceResponse:
    return XPBalanceResponse(balance=xp_service.read_balance(db, principal.id))


@router.get("/xp/history", response_model=CoinHistoryResponse)
async def get_xp_history(
    limit: int = Query(default=50, ge=1, le=200),
    before_id: int | None = Query(default=None, ge=1),
    principal: Principal = Depends(get_principal),
    db: Client = Depends(get_user_db),
) -> CoinHistoryResponse:
    data = await coin_history.get_coin_history(
        principal.id,
        own=db,
        shared=get_supabase_admin(),
        limit=limit,
        before_id=before_id,
    )
    return CoinHistoryResponse(**data)
