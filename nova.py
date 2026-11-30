"""Lance NOVA : python nova.py  (Python 3.9 ou plus, aucune installation requise)."""
import sys

if sys.version_info < (3, 9):
    sys.exit("NOVA a besoin de Python 3.9 ou plus récent : https://www.python.org/downloads/")

from nova.server import serve

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8750
    serve(port, open_browser="--no-browser" not in sys.argv)
