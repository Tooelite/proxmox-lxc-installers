# SPDX-License-Identifier: GPL-3.0-or-later
"""Read ACW's existing Calibre session; never open a database by path.

What: Session helpers that read metadata through ACW's own database
      layer, so content filters and visibility stay in force.
When: Used whenever a tool needs the live metadata of the library.
How:  Queries go through calibre_db.session and common_filters, never
      through a separate database connection.
Where: metadata_tools/shared; called by the tools' routes and tests.
"""

from .values import Value

# ACW cps/db.py: metadata entities and book link tables.
_LINKS = {
    "tags": ("books_tags_link", "tag"),
    "authors": ("books_authors_link", "author"),
    "series": ("books_series_link", "series"),
    "publishers": ("books_publishers_link", "publisher"),
}


# What: The visible values of one field, with their books.
def read_visible_session(field, calibre_db, db, *, restrict=True):
    """Return only metadata linked to books visible under ACW content filters.

    Archived books are included; language, tag and restricted-column filters
    remain in force. Unlinked values are deliberately excluded from this view.
    """
    models = {
        "tags": db.Tags,
        "authors": db.Authors,
        "series": db.Series,
        "publishers": db.Publishers,
    }
    if field not in _LINKS:
        raise ValueError("Unsupported metadata field")
    link_name, key = _LINKS[field]
    model = models[field]
    link = getattr(db, link_name)
    session = calibre_db.session
    with session.no_autoflush:
        rows = (session.query(model.id, model.name, db.Books.id, db.Books.title)
                .select_from(model)
                .join(link, link.c[key] == model.id)
                .join(db.Books, db.Books.id == link.c.book)
                .order_by(model.id, db.Books.id))
        if restrict:
            rows = rows.filter(calibre_db.common_filters(allow_show_archived=True))
        values = {}
        books = {}
        for value_id, name, book_id, title in rows:
            _, ids = values.setdefault(value_id, (name, []))
            ids.append(book_id)
            books[book_id] = title
    return (tuple(Value(i, name, tuple(ids)) for i, (name, ids) in values.items()),
            books)


# What: Which book ids exist and which pass the content filters.
def book_visibility(calibre_db, db):
    """Distinguish books filtered by ACW from books no longer in the library."""
    with calibre_db.session.no_autoflush:
        query = calibre_db.session.query(db.Books.id)
        existing = {book_id for book_id, in query}
        visible = {book_id for book_id, in query.filter(
            calibre_db.common_filters(allow_show_archived=True))}
    return existing, visible


# What: The library UUID that binds records to one library.
def library_id(session, db):
    """Use Calibre's library UUID so rules cannot leak across libraries."""
    identifier = session.query(db.Library_Id.uuid).scalar()
    if not identifier:
        raise ValueError("Library identity unavailable")
    return identifier
