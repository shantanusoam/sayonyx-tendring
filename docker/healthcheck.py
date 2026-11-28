"""Container health probe. The reader runs with --require-auth, so an unauthenticated 401 means healthy."""
import os
import sys
import urllib.error
import urllib.request

URL = f"http://127.0.0.1:{os.environ.get('SAYONYX_PORT', '8765')}/v1/portals"

try:
    urllib.request.urlopen(URL, timeout=3)
except urllib.error.HTTPError as error:
    sys.exit(0 if error.code == 401 else 1)
except OSError:
    sys.exit(1)
sys.exit(0)
