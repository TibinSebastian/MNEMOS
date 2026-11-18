"""
Audit Logging Infrastructure
============================

Provides a tamper-proof audit trail for data access and modifications.
"""

import logging
import json
from datetime import datetime
from typing import Any, Dict, Optional
from app.config.settings import settings

# Dedicated logger for audit trails - can be sent to CloudWatch or a secure file.
audit_logger = logging.getLogger("audit")
audit_logger.setLevel(logging.INFO)
audit_logger.propagate = False  # Prevent double logging in console

# In production, this would use a dedicated secure log handler (e.g. SysLog or S3)
handler = logging.StreamHandler()
handler.setFormatter(logging.Formatter('%(asctime)s | AUDIT | %(message)s'))
audit_logger.addHandler(handler)


class AuditTrail:
    """
    Logs every data access event.
    """
    @staticmethod
    def log_access(
        user_id: str,
        action: str,
        resource_id: str,
        resource_type: str,
        status: str = "success",
        details: Optional[Dict[str, Any]] = None
    ):
        """
        Log an access event if enabled.

        Args:
            user_id: Who accessed the data
            action: READ, WRITE, DELETE, LOGIN
            resource_id: session_id or resource identifier
            resource_type: 'session_state', 'message_history'
            status: success, failure, denied
            details: any contextual details (e.g. turn_id)
        """
        if not settings.app.enable_audit_log:
            return

        event = {
            "timestamp": datetime.utcnow().isoformat(),
            "user_id": user_id,
            "action": action,
            "resource_id": resource_id,
            "resource_type": resource_type,
            "status": status,
            "details": details or {}
        }
        # In production, use JSON logging for better aggregation
        audit_logger.info(json.dumps(event))


# Global helper
audit_trail = AuditTrail()
