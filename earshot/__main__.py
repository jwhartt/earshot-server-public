"""Entry point: python -m earshot"""
import os

from . import api, db, scanner


def main():
    # Set once before creating files or starting any worker threads.
    os.umask(0o077)
    db.init()
    scanner.start_background_scanner()
    api.serve()


if __name__ == "__main__":
    main()
