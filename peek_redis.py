import redis
import json
import os
import sys

# Add current directory to path so we can import our modules
sys.path.append(os.getcwd())

from app.config.settings import settings
from app.infra.encryption import encryptor

# Connect to Redis using project settings
r = redis.Redis(
    host=settings.redis.host,
    port=settings.redis.port,
    password=settings.redis.password,
    db=settings.redis.db,
    decode_responses=True
)

def peek_session(session_id, tenant="personal"):
    redis_key = f"session:{tenant}:{session_id}"
    data = r.get(redis_key)
    if data:
        print(f"\n--- Session Data: {redis_key} ---")
        try:
            decrypted = encryptor.decrypt(data)
            print(json.dumps(json.loads(decrypted), indent=2))
        except Exception as e:
            print(f"Error decrypting session: {e}")
            print(f"Raw data: {data[:50]}...")
    else:
        print(f"No session found for {redis_key}")

def peek_history(session_id, tenant="personal"):
    # Use the environment from settings to match the app's key generation
    env = settings.app.env
    redis_key = f"psa:{tenant}:{env}:sess:{session_id}:turns"
    messages = r.lrange(redis_key, 0, -1)
    if messages:
        print(f"\n--- Message History: {redis_key} ---")
        for msg in messages:
            try:
                decrypted = encryptor.decrypt(msg)
                print(json.dumps(json.loads(decrypted), indent=2))
            except Exception as e:
                print(f"Error decrypting message: {e}")
    else:
        print(f"No history found for {redis_key}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(f"Environment: {settings.app.env}")
        print(f"Redis Host: {settings.redis.host}:{settings.redis.port}")
        print("\nUsage: python peek_redis.py <session_id>")
        
        # List keys to help user find a session
        keys = r.keys("session:*")
        if keys:
            print("\nAvailable sessions:")
            for k in keys:
                parts = k.split(':')
                if len(parts) >= 3:
                    print(f"  Tenant: {parts[1]}, ID: {parts[2]}")
                else:
                    print(f"  {k}")
        
        # Also list history keys
        history_keys = r.keys("psa:*:*:sess:*:turns")
        if history_keys:
            print("\nAvailable history logs:")
            for k in history_keys:
                print(f"  {k}")
    else:
        sid = sys.argv[1]
        # Try to infer tenant if possible, or default to personal
        peek_session(sid)
        peek_history(sid)
