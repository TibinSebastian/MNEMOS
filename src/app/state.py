from pydantic import BaseModel, Field
from datetime import datetime

from app.config.settings import settings


class SessionState(BaseModel):
    """The ground-truth, persistent state of the session."""
    tenant: str = Field(default_factory=lambda: settings.app.default_tenant)
    namespace: str = Field(default_factory=lambda: settings.app.default_namespace)

    # Timestamps
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
