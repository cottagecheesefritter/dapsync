import logging

import uvicorn

from . import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

uvicorn.run("dapsync.api:app", host="0.0.0.0", port=config.PORT, log_level="warning")
