"""
Settings package.

There is deliberately no auto-selection here. Every entry point names its
settings module explicitly:

    manage.py   -> API.settings.dev    (safe default for local work)
    wsgi.py     -> API.settings.prod   (safe default for deployment)
    asgi.py     -> API.settings.prod

Defaulting the *deployment* entry points to prod is the important half: if the
environment variable is ever missing in production, the app fails loudly on a
missing SECRET_KEY instead of quietly serving traffic with DEBUG=True.
"""
