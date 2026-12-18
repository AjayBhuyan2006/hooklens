from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class AnalyticsRange(BaseModel):
    start: datetime
    end: datetime
    # How the volume chart is grouped. "hour" for ranges up to two days.
    bucket: Literal["hour", "day"]
    # The IANA time zone the buckets are cut in (so a "day" is the person's day).
    timezone: str


class DeliveryTotals(BaseModel):
    completed: int
    failed: int
    # Not finished yet: waiting, being retried, or being sent right now.
    pending: int
    # completed / (completed + failed). null when nothing has finished yet,
    # because "0 %" would wrongly say that everything failed.
    success_rate: float | None


class VolumePoint(BaseModel):
    # Start of the bucket in the chosen time zone, without an offset ("2026-12-14T10:00:00").
    bucket: str
    count: int


class TopHook(BaseModel):
    hook_id: int
    name: str | None
    count: int


class MethodShare(BaseModel):
    method: str
    count: int


class FailedDelivery(BaseModel):
    job_id: int
    capture_id: int
    hook_id: int
    hook_name: str | None
    method: str
    failed_at: datetime
    attempts: int
    last_response_status_code: int | None
    last_error: str | None


class AnalyticsOverview(BaseModel):
    range: AnalyticsRange
    # All the user's hooks today (not limited by the date range).
    total_hooks: int
    active_hooks: int
    # Requests received inside the range.
    total_captures: int
    # Delivery jobs CREATED inside the range, by outcome. A request that was
    # replayed or retried counts once per delivery job.
    deliveries: DeliveryTotals
    volume: list[VolumePoint]
    top_hooks: list[TopHook]
    methods: list[MethodShare]
    recent_failures: list[FailedDelivery]
