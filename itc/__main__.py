import logging
import os

import uvicorn

from .api import create_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
uvicorn.run(create_app(), host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")))
