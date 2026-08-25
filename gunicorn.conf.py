"""
gunicorn configuration.

`manage.py runserver` is a development server: single process, a thread per
request, and it says so in its own documentation. Every benchmark up to this
point was taken against it, which is why the 300-user run showed connection
resets that had nothing to do with the code under test.

Worker count is the usual `2 x cores + 1`, but the real ceiling here is
Postgres. With CONN_MAX_AGE set, every worker holds a connection open, so
`workers` must stay below the server's `max_connections` (100 by default, and
some of those are reserved for superusers). On a 24-core machine the formula
asks for 49 workers; that fits, but only just, and it would not fit two
replicas behind nginx. WEB_CONCURRENCY overrides it.
"""

import multiprocessing
import os

bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")

_formula = multiprocessing.cpu_count() * 2 + 1
# Leave headroom under max_connections rather than discovering the limit as a
# 500 during a load test.
_connection_ceiling = int(os.environ.get("DB_CONNECTION_BUDGET", "40"))
workers = int(os.environ.get("WEB_CONCURRENCY", min(_formula, _connection_ceiling)))

worker_class = "sync"
timeout = 60
graceful_timeout = 30
keepalive = 5

accesslog = None          # the load test measures latency client-side
errorlog = "-"
loglevel = "warning"
