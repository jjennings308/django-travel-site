"""Upload checks shared by every app (standards-alignment S5): a size limit, and "a PDF or a picture" judged by the
file's contents, never by its name. Pictures uploaded through the media library and trip tickets have their own
checks (apps/media_app/forms.py, apps/trips/files.py); these cover the plain file fields on accounts."""

from django import forms
from django.core.files.uploadedfile import UploadedFile
from PIL import Image, UnidentifiedImageError

MB = 1024 * 1024


def is_new_upload(value) -> bool:
    """A file sent with this request (an unchanged field holds the stored file instead)."""
    return isinstance(value, UploadedFile)


def check_size(upload, max_mb: int):
    if is_new_upload(upload) and upload.size > max_mb * MB:
        raise forms.ValidationError(f"{upload.name} is over {max_mb} MB.")
    return upload


def check_pdf(upload):
    """Accept a PDF only, judged by its first bytes."""
    if not is_new_upload(upload):
        return upload
    upload.seek(0)
    head = upload.read(5)
    upload.seek(0)
    if head != b"%PDF-":
        raise forms.ValidationError(f"{upload.name}: only a PDF can be added.")
    return upload


def check_pdf_or_image(upload):
    """Accept a PDF or a picture Pillow can open (JPEG, PNG, WebP, iPhone HEIC once pillow-heif is registered)."""
    if not is_new_upload(upload):
        return upload
    upload.seek(0)
    head = upload.read(5)
    upload.seek(0)
    if head == b"%PDF-":
        return upload
    try:
        with Image.open(upload) as image:
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise forms.ValidationError(f"{upload.name}: only a PDF or a photo can be added.") from None
    finally:
        upload.seek(0)
    return upload
