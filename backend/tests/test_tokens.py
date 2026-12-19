import httpx
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountStatus, AuditLog, RefreshToken
from tests.conftest import bearer, login, make_user


def refresh_cookie(client: httpx.AsyncClient) -> str:
    value = client.cookies.get("tradexa_refresh", path="/api/auth")
    assert value
    return value


def use_cookie(client: httpx.AsyncClient, value: str) -> None:
    client.cookies.clear()
    client.cookies.set("tradexa_refresh", value, path="/api/auth")


async def test_access_token_claims(client: httpx.AsyncClient, db: AsyncSession) -> None:
    user = await make_user(db)
    token = (await login(client))["access_token"]
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["sub"] == str(user.id)
    assert claims["type"] == "access"
    assert claims["role"] == "IMPORTER"
    assert claims["status"] == "VERIFIED"
    assert claims["exp"] - claims["iat"] == 900
    assert claims["jti"]


async def test_refresh_rotates_token(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    await login(client)
    first = refresh_cookie(client)

    response = await client.post("/api/auth/refresh")
    assert response.status_code == 200
    assert response.json()["user"]["email"] == "user@example.com"
    second = refresh_cookie(client)
    assert second != first

    rows = (await db.scalars(select(RefreshToken))).all()
    assert len(rows) == 2
    assert len({r.family_id for r in rows}) == 1
    assert all(first not in r.token_hash for r in rows)  # only hashes are stored


async def test_refresh_reuse_revokes_whole_family(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db)
    await login(client)
    stolen = refresh_cookie(client)
    assert (await client.post("/api/auth/refresh")).status_code == 200
    current = refresh_cookie(client)

    use_cookie(client, stolen)
    response = await client.post("/api/auth/refresh")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"

    use_cookie(client, current)  # the legitimate newest token is now revoked too
    assert (await client.post("/api/auth/refresh")).status_code == 401
    assert await db.scalar(select(AuditLog).where(AuditLog.action == "auth.refresh_token_reuse"))


async def test_refresh_without_cookie(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/auth/refresh")
    assert response.status_code == 401
    use_cookie(client, "garbage")
    assert (await client.post("/api/auth/refresh")).status_code == 401


async def test_logout_revokes_and_clears_cookie(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db)
    await login(client)
    token = refresh_cookie(client)
    response = await client.post("/api/auth/logout")
    assert response.status_code == 204
    assert 'tradexa_refresh=""' in response.headers["set-cookie"] or (
        "Max-Age=0" in response.headers["set-cookie"]
    )
    use_cookie(client, token)
    assert (await client.post("/api/auth/refresh")).status_code == 401


async def test_logout_all(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    first = await login(client)
    first_cookie = refresh_cookie(client)
    await login(client)
    response = await client.post("/api/auth/logout-all", headers=bearer(first["access_token"]))
    assert response.status_code == 204
    use_cookie(client, first_cookie)
    assert (await client.post("/api/auth/refresh")).status_code == 401
    revoked = (await db.scalars(select(RefreshToken))).all()
    assert all(r.revoked_at is not None for r in revoked)


async def test_me_requires_valid_token(client: httpx.AsyncClient, db: AsyncSession) -> None:
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.get("/api/auth/me", headers=bearer("not.a.jwt"))).status_code == 401
    await make_user(db)
    token = (await login(client))["access_token"]
    response = await client.get("/api/auth/me", headers=bearer(token))
    assert response.status_code == 200
    assert response.json()["name"] == "Rahim Uddin"


async def test_inactive_user_token_rejected(client: httpx.AsyncClient, db: AsyncSession) -> None:
    user = await make_user(db)
    token = (await login(client))["access_token"]
    user.account_status = AccountStatus.DEACTIVATED
    await db.commit()
    assert (await client.get("/api/auth/me", headers=bearer(token))).status_code == 401
