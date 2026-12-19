"""app.py - container entry point (`python -m src.app`, as the Dockerfile runs it).

Maps the platform's PORT to SERVICE_PORT and listens on all interfaces inside the container, then
hands over to service.py. Run service.py directly for local work.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import service  # noqa: E402

if __name__ == "__main__":
    if os.environ.get("PORT") and not os.environ.get("SERVICE_PORT"):
        os.environ["SERVICE_PORT"] = os.environ["PORT"]
    os.environ.setdefault("SERVICE_HOST", "0.0.0.0")
    sys.exit(service.main(["--config", os.environ.get("SERVICE_CONFIG", "service.json")]
                          if os.path.exists(os.environ.get("SERVICE_CONFIG", "service.json")) else []))
