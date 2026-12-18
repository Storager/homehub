import json, os, re, secrets, shutil, subprocess, sys, tempfile, unicodedata
from datetime import timezone
from flask_babel import gettext as _
from threading import Thread
from flask import render_template, request, redirect, url_for, send_from_directory, jsonify, current_app, flash
from unidecode import unidecode
from ..models import db, Media, PDF
from ..blueprints import main_bp
from ..clock import utcnow
from ..config import media_fragment_dir
from ..admin import can_modify
from ..security import sanitize_text, sanitize_plain_text, sanitize_url, is_url_safe_for_fetch
from werkzeug.utils import secure_filename
from ..storage import unique_name


BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
MEDIA_FOLDER = os.path.join(BASE_DIR, 'media')
PDF_FOLDER = os.path.join(BASE_DIR, 'pdfs')
YTDLP_RUNNER = os.path.join(BASE_DIR, 'app', 'ytdlp_runner.py')
MAX_MEDIA_LABEL = 256
MAX_MEDIA_SLUG = 40
# yt-dlp prints these when no supported-site extractor matches the link
UNSUPPORTED_MARKERS = ('Unsupported URL', 'No suitable extractor')
_site_extractors = []


def normalize_media_label(value) -> str:
    text = sanitize_plain_text(str(value or ''))
    text = unicodedata.normalize('NFKC', text)
    text = ''.join(ch for ch in text if ch.isspace() or not unicodedata.category(ch).startswith('C'))
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:MAX_MEDIA_LABEL].strip()


def media_label(media) -> str:
    title = normalize_media_label(media.title)
    if title and title != (media.url or '').strip():
        return title
    return ''


def _media_slug(label: str) -> str:
    slug = re.sub(r'[^A-Za-z0-9]+', '_', unidecode(label or '')).strip('_')
    return slug[:MAX_MEDIA_SLUG].rstrip('_')


def _download_stamp(media) -> str:
    value = media.download_time or utcnow()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().strftime('%Y%m%d-%H%M')


def _media_filename(media, label: str, ext: str) -> str:
    if ext and label.lower().endswith(ext.lower()):
        label = label[:-len(ext)]
    slug = _media_slug(label)
    if not slug:
        return ''
    return f"{_download_stamp(media)}-{slug}{ext}"


def _rename_media_file(media, label: str) -> bool:
    current = media.filepath or ''
    if not current:
        return False
    path = os.path.join(MEDIA_FOLDER, os.path.basename(current))
    if not os.path.isfile(path):
        return False
    ext = os.path.splitext(current)[1]
    desired = _media_filename(media, label, ext)
    if not desired or desired == current:
        return False
    target = unique_name(MEDIA_FOLDER, desired)
    os.rename(path, os.path.join(MEDIA_FOLDER, target))
    media.filepath = target
    return True


def _read_metadata_title(path: str) -> str:
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                try:
                    value = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if isinstance(value, str):
                    label = normalize_media_label(value)
                    if label:
                        return label
    except OSError:
        pass
    return ''


def is_supported_site(url: str) -> bool:
    """True when one of yt-dlp's site extractors handles the link (no network needed).

    The generic extractor is left out: it takes any URL and follows redirects, so a
    direct file or short link could reach other devices on the home network.
    """
    if not _site_extractors:
        from yt_dlp.extractor import gen_extractor_classes
        _site_extractors.extend(c for c in gen_extractor_classes() if c.ie_key() != 'Generic')
    return any(extractor.suitable(url) for extractor in _site_extractors)


@main_bp.route('/media', methods=['GET', 'POST'])
def media():
    if request.method == 'POST':
        url = sanitize_url(request.form['url'])
        name = normalize_media_label(request.form.get('name', ''))
        creator = sanitize_text(request.form['creator'])
        if not is_url_safe_for_fetch(url):
            flash(_('Invalid or disallowed URL. Only external http(s) URLs are allowed.'), 'error')
            return redirect(url_for('main.media'))
        if not is_supported_site(url):
            flash(_('This site is not supported. For a direct file link, open it in your browser and save it from there.'), 'error')
            return redirect(url_for('main.media'))
        fmt = sanitize_text(request.form.get('format', 'mp4'))
        quality = sanitize_text(request.form.get('quality', 'best'))
        base = f"media_{int(utcnow().timestamp())}"
        output_tmpl = os.path.join(MEDIA_FOLDER, base + ".%(ext)s")
        media_obj = Media(title=name or url, url=url, creator=creator, filepath='', status='pending')
        db.session.add(media_obj)
        db.session.commit()
        flash(_('Download queued. You can switch tabs; refresh to check status.'), 'info')
        cmd = [sys.executable, YTDLP_RUNNER, "-o", output_tmpl]
        # yt-dlp's generic extractor downloads any URL and follows redirects past the address
        # check above, e.g. a short link pointing at the home network, so only supported sites are used
        cmd += ["--use-extractors", "default,-generic"]
        if fmt == 'mp3':
            cmd += ["-x", "--audio-format", "mp3"]
        else:
            selected = quality or 'best'
            if selected == 'best':
                fmt_string = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
            else:
                fmt_string = f"{selected}/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best"
            cmd += ["-f", fmt_string, "--merge-output-format", "mp4"]
        cmd += [url]

        app_obj = current_app._get_current_object()
        fragment_root = media_fragment_dir(current_app.config.get('HOMEHUB_CONFIG') or {})

        def worker(app, mid: int, base_prefix: str, command: list, fragment_root: str):
            with app.app_context():
                m = db.session.get(Media, mid)
                fragment_dir = None
                meta_dir = None
                try:
                    if fragment_root:
                        try:
                            os.makedirs(fragment_root, exist_ok=True)
                            fragment_dir = tempfile.mkdtemp(prefix=base_prefix + '-', dir=fragment_root)
                        except OSError:
                            app.logger.warning(
                                'Could not create media fragment directory %s; using the media folder',
                                fragment_root)
                            fragment_dir = None
                    meta_dir = fragment_dir or tempfile.mkdtemp(prefix='homehub-media-meta-')
                    meta_file = os.path.join(meta_dir, 'metadata.jsonl')
                    env = os.environ.copy()
                    if fragment_dir:
                        env['HOMEHUB_YTDLP_FRAGMENT_DIR'] = fragment_dir
                    else:
                        env.pop('HOMEHUB_YTDLP_FRAGMENT_DIR', None)
                    run_command = list(command)
                    url_arg = run_command.pop()
                    run_command += ['--print-to-file', 'before_dl:%(title)j', meta_file, url_arg]
                    proc = subprocess.Popen(run_command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, bufsize=1, env=env)
                    last_percent = -1
                    unsupported = False
                    for line in proc.stdout:
                        if any(marker in line for marker in UNSUPPORTED_MARKERS):
                            unsupported = True
                        try:
                            m = db.session.get(Media, mid)
                            if not m:
                                continue
                            match = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
                            if match:
                                p = int(float(match.group(1)))
                                if p != last_percent and p % 5 == 0:
                                    m.progress = f"{p}%"
                                    db.session.commit()
                                    last_percent = p
                        except Exception:
                            pass
                    ret = proc.wait()
                    m = db.session.get(Media, mid)
                    if m is not None:
                        db.session.refresh(m)
                    meta_title = _read_metadata_title(meta_file)
                    if m is not None and meta_title and not media_label(m):
                        m.title = meta_title
                    if ret != 0 and unsupported:
                        if m is not None:
                            m.status = 'unsupported'
                        return
                    if ret != 0:
                        raise RuntimeError(f"yt-dlp exited with {ret}")
                    saved = None
                    for fname in os.listdir(MEDIA_FOLDER):
                        if fname.startswith(base_prefix):
                            saved = fname
                            break
                    if m is not None:
                        m.filepath = saved or ''
                        if saved and media_label(m):
                            try:
                                _rename_media_file(m, media_label(m))
                            except OSError:
                                app.logger.exception('Could not rename media file %s', saved)
                        m.status = 'done'
                except Exception:
                    if m is not None:
                        m.status = 'error'
                finally:
                    for folder in {path for path in (fragment_dir, meta_dir) if path}:
                        shutil.rmtree(folder, ignore_errors=True)
                    if m is not None:
                        m.progress = None
                        db.session.commit()

        Thread(target=worker, args=(app_obj, media_obj.id, base, cmd, fragment_root), daemon=True).start()
        return redirect(url_for('main.media'))
    media_list = Media.query.order_by(Media.download_time.desc()).all()
    config = current_app.config['HOMEHUB_CONFIG']
    return render_template('media.html', media_list=media_list, config=config)


@main_bp.route('/media/status/<int:media_id>')
def media_status(media_id):
    m = db.get_or_404(Media, media_id)
    return jsonify({'status': m.status, 'progress': m.progress, 'filepath': m.filepath})


@main_bp.route('/media/rename/<int:media_id>', methods=['POST'])
def rename_media(media_id):
    m = db.get_or_404(Media, media_id)
    user = sanitize_text(request.form['user'])
    if not can_modify(user, m.creator):
        flash(_('Not allowed to rename download.'), 'error')
        return redirect(url_for('main.media'))
    label = normalize_media_label(request.form.get('name', ''))
    if not label:
        flash(_('Name cannot be empty.'), 'error')
        return redirect(url_for('main.media'))
    try:
        _rename_media_file(m, label)
    except OSError:
        flash(_('Could not rename the file on disk.'), 'error')
        return redirect(url_for('main.media'))
    m.title = label
    db.session.commit()
    flash(_('Download renamed.'), 'success')
    return redirect(url_for('main.media'))


@main_bp.route('/media/<filename>')
def serve_media(filename):
    m = Media.query.filter_by(filepath=filename).order_by(Media.id.desc()).first()
    download_name = None
    if m is not None and media_label(m):
        download_name = _media_filename(m, media_label(m), os.path.splitext(filename)[1]) or None
    return send_from_directory(MEDIA_FOLDER, filename, as_attachment=True, download_name=download_name)


@main_bp.route('/media/preview/<filename>')
def preview_media(filename):
    """Serve media file for preview (inline) with security headers"""
    # Add security headers to prevent script execution
    from flask import make_response
    response = make_response(send_from_directory(MEDIA_FOLDER, filename, as_attachment=False))
    response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; media-src 'self'"
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@main_bp.route('/media/delete/<int:media_id>', methods=['POST'])
def delete_media(media_id):
    m = db.get_or_404(Media, media_id)
    user = sanitize_text(request.form['user'])
    if can_modify(user, m.creator):
        try:
            if m.filepath:
                os.remove(os.path.join(MEDIA_FOLDER, os.path.basename(m.filepath)))
        except Exception:
            pass
        db.session.delete(m)
        db.session.commit()
        flash(_('Download deleted.'), 'success')
    else:
        flash(_('Not allowed to delete download.'), 'error')
    return redirect(url_for('main.media'))


@main_bp.route('/pdfs', methods=['GET', 'POST'])
def pdfs():
    if request.method == 'POST':
        pdf_file = request.files['pdf']
        creator = sanitize_text(request.form['creator'])
        filename = pdf_file.filename
        if not filename:
            return redirect(url_for('main.pdfs'))
        # Only allow .pdf uploads
        if not filename.lower().endswith('.pdf'):
            flash(_('Only PDF files are allowed.'), 'error')
            return redirect(url_for('main.pdfs'))
        # Normalize and secure the user-provided filename to avoid traversal or odd chars
        safe_name = secure_filename(os.path.basename(filename))
        if not safe_name:
            flash(_('Invalid filename.'), 'error')
            return redirect(url_for('main.pdfs'))
        # The upload is only needed while it is being compressed, so it gets a throwaway name
        input_path = os.path.join(PDF_FOLDER, f"upload_{secrets.token_hex(8)}.pdf")
        pdf_file.save(input_path)
        # Compressing another PDF with the same name must not replace the earlier result
        compressed_path = unique_name(PDF_FOLDER, f"compressed_{safe_name}")
        output_path = os.path.join(PDF_FOLDER, compressed_path)
        try:
            try:
                gs_cmd = [
                    'gs', '-sDEVICE=pdfwrite', '-dCompatibilityLevel=1.4',
                    '-dPDFSETTINGS=/ebook', '-dNOPAUSE', '-dQUIET', '-dBATCH',
                    f'-sOutputFile={output_path}', input_path
                ]
                subprocess.run(gs_cmd, check=True)
            except Exception:
                shutil.copy(input_path, output_path)
        finally:
            try:
                os.remove(input_path)
            except OSError:
                pass
        pdf_obj = PDF(filename=safe_name, creator=creator, compressed_path=compressed_path)
        db.session.add(pdf_obj)
        db.session.commit()
        flash(_('PDF compressed.'), 'success')
        return redirect(url_for('main.pdfs'))
    pdfs = PDF.query.order_by(PDF.upload_time.desc()).all()
    config = current_app.config['HOMEHUB_CONFIG']
    return render_template('pdfs.html', pdfs=pdfs, config=config)


@main_bp.route('/pdfs/<filename>')
def serve_pdf(filename):
    row = PDF.query.filter_by(compressed_path=filename).first()
    return send_from_directory(PDF_FOLDER, filename, as_attachment=True,
                               download_name=f"compressed_{row.filename}" if row and row.filename else None)


@main_bp.route('/pdfs/preview/<filename>')
def preview_pdf(filename):
    """Serve PDF file for preview (inline) with security headers"""
    from flask import make_response
    response = make_response(send_from_directory(PDF_FOLDER, filename, as_attachment=False))
    response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'"
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@main_bp.route('/pdfs/delete/<int:pdf_id>', methods=['POST'])
def delete_pdf(pdf_id):
    p = db.get_or_404(PDF, pdf_id)
    user = sanitize_text(request.form['user'])
    if can_modify(user, p.creator):
        try:
            if p.compressed_path:
                os.remove(os.path.join(PDF_FOLDER, p.compressed_path))
        except Exception:
            pass
        # Older uploads also left the uncompressed original behind; remove it unless
        # that name is another row's compressed file
        try:
            original = secure_filename(p.filename or '')
            if original and not PDF.query.filter(PDF.compressed_path == original, PDF.id != p.id).first():
                os.remove(os.path.join(PDF_FOLDER, original))
        except Exception:
            pass
        db.session.delete(p)
        db.session.commit()
        flash(_('PDF deleted.'), 'success')
    else:
        flash(_('Not allowed to delete PDF.'), 'error')
    return redirect(url_for('main.pdfs'))
