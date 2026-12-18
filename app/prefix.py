"""Serves the app under an optional URL path prefix configured as ``base_path``.

The reverse proxy may strip the prefix before forwarding (the usual nginx setup) or
pass the full path; both work. ``SCRIPT_NAME`` makes Flask's url_for() emit prefixed
URLs while PATH_INFO and request.path stay as the app's own routes.
"""
from .config import load_config, normalize_base_path


class BasePathMiddleware:
    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        try:
            prefix = normalize_base_path((load_config() or {}).get('base_path', '')) or ''
        except Exception:
            prefix = ''
        if not prefix:
            return self.wsgi_app(environ, start_response)

        existing = (environ.get('SCRIPT_NAME') or '').rstrip('/')
        if not existing.endswith(prefix):
            environ['SCRIPT_NAME'] = existing + prefix

        path = environ.get('PATH_INFO') or '/'
        if path == prefix:
            path = '/'
        elif path.startswith(prefix + '/'):
            path = path[len(prefix):]
        if not path.startswith('/'):
            path = '/' + path
        environ['PATH_INFO'] = path
        return self.wsgi_app(environ, start_response)
