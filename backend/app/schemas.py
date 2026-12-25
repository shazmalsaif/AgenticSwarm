from datetime import datetime
from typing import Optional
from pydantic import BaseModel, EmailStr, Field


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=4, description="User password")


class UserSignup(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=4, description="Password at least 4 characters")
    full_name: Optional[str] = None


class UserResponse(BaseModel):
    id: int
    email: str
    full_name: Optional[str] = None
    is_active: bool
    email_verified: bool = True
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class SignupResponse(BaseModel):
    message: str
    email: str
    requires_verification: bool = True
    access_token: Optional[str] = None
    token_type: str = "bearer"
    user: Optional[UserResponse] = None


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=16, description="One-time email verification token")


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=16, description="One-time password reset token")
    new_password: str = Field(..., min_length=4, description="New password at least 4 characters")


class MessageResponse(BaseModel):
    message: str
