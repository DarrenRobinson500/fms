"""Pictures in a document's text (models.Picture), from blue's apps.library.pictures without its Word import.

A picture is part of the version like its words: the text holds it as a line of Markdown,

    ![what it shows](/api/docs/pictures/<key>/)

so adding, replacing or removing one is a change to the text, saved and published with it. A stored picture
never changes (a different picture is a new one), so each version keeps showing the pictures it had.

The address isn't a public one: the page fetches it with the reader's sign-in (frontend/docscore
src/lib/pictures.jsx), and anyone who may read documents may see it, as they may read every version.

What's kept: PNG, JPEG, GIF and WebP as they are; other pictures Pillow reads (BMP, TIFF) as PNG. A Windows
drawing (.emf/.wmf) can't be shown in a browser, so it is refused.
"""
import hashlib
import io
import re

MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 50_000_000
WEB_FORMATS = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'GIF': 'image/gif', 'WEBP': 'image/webp'}
DRAWINGS = ('emf', 'wmf', 'emz', 'wmz')


class NotAPicture(ValueError):
    """A file that can't be a picture in a document, with why, in words."""


def web_image(data, name=''):
    """(bytes, content_type, width, height): the picture as a browser shows it."""
    from PIL import Image
    if len(data) > MAX_BYTES:
        raise NotAPicture(f'The picture is too large ({len(data) // (1024 * 1024)} MB; at most '
                          f'{MAX_BYTES // (1024 * 1024)} MB).')
    if name.lower().rsplit('.', 1)[-1] in DRAWINGS:
        raise NotAPicture(f"{name} is a Windows drawing (.emf/.wmf), which can't be shown in a browser.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt, (width, height) = im.format, im.size
            if fmt in ('WMF', 'EMF'):
                raise NotAPicture(f'{name or "The picture"} is a Windows drawing (.emf/.wmf), which can\'t be '
                                  f'shown in a browser.')
            if width * height > MAX_PIXELS:
                raise NotAPicture(f'The picture is too large ({width} x {height} pixels).')
            im.verify()
    except NotAPicture:
        raise
    except Exception as exc:
        raise NotAPicture(f"{name or 'The file'} isn't a picture that can be shown (PNG, JPEG, GIF or "
                          f"WebP).") from exc
    if fmt in WEB_FORMATS:
        return data, WEB_FORMATS[fmt], width, height
    with Image.open(io.BytesIO(data)) as im:
        out = io.BytesIO()
        im.convert('RGBA' if 'A' in im.getbands() else 'RGB').save(out, 'PNG')
    return out.getvalue(), 'image/png', width, height


def save_picture(document, data, name='', user=None):
    """The document's picture of these bytes: stored now, or the one already stored (the same picture added
    twice is kept once)."""
    from .models import Picture
    data, content_type, width, height = web_image(data, name)
    digest = hashlib.sha256(data).hexdigest()
    if existing := Picture.objects.filter(document=document, sha256=digest).first():
        return existing
    return Picture.objects.create(document=document, data=data, content_type=content_type, name=(name or '')[:255],
                                  sha256=digest, width=width, height=height, uploaded_by=user)


def picture_markdown(picture, alt=''):
    alt = re.sub(r'\s+', ' ', alt or '').strip()
    alt = re.sub(r'([\\\[\]])', r'\\\1', alt)
    return f'![{alt}]({picture.url})'
