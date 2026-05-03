from pydantic import BaseModel
from typing import Optional
from datetime import datetime


class MonitorBase(BaseModel):
    name: str
    url: str
    check_interval: int = 60


class MonitorCreate(MonitorBase):
    pass


class MonitorUpdate(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    check_interval: Optional[int] = None
    is_active: Optional[bool] = None


class MonitorResponse(MonitorBase):
    id: int
    is_active: bool
    created_at: datetime
    last_checked_at: Optional[datetime] = None
    last_status: Optional[int] = None

    class Config:
        from_attributes = True


class AlertResponse(BaseModel):
    id: int
    monitor_id: int
    status_code: int
    message: str
    triggered_at: datetime
    is_resolved: bool
    resolved_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class CheckLogResponse(BaseModel):
    id: int
    monitor_id: int
    status_code: int
    response_time_ms: Optional[int] = None
    checked_at: datetime

    class Config:
        from_attributes = True


class NotificationConfigBase(BaseModel):
    name: str
    type: str
    config: str


class NotificationConfigCreate(NotificationConfigBase):
    pass


class NotificationConfigResponse(NotificationConfigBase):
    id: int
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True
