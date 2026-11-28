"""File storage for uploads.

Backends
--------
* Local folders (default): public images in static/uploads, proof documents in instance/private_uploads.
* S3-compatible bucket (AWS S3, Cloudflare R2, DigitalOcean Spaces, MinIO) when STORAGE_BUCKET is set.
  Heroku/Render disks are wiped on every deploy, so production should use a bucket.

Environment for the bucket backend:
  STORAGE_BUCKET, STORAGE_ENDPOINT_URL (R2/Spaces/MinIO only), STORAGE_REGION,
  AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY

Files are always served through the app (/media/<name> for public, /uploads/proof/<name> after an
authorisation check), so the bucket itself can and should stay private.
"""
import mimetypes
import os
import secrets

from flask import abort, current_app, redirect, send_from_directory
from werkzeug.utils import secure_filename

_FILE_SIGNATURES = {
    'png': (b'\x89PNG\r\n\x1a\n',),
    'jpg': (b'\xff\xd8\xff',),
    'jpeg': (b'\xff\xd8\xff',),
    'pdf': (b'%PDF',),
}
_client_cache = {}


def _bucket():
    return os.environ.get('STORAGE_BUCKET') or None


def _s3():
    if 's3' not in _client_cache:
        import boto3  # imported lazily so local development doesn't need it
        _client_cache['s3'] = boto3.client(
            's3',
            endpoint_url=os.environ.get('STORAGE_ENDPOINT_URL') or None,
            region_name=os.environ.get('STORAGE_REGION') or None,
        )
    return _client_cache['s3']


def _key(filename, private):
    return f"{'private' if private else 'public'}/{filename}"


def _folder(private):
    cfg = current_app.config
    return cfg['PRIVATE_UPLOAD_FOLDER'] if private else cfg['PUBLIC_UPLOAD_FOLDER']


def ensure_local_folders(app):
    for key in ('PUBLIC_UPLOAD_FOLDER', 'PRIVATE_UPLOAD_FOLDER'):
        os.makedirs(app.config[key], exist_ok=True)


def save_upload(file_storage, prefix, allowed_exts, private=False):
    """Validate extension + magic bytes, store under a random name, return the stored filename.

    Raises ValueError with a user-facing message on invalid input.
    """
    original = file_storage.filename or ''
    ext = original.rsplit('.', 1)[-1].lower() if '.' in original else ''
    if ext not in allowed_exts:
        raise ValueError(f"This type of file is not accepted. Kindly upload one of these: {', '.join(sorted(e.upper() for e in allowed_exts))}.")
    head = file_storage.stream.read(8)
    file_storage.stream.seek(0)
    if not any(head.startswith(sig) for sig in _FILE_SIGNATURES.get(ext, ())):
        raise ValueError("This file does not match its type. Kindly upload the original file.")

    filename = secure_filename(f"{prefix}_{secrets.token_hex(12)}.{ext}")
    content_type = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
    if _bucket():
        _s3().upload_fileobj(file_storage.stream, _bucket(), _key(filename, private),
                             ExtraArgs={'ContentType': content_type})
    else:
        file_storage.save(os.path.join(_folder(private), filename))
    return filename


def remove_upload(filename):
    """Best-effort deletion of a stored upload (bucket and any legacy local copy)."""
    if not filename:
        return
    safe = os.path.basename(filename)
    if _bucket():
        for private in (True, False):
            try:
                _s3().delete_object(Bucket=_bucket(), Key=_key(safe, private))
            except Exception as exc:  # pragma: no cover
                current_app.logger.warning(f"Could not delete {safe} from bucket: {exc}")
    for private in (True, False):
        path = os.path.join(_folder(private), safe)
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


def serve_upload(filename, private):
    """Response for a stored file: a short-lived signed bucket URL, or the local file."""
    safe = os.path.basename(filename or '')
    if not safe:
        abort(404)
    if _bucket():
        try:
            _s3().head_object(Bucket=_bucket(), Key=_key(safe, private))
            url = _s3().generate_presigned_url('get_object', Params={'Bucket': _bucket(), 'Key': _key(safe, private)},
                                               ExpiresIn=300 if private else 3600)
            return redirect(url)
        except Exception:
            pass  # fall back to a legacy local copy below
    # Local storage; proof documents may also exist in the legacy public folder from older versions.
    folders = [_folder(private)] + ([_folder(False)] if private else [])
    for folder in folders:
        if os.path.isfile(os.path.join(folder, safe)):
            return send_from_directory(folder, safe)
    abort(404)
