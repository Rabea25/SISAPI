"""
Pagination for the list endpoints.

`/enrollments/` returned every row: 27,577 objects, 9.6 MB, in one 6.3-second
response. Nothing paginated, so the cost of every list endpoint grew with the
size of the database and the client had no way to ask for less.

The page size is client-adjustable but capped. Without a ceiling `?pageSize=`
is just the old behaviour with extra steps -- anyone can ask for all 27,577
rows again, and one request can still pin a worker for six seconds.
"""

from rest_framework.pagination import PageNumberPagination


class DefaultPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "pageSize"
    max_page_size = 200
