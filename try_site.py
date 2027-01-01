"""Run the site on this computer for trying it out, with ready-made logins and
no real email. Needs Python 3.12 or newer. Every start begins with fresh data.

    pip install -r requirements.txt
    python try_site.py
"""

import os
import sys
import tempfile

from werkzeug.serving import run_simple

from app.main import create_app
from app.testsite.data import ACCOUNTS, PASSWORD


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    os.environ.update(TEST_MODE="1", BASE_URL=f"http://localhost:{port}")
    with tempfile.TemporaryDirectory(prefix="salon-test-", ignore_cleanup_errors=True) as folder:
        app = create_app(DATABASE=os.path.join(folder, "salon.db"))
        print(f"\nOpen http://localhost:{port}\n\nPassword for every account: {PASSWORD}")
        for role, email in ACCOUNTS:
            print(f"  {role:18} {email}")
        print("\nPress Ctrl+C to stop.\n", flush=True)
        run_simple("localhost", port, app, threaded=True)


if __name__ == "__main__":
    main()
