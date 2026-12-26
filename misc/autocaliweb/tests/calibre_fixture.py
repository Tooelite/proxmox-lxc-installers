# SPDX-License-Identifier: GPL-3.0-or-later
"""Populate a temporary library under calibre-debug and report its full version.

What: Builds a small real Calibre library from a list of book rows.
When: The native test suites start this script when a real Calibre
      installation is available.
How: The suite passes a library path and a JSON list of rows. Rows with
     an "id" update fields of an existing book. Rows without an "id"
     create a new book from a file, a title and an author, then apply
     the remaining fields. The script prints the Calibre version.
Where: Started as a script through calibre-debug by the native suites;
       no other Python code imports this module.
"""

import json
from pathlib import Path
import sys


def main():
    # What: Create and fill the library, then report the Calibre version.
    # How: Open the database at the given path, write every row, and close
    #      it in a finally block so the database is never left open.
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
                # Existing book: set each named field to the given value.
                bid = row.pop("id")
                for field, value in row.items():
                    cache.set_field(field, {bid: value})
            else:
                # New book: create it from the file, title and author first,
                # then apply the remaining fields and add the format file.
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
