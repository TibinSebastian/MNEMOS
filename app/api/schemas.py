"""
API Schemas
===========

Pydantic models for API requests and responses.
"""

from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
from datetime import datetime


class ChatRequest(BaseModel):
    """Request model for chat endpoint"""
    message: str = Field(..., description="User message", min_length=1)
    session_id: Optional[str] = Field(None, description="Session ID for maintaining conversation state")
    language: Optional[str] = Field("en", description="Language preference, e.g., 'en' or 'es'")


class LanguageChangeRequest(BaseModel):
    """Request model for language change endpoint"""
    language: str = Field(..., description="Language preference, e.g., 'en' or 'es'", min_length=2, max_length=10)


class ChatResponse(BaseModel):
    """Response model for non-streaming chat"""
    session_id: str
    response: str
    suggestions: list[str] = Field(default_factory=list)
    redirect_url: Optional[str] = None
    timestamp: str


class HealthResponse(BaseModel):
    """Health check response"""
    status: str
    timestamp: str
    services: Dict[str, bool]


class SessionInfo(BaseModel):
    """Session information response"""
    session_id: str
    tenant: str
    created_at: str
    last_activity: str


class SessionDeleteResponse(BaseModel):
    """Session deletion response"""
    message: str
    session_id: str


class SessionListResponse(BaseModel):
    """List of sessions response"""
    total_sessions: int
    sessions: list[SessionInfo]
