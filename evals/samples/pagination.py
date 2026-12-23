"""Pages of a sorted list, for the order overview."""


def page_of(items: list[str], page: int, size: int) -> list[str]:
    """Return one page. The first page has the number 1."""
    if page < 1 or size < 1:
        raise ValueError("page and size must be at least 1")
    start = page * size
    return items[start : start + size]
