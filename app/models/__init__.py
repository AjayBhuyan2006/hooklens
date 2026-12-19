"""Import every model here so SQLModel.metadata knows about all tables.

Alembic relies on this: it only detects tables whose models have been imported.
"""

from app.models.auth_session import AuthSession
from app.models.capture import Capture
from app.models.delivery_attempt import DeliveryAttempt, DeliveryKind, DeliveryStatus
from app.models.delivery_job import DeliveryJob, DeliveryJobStatus, DeliveryJobType
from app.models.email_verification import EmailVerificationToken
from app.models.hook import Hook
from app.models.password_reset import PasswordResetCode
from app.models.rate_limit import RateLimitCounter
from app.models.retention_run import RetentionRun
from app.models.user import User

__all__ = [
    "AuthSession",
    "Capture",
    "DeliveryAttempt",
    "DeliveryJob",
    "DeliveryJobStatus",
    "DeliveryJobType",
    "DeliveryKind",
    "DeliveryStatus",
    "EmailVerificationToken",
    "Hook",
    "PasswordResetCode",
    "RateLimitCounter",
    "RetentionRun",
    "User",
]
