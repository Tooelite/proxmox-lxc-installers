# SPDX-License-Identifier: GPL-3.0-or-later
"""Populate a temporary library under calibre-debug and report its full version."""

import json
from pathlib import Path
import sys


def main():
    from calibre.constants import numeric_version
    from calibre.db.backend import DB
    from calibre.db.cache import Cache
    from calibre.ebooks.metadata.book.base import Metadata

    library, data = sys.argv[1:]
    cache = Cache(DB(library))
    try:
        cache.init()
        for row in json.loads(data):
            if "id" in row:
                bid = row.pop("id")
                for field, value in row.items():
                    cache.set_field(field, {bid: value})
            else:
                book = Path(row.pop("file"))
                mi = Metadata(row.pop("title"), [row.pop("author")])
                for field, value in row.items():
                    setattr(mi, field, value)
                bid = cache.create_book_entry(mi)
                cache.add_format(bid, book.suffix[1:].upper(), str(book))
    finally:
        cache.close()
    print(".".join(map(str, numeric_version)))


if __name__ == "__main__":
    main()
