from fastapi import (
    APIRouter,
    HTTPException,
    Response,
    status,
)

from app.api.schemas.auth import (
    LoginRequest,
    LoginResponse,
    AuthenticatedUserResponse,
)

from app.api.auth_dependencies.auth import CurrentUser

from app.core.config import settings

from app.core.jwt_security import (
    create_access_token,
)

from app.database.session import SessionLocal

from app.services.auth_service import (
    authenticate_user,
)


router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)


# ---------------------------------------------------------
# Login endpoint
# ---------------------------------------------------------

@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
)
async def login(
    payload: LoginRequest,
    response: Response,
) -> LoginResponse:

    # 1. Prevent authentication response caching.

    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"

    # 2. Open database session.

    async with SessionLocal() as db:

        # 3. Verify credentials.

        user = await authenticate_user(
            db=db,
            email=str(payload.email),
            password=payload.password.get_secret_value(),
        )

        # 4. Reject invalid credentials.

        if user is None:

            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
                headers={
                    "WWW-Authenticate": "Bearer",
                    "Cache-Control": "no-store",
                },
            )

        # 5. Generate access token.

        access_token = create_access_token(
            user.id
        )

        # 6. Construct safe user response.

        user_response = AuthenticatedUserResponse(
            id=user.id,
            email=user.email,
            role=user.role,
            customer_id=user.customer_id,
        )

        # 7. Return authentication response.

        return LoginResponse(
            access_token=access_token,
            token_type="bearer",
            expires_in=(
                settings.jwt_access_token_expire_minutes * 60
            ),
            user=user_response,
        )


# ---------------------------------------------------------
# Retrieve authenticated user's profile
# ---------------------------------------------------------

@router.get(
    "/me",
    response_model=AuthenticatedUserResponse,
    status_code=status.HTTP_200_OK,
)
async def get_my_profile(
    current_user: CurrentUser,
    response: Response,
) -> AuthenticatedUserResponse:

    # 1. Prevent profile response caching.

    response.headers["Cache-Control"] = "no-store"

    # 2. Return safe account information.

    return AuthenticatedUserResponse(
        id=current_user.id,
        email=current_user.email,
        role=current_user.role,
        customer_id=current_user.customer_id,
    )
