"""Request-scoped reuse of fetched research pages for company contacts."""
from contextlib import contextmanager
from contextvars import ContextVar

_pages = ContextVar("company_contact_pages", default=None)


@contextmanager
def collect_pages():
    pages = []
    token = _pages.set(pages)
    try:
        yield pages
    finally:
        _pages.reset(token)


def remember_pages(content: str):
    pages = _pages.get()
    if pages is not None and content and content != "(website not reachable)":
        # Main research threads register the finished page collection. Crawl
        # executor threads never mutate a shared agent or a different request.
        pages.append(content)
