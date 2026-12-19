from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator

# Argon2 is deliberately slow, so an endless password would be a cheap way to
# waste server time: passwords are capped at 128 characters.
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128

Email = Annotated[EmailStr, StringConstraints(max_length=254)]


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)

    @model_validator(mode="after")
    def check_password(self) -> "RegisterRequest":
        if not self.password.strip():
            raise ValueError("The password cannot be only spaces")
        if self.password.lower() == str(self.email).lower():
            raise ValueError("The password cannot be your email address")
        return self


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    # Only the upper bound: a wrong or short password is simply "invalid
    # credentials", the same answer as for an unknown email.
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class RegisterResponse(BaseModel):
    """Registration does NOT sign anybody in: the email must be confirmed first."""

    email: str
    verification_required: bool = True


class VerifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    # Exactly four digits. Anything else is refused before it can count as a guess.
    code: str = Field(pattern=r"^[0-9]{4}$")


class ResendVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    # Exactly six digits; anything else is refused before it can count as a guess.
    code: str = Field(pattern=r"^[0-9]{6}$")
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)

    @model_validator(mode="after")
    def check_password(self) -> "ResetPasswordRequest":
        if not self.new_password.strip():
            raise ValueError("The password cannot be only spaces")
        if self.new_password.lower() == str(self.email).lower():
            raise ValueError("The password cannot be your email address")
        return self


class ProvidersRead(BaseModel):
    google: bool


class UserRead(BaseModel):
    """What the API says about a user. There is no password or hash field."""

    id: int
    email: str
    created_at: datetime
    email_verified: bool = False
    full_name: str | None = None
    # How this person can sign in: "password" and/or "google".
    sign_in_methods: list[str] = []
