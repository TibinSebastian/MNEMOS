"""
Redis Client Infrastructure
===========================

Manages Redis connection pooling and provides health check functionality.
Now supports SSL for encryption in transit.
"""

import redis
from redis.connection import ConnectionPool, SSLConnection, Connection
from typing import Optional
import logging
from tenacity import retry, stop_after_attempt, wait_exponential

from app.config.settings import settings

logger = logging.getLogger(__name__)


class RedisClient:
    """
    Redis client with connection pooling and SSL support.
    """

    _instance: Optional['RedisClient'] = None
    _pool: Optional[ConnectionPool] = None
    _client: Optional[redis.Redis] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        """Initialize Redis connection pool"""
        if self._pool is None:
            self._initialize_pool()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True
    )
    def _initialize_pool(self):
        """Create Redis connection pool with SSL support"""
        try:
            # For production, ssl=True should be forced.
            ssl_enabled = getattr(settings.redis, 'ssl', False)
            ssl_cert_reqs = getattr(settings.redis, 'ssl_cert_reqs', 'none')

            # Use SSLConnection class if SSL is enabled, otherwise base Connection
            connection_class = SSLConnection if ssl_enabled else Connection

            # Connection kwargs for the specific connection class
            connection_kwargs = {
                'host': settings.redis.host,
                'port': settings.redis.port,
                'password': settings.redis.password,
                'db': settings.redis.db,
                'socket_timeout': settings.redis.socket_timeout,
                'socket_connect_timeout': settings.redis.socket_connect_timeout,
                'decode_responses': True,
                'encoding': 'utf-8',
            }

            if ssl_enabled:
                connection_kwargs['ssl_cert_reqs'] = ssl_cert_reqs

            # Create connection pool
            self._pool = ConnectionPool(
                connection_class=connection_class,
                max_connections=settings.redis.max_connections,
                **connection_kwargs
            )

            # Create Redis client
            self._client = redis.Redis(connection_pool=self._pool)

            logger.info(
                f"Redis connection pool initialized (SSL={ssl_enabled}): "
                f"{settings.redis.host}:{settings.redis.port}"
            )

        except Exception as e:
            logger.warning(f"Failed to initialize Redis connection pool: {e}")
            self._pool = None
            self._client = None

    def get_client(self) -> Optional[redis.Redis]:
        if self._client is None:
            try:
                self._initialize_pool()
            except Exception:
                return None
        return self._client

    def health_check(self) -> bool:
        try:
            client = self.get_client()
            if client is None:
                return False
            return client.ping() is True
        except Exception:
            return False

    def close(self):
        if self._pool:
            try:
                self._pool.disconnect()
            except Exception:
                pass
            finally:
                self._pool = None
                self._client = None


# Global Redis client instance
redis_client = RedisClient()
