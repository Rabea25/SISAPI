"""
Views, split by audience.

`views.py` was 1,141 lines: administrative CRUD, token handling, the student
portal and the educator gradebook in one file, each handler assembling its own
response dictionary field by field. The split is by *who calls it*, because
that is also how the permissions divide.
"""

from . import admin, auth, educator, ops, student  # noqa: F401
