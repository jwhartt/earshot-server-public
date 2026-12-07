"""Entry point: python -m earshot"""
import os

from . import ai, api, catalog, db, embeddings, recommend, scanner, seriescatalog


def main():
    # Set once before creating files or starting any worker threads.
    os.umask(0o077)
    db.init()
    scanner.start_background_scanner()
    ai.warm_up_async()  # load the AI model in the background, if AI is on
    embeddings.start_background_indexer(recommend.load_books)  # meaning search for Ask, if AI is on
    seriescatalog.start_background_job()  # complete series lists, if SERIES_LOOKUP=audible
    catalog.start_background_job()  # local book catalogue, if CATALOG_LOOKUP=audible
    api.serve()


if __name__ == "__main__":
    main()
