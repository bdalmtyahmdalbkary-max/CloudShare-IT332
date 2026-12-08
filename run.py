"""WSGI entrypoint.

Development:  python run.py
Production:   gunicorn --workers 1 --threads 16 --bind 0.0.0.0:5000 run:app

One worker is mandatory, not a preference: leader-election state lives in the
process, so a second worker would disagree with the first about who leads.
"""

import os

from app import create_app
from app.config import Config

app = create_app()

if __name__ == "__main__":
    # NODE_PORT is this project's own setting; PORT is the convention hosting
    # platforms (and preview proxies) use to tell the process where to listen.
    port = int(os.environ.get("PORT") or os.environ.get("NODE_PORT") or Config.NODE_PORT)
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)