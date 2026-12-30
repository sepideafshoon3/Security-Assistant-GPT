from pydantic import BaseModel, EmailStr, Field


class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserPublic(BaseModel):
    id: str
    email: str


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserPublic


class EmailCheckRequest(BaseModel):
    email: EmailStr


class VerifyCodeRequest(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6)


class CompleteSignupRequest(BaseModel):
    signup_token: str
    password: str = Field(min_length=8, max_length=256)


class SignupTokenResponse(BaseModel):
    signup_token: str


class PasswordResetRequest(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6)
    new_password: str = Field(min_length=8, max_length=256)


class CodeSentResponse(BaseModel):
    ok: bool = True
    # Seconds until another code may be requested for this address.
    resend_after: int


class AuthConfigResponse(BaseModel):
    signup_enabled: bool
    email_verification_required: bool
    password_reset_enabled: bool
