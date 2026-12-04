from fastapi import APIRouter

router = APIRouter()


@router.get("/health", tags=["operación"], include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok", "service": "unifood-campus"}
