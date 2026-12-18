import json
import re
from datetime import datetime

import pytest

from app import create_app, db
from app.blueprints import media_pdfs
from app.models import Media


@pytest.fixture()
def app():
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite://', 'SECRET_KEY': 'test'})
    with app.app_context():
        db.create_all()
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


class FakeProcess:
    def __init__(self, lines=(), returncode=0):
        self.stdout = iter(lines)
        self.returncode = returncode

    def wait(self):
        return self.returncode


class InlineThread:
    def __init__(self, target, args, daemon):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def queue_media(app, client, monkeypatch, tmp_path, data=None, popen=None):
    media_dir = tmp_path / 'media'
    media_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(media_pdfs, 'MEDIA_FOLDER', str(media_dir))
    monkeypatch.setattr(media_pdfs, 'Thread', InlineThread)
    monkeypatch.setattr(media_pdfs, 'is_url_safe_for_fetch', lambda url: True)
    monkeypatch.setattr(media_pdfs, 'is_supported_site', lambda url: True)
    monkeypatch.setattr(media_pdfs.subprocess, 'Popen', popen or (lambda command, **kwargs: FakeProcess()))
    payload = {'url': 'https://example.com/video', 'creator': 'Alice'}
    if data:
        payload.update(data)
    return client.post('/media', data=payload), media_dir


def test_normalize_media_label():
    assert media_pdfs.normalize_media_label('  <b>Привет</b> &amp; мир\x00  ') == 'Привет & мир'
    assert len(media_pdfs.normalize_media_label('x' * 300)) == 256
    assert media_pdfs.normalize_media_label('  \n\t ') == ''


def test_form_name_becomes_label_without_touching_url(app, client, monkeypatch, tmp_path):
    resp, _media_dir = queue_media(
        app, client, monkeypatch, tmp_path,
        data={'name': '  <b>Поездка</b> &amp; озеро  '},
    )
    assert resp.status_code == 302
    with app.app_context():
        media = db.session.execute(db.select(Media)).scalar_one()
        assert media.title == 'Поездка & озеро'
        assert media.url == 'https://example.com/video'


def test_blank_form_name_keeps_url_as_title(app, client, monkeypatch, tmp_path):
    queue_media(app, client, monkeypatch, tmp_path, data={'name': '   '})
    with app.app_context():
        media = db.session.execute(db.select(Media)).scalar_one()
        assert media.title == media.url


def test_metadata_title_labels_and_renames_download(app, client, monkeypatch, tmp_path):
    def fake_popen(command, **kwargs):
        meta_file = command[command.index('--print-to-file') + 2]
        with open(meta_file, 'w', encoding='utf-8') as f:
            f.write(json.dumps('  <i>Урок</i> &amp; отдых  ') + '\n')
        output = command[command.index('-o') + 1].replace('%(ext)s', 'mp4')
        with open(output, 'w', encoding='utf-8') as f:
            f.write('video')
        return FakeProcess()

    queue_media(app, client, monkeypatch, tmp_path, popen=fake_popen)
    with app.app_context():
        media = db.session.execute(db.select(Media)).scalar_one()
        assert media.title == 'Урок & отдых'
        assert media.status == 'done'
        assert re.fullmatch(r'\d{8}-\d{4}-Urok_otdykh\.mp4', media.filepath)
        assert (tmp_path / 'media' / media.filepath).is_file()
        assert not list((tmp_path / 'media').glob('media_*.mp4'))
        assert not list((tmp_path / 'media-fragments').glob('*'))


def test_explicit_name_wins_over_metadata(app, client, monkeypatch, tmp_path):
    def fake_popen(command, **kwargs):
        meta_file = command[command.index('--print-to-file') + 2]
        with open(meta_file, 'w', encoding='utf-8') as f:
            f.write(json.dumps('Метаданные') + '\n')
        output = command[command.index('-o') + 1].replace('%(ext)s', 'mp4')
        with open(output, 'w', encoding='utf-8') as f:
            f.write('video')
        return FakeProcess()

    queue_media(app, client, monkeypatch, tmp_path, data={'name': 'Поездка'}, popen=fake_popen)
    with app.app_context():
        media = db.session.execute(db.select(Media)).scalar_one()
        assert media.title == 'Поездка'
        assert re.fullmatch(r'\d{8}-\d{4}-Poezdka\.mp4', media.filepath)


def test_metadata_without_usable_slug_keeps_technical_name(app, client, monkeypatch, tmp_path):
    def fake_popen(command, **kwargs):
        meta_file = command[command.index('--print-to-file') + 2]
        with open(meta_file, 'w', encoding='utf-8') as f:
            f.write(json.dumps('🎬🎬') + '\n')
        output = command[command.index('-o') + 1].replace('%(ext)s', 'mp4')
        with open(output, 'w', encoding='utf-8') as f:
            f.write('video')
        return FakeProcess()

    queue_media(app, client, monkeypatch, tmp_path, popen=fake_popen)
    with app.app_context():
        media = db.session.execute(db.select(Media)).scalar_one()
        assert media.title == '🎬🎬'
        assert media.filepath.startswith('media_')
        assert media.filepath.endswith('.mp4')


def test_user_rename_while_pending_wins_over_metadata(app, client, monkeypatch, tmp_path):
    def fake_popen(command, **kwargs):
        with app.app_context():
            media = db.session.execute(db.select(Media)).scalar_one()
            media.title = 'Выбрано пользователем'
            db.session.commit()
        meta_file = command[command.index('--print-to-file') + 2]
        with open(meta_file, 'w', encoding='utf-8') as f:
            f.write(json.dumps('Метаданные') + '\n')
        output = command[command.index('-o') + 1].replace('%(ext)s', 'mp4')
        with open(output, 'w', encoding='utf-8') as f:
            f.write('video')
        return FakeProcess()

    queue_media(app, client, monkeypatch, tmp_path, popen=fake_popen)
    with app.app_context():
        media = db.session.execute(db.select(Media)).scalar_one()
        assert media.title == 'Выбрано пользователем'
        assert re.fullmatch(r'\d{8}-\d{4}-Vybrano_pol_zovatelem\.mp4', media.filepath)


def make_done_media(app, tmp_path, label='Поездка &amp; озеро', filename='media_123.mp4'):
    media_dir = tmp_path / 'media'
    media_dir.mkdir(exist_ok=True)
    (media_dir / filename).write_text('video', encoding='utf-8')
    with app.app_context():
        media = Media(
            title=label,
            url='https://example.com/video',
            creator='Alice',
            filepath=filename,
            status='done',
            download_time=datetime(2026, 12, 18, 16, 30),
        )
        db.session.add(media)
        db.session.commit()
        return media.id, media_dir


def test_rename_updates_label_and_physical_file(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(media_pdfs, 'MEDIA_FOLDER', str(tmp_path / 'media'))
    media_id, media_dir = make_done_media(app, tmp_path, label='https://example.com/video')
    resp = client.post(f'/media/rename/{media_id}', data={'user': 'Alice', 'name': '  Поездка &amp; озеро '})
    assert resp.status_code == 302
    with app.app_context():
        media = db.session.get(Media, media_id)
        assert media.title == 'Поездка & озеро'
        assert re.fullmatch(r'\d{8}-\d{4}-Poezdka_ozero\.mp4', media.filepath)
    assert not (media_dir / 'media_123.mp4').exists()
    assert (media_dir / media.filepath).is_file()


def test_rename_can_be_done_on_pending_download(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(media_pdfs, 'MEDIA_FOLDER', str(tmp_path / 'media'))
    with app.app_context():
        media = Media(title='https://example.com/video', url='https://example.com/video',
                      creator='Alice', filepath='', status='pending')
        db.session.add(media)
        db.session.commit()
        media_id = media.id
    resp = client.post(f'/media/rename/{media_id}', data={'user': 'Alice', 'name': 'Будущее видео'})
    assert resp.status_code == 302
    with app.app_context():
        media = db.session.get(Media, media_id)
        assert media.title == 'Будущее видео'
        assert media.filepath == ''


def test_rename_requires_owner_and_nonempty_name(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(media_pdfs, 'MEDIA_FOLDER', str(tmp_path / 'media'))
    media_id, _media_dir = make_done_media(app, tmp_path, label='https://example.com/video')
    refused = client.post(f'/media/rename/{media_id}', data={'user': 'Bob', 'name': 'Чужое'},
                          follow_redirects=True)
    assert 'Not allowed to rename download.' in refused.get_data(as_text=True)
    empty = client.post(f'/media/rename/{media_id}', data={'user': 'Alice', 'name': '   '},
                        follow_redirects=True)
    assert 'Name cannot be empty.' in empty.get_data(as_text=True)
    with app.app_context():
        media = db.session.get(Media, media_id)
        assert media.title == 'https://example.com/video'
        assert media.filepath == 'media_123.mp4'


def test_rename_failure_leaves_record_unchanged(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(media_pdfs, 'MEDIA_FOLDER', str(tmp_path / 'media'))
    media_id, _media_dir = make_done_media(app, tmp_path, label='https://example.com/video')

    def fail(*args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(media_pdfs.os, 'rename', fail)
    resp = client.post(f'/media/rename/{media_id}', data={'user': 'Alice', 'name': 'Новое имя'},
                       follow_redirects=True)
    assert 'Could not rename the file on disk.' in resp.get_data(as_text=True)
    with app.app_context():
        media = db.session.get(Media, media_id)
        assert media.title == 'https://example.com/video'
        assert media.filepath == 'media_123.mp4'


def test_download_uses_label_as_browser_filename(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(media_pdfs, 'MEDIA_FOLDER', str(tmp_path / 'media'))
    media_id, media_dir = make_done_media(app, tmp_path, label='Поездка &amp; озеро')
    with app.app_context():
        media = db.session.get(Media, media_id)
        expected = media_pdfs._media_filename(media, 'Поездка & озеро', '.mp4')
    resp = client.get('/media/media_123.mp4')
    assert resp.status_code == 200
    assert expected in resp.headers['Content-Disposition']


def test_delete_removes_only_exact_renamed_file(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(media_pdfs, 'MEDIA_FOLDER', str(tmp_path / 'media'))
    media_id, media_dir = make_done_media(app, tmp_path, label='Поездка', filename='Trip.mp4')
    (media_dir / 'Trip2.mp4').write_text('other', encoding='utf-8')
    resp = client.post(f'/media/delete/{media_id}', data={'user': 'Alice'})
    assert resp.status_code == 302
    assert not (media_dir / 'Trip.mp4').exists()
    assert (media_dir / 'Trip2.mp4').exists()
