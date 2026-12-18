"""Serving HomeHub under an optional URL prefix (base_path), e.g. behind nginx /homehub/."""
import io
import json
from html.parser import HTMLParser

import pytest

from api_support import Home
from app import admin
from app import blueprints
from app import config as config_module
from app.models import ShortURL, db


class _LinkCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.local = []
        self.data_urls = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if not value:
                continue
            if name in ('href', 'action', 'src') and value.startswith('/'):
                self.local.append((tag, name, value))
            elif name in ('data-status-url', 'data-page-url') and value.startswith('/'):
                self.data_urls.append((tag, name, value))


def _assert_prefixed(body, prefix='/homehub'):
    parser = _LinkCollector()
    parser.feed(body)
    assert parser.local, 'expected local links'
    for tag, attr, value in parser.local + parser.data_urls:
        assert value == prefix or value.startswith(prefix + '/'), (tag, attr, value)
    assert (prefix + prefix) not in body
    assert f'window.HOMEHUB_BASE = "{prefix}";' in body


def test_normalize_base_path():
    assert config_module.normalize_base_path(None) == ''
    assert config_module.normalize_base_path('') == ''
    assert config_module.normalize_base_path('/') == ''
    assert config_module.normalize_base_path('/homehub') == '/homehub'
    assert config_module.normalize_base_path('/homehub/') == '/homehub'
    assert config_module.normalize_base_path('homehub') == '/homehub'
    assert config_module.normalize_base_path('/apps/home-hub') == '/apps/home-hub'
    for bad in ('//homehub', '/home hub', '/homehub?x=1', '/homehub#x', '/../homehub',
                '/homehub/../x', '/homehub\\x', '/homehub//x'):
        assert config_module.normalize_base_path(bad) is None, bad


def test_default_config_has_empty_base_path(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch)
    assert home.app.config['HOMEHUB_CONFIG']['base_path'] == ''


def test_invalid_base_path_is_ignored_with_warning(tmp_path, monkeypatch, caplog):
    home = Home(tmp_path, monkeypatch)
    home.path.write_text('base_path: "//evil.example"\n', encoding='utf-8')
    monkeypatch.setattr(config_module, '_cache', {'key': None, 'config': None})
    with caplog.at_level('WARNING'):
        cfg = config_module.load_config()
    assert cfg['base_path'] == ''
    assert any('Ignoring invalid base_path' in r.getMessage() for r in caplog.records)
    assert home.client.get('/').status_code == 200


def test_pages_links_manifest_and_assets_are_prefixed(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch, base_path='/homehub')
    client = home.client

    for path in ('/', '/notes', '/upload', '/shopping', '/calendar', '/chores', '/recipes',
                 '/expiry', '/shorten', '/media', '/pdfs', '/qr', '/expenses',
                 '/expenses/recurring', '/expenses/import', '/trash'):
        # nginx strips the prefix before forwarding, but the path form works too
        for url in (path, '/homehub' + path):
            resp = client.get(url)
            assert resp.status_code == 200, (url, resp.status_code)
            _assert_prefixed(resp.get_data(as_text=True))

    # Internal healthcheck still answers at the app root
    assert client.get('/healthz').status_code == 200
    assert client.get('/homehub/healthz').status_code == 200

    # Static assets work both when the proxy strips the prefix and when it does not
    assert client.get('/static/js/base/app.js').status_code == 200
    assert client.get('/homehub/static/js/base/app.js').status_code == 200

    manifest = client.get('/homehub/manifest.webmanifest').get_json()
    assert manifest['start_url'] == '/homehub/'
    assert manifest['scope'] == '/homehub/'
    assert all(icon['src'].startswith('/homehub/static/') for icon in manifest['icons'])


def test_redirects_keep_the_prefix(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch, base_path='/homehub', password='site-secret')
    client = home.client
    for url in ('/', '/notes', '/homehub/notes'):
        resp = client.get(url)
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/homehub/login'), resp.headers['Location']

    login_page = client.get('/homehub/login')
    assert login_page.status_code == 200
    _assert_prefixed(login_page.get_data(as_text=True))

    resp = client.post('/homehub/login', data={'password': 'site-secret'})
    assert resp.status_code == 302
    assert resp.headers['Location'].endswith('/homehub/')
    assert client.get('/homehub/').status_code == 200


def test_site_password_gate_and_cross_site_writes_with_prefix(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch, base_path='/homehub', password='site-secret')
    secret = home.token('Hermes', notice='read')

    assert home.client.get('/homehub/api/v1/').status_code == 401
    assert home.client.get('/homehub/api/v1/', headers={'Authorization': f'Bearer {secret}'}).status_code == 200
    assert home.client.get('/api/v1/', headers={'Authorization': f'Bearer {secret}'}).status_code == 200

    # The before-request cross-site hook still sees the internal path and blocks the write
    resp = home.client.post('/homehub/notes', data={'content': 'x', 'creator': 'Priya'},
                            headers={'Sec-Fetch-Site': 'cross-site'})
    assert resp.status_code == 403


def test_api_and_openapi_server_url_with_prefix(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch, base_path='/homehub')
    secret = home.token('Hermes', notice='read')
    headers = {'Authorization': f'Bearer {secret}'}

    resp = home.client.get('/homehub/api/v1/', headers=headers)
    assert resp.status_code == 200
    assert resp.get_json()['token'] == 'Hermes'

    doc = home.client.get('/homehub/api/v1/openapi.json', headers=headers).get_json()
    assert doc['servers'] == [{'url': 'http://localhost/homehub/api/v1'}]

    mcp = home.client.post('/homehub/api/v1/mcp', headers=headers,
                           json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
    assert mcp.status_code == 200


def test_calendar_feed_with_prefix(tmp_path, monkeypatch):
    token = 'test-token-0123456789abcdefghij'
    home = Home(tmp_path, monkeypatch, base_path='/homehub', calendar_feed={'token': token})
    for url in (f'/homehub/calendar.ics?token={token}', f'/calendar.ics?token={token}'):
        resp = home.client.get(url)
        assert resp.status_code == 200, url
        assert resp.get_data(as_text=True).startswith('BEGIN:VCALENDAR')


def test_short_link_urls_with_prefix(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch, base_path='/homehub')
    with home.app.app_context():
        db.session.add(ShortURL(original_url='https://example.com/x', short_code='abc123', creator='Mom'))
        db.session.commit()
    page = home.client.get('/homehub/shorten').get_data(as_text=True)
    assert 'href="/homehub/s/abc123"' in page
    assert 'http://localhost/homehub/s/abc123' in page
    resp = home.client.get('/homehub/s/abc123')
    assert resp.status_code == 302 and resp.headers['Location'] == 'https://example.com/x'


def test_service_worker_uses_prefix(tmp_path, monkeypatch):
    monkeypatch.setenv('SW_CACHE_VERSION', '9')
    monkeypatch.setattr(blueprints, '_sw_version_cache', [])
    home = Home(tmp_path, monkeypatch, base_path='/homehub')
    sw = home.client.get('/homehub/sw.js').get_data(as_text=True)
    assert 'const BASE = "/homehub";' in sw
    assert "const CACHE_NAME = 'homehub-v9-en-homehub';" in sw
    assert '"/homehub/"' in sw and '"/homehub/static/js/reminders_api.js?v=' in sw
    assert "startsWith(BASE + '/api/')" in sw
    assert "caches.match(BASE + '/')" in sw


def test_admin_pages_keep_prefix_and_curl_example(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch, base_path='/homehub')
    with home.ctx():
        admin.set_admin_password('4321')
    assert home.client.post('/homehub/admin/unlock', json={'password': '4321'}).get_json()['ok']

    backups = home.client.get('/homehub/admin/backups?user=Administrator')
    assert backups.status_code == 200
    _assert_prefixed(backups.get_data(as_text=True))

    page = home.client.get('/homehub/admin/api?user=Administrator')
    assert page.status_code == 200
    _assert_prefixed(page.get_data(as_text=True))

    created = home.client.post('/homehub/admin/api/create',
                               data={'user': 'Administrator', 'name': 'Prefix Test', 'perm_notice': 'read'})
    assert created.status_code == 200
    body = created.get_data(as_text=True)
    assert 'http://localhost/homehub/api/v1/' in body
    _assert_prefixed(body)


def test_too_large_upload_redirects_inside_prefix(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch, base_path='/homehub')
    monkeypatch.setattr('app.blueprints.auth.upload_limit_bytes', lambda cfg: 1024)
    data = {'creator': 'Alice', 'files': (io.BytesIO(b'x' * 4096), 'big.bin')}
    for referer, expected in (
        ('http://localhost/homehub/upload', '/homehub/upload'),
        ('http://localhost/homehub/pdfs', '/homehub/pdfs'),
        ('http://localhost/homehub/not-a-page', '/homehub/'),
        ('https://evil.example/homehub/upload', '/homehub/'),
    ):
        resp = home.client.post('/homehub/upload', data=data, content_type='multipart/form-data',
                                headers={'Referer': referer})
        data = {'creator': 'Alice', 'files': (io.BytesIO(b'x' * 4096), 'big.bin')}
        assert resp.status_code == 302
        assert resp.headers['Location'] == expected, (referer, resp.headers['Location'])
