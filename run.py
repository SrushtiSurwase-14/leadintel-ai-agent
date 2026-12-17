"""Entry point:  python run.py [domains...] [--csv] [--max-pages N]"""
import sys

from app.main import main

if __name__ == "__main__":
    sys.exit(main())
