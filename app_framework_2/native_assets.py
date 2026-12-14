"""Deterministic bitmap mapping and WebP encoding for native UI design inputs."""

import base64
import binascii
import hashlib
import io
import re
import shutil
from pathlib import Path
from urllib.parse import unquote

BITMAP_PIPELINE_VERSION = 'native-webp-v2-embedded-bitmaps'
BITMAP_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp'}
_EMBEDDED_BITMAP = re.compile(r'data:image/(png|jpeg|webp);base64,', re.I)


def decode_embedded_bitmap(uri, source):
    header = _EMBEDDED_BITMAP.match(uri)
    if not header:
        return None
    try:
        return base64.b64decode(''.join(unquote(uri[header.end():]).split()), validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError(f'Invalid embedded bitmap base64 in {source}') from error


def embedded_bitmap_resource(uri, source):
    data = decode_embedded_bitmap(uri, source)
    if data is None:
        return None
    if not data:
        raise ValueError(f'Empty embedded bitmap in {source}')
    digest = hashlib.sha256(data).hexdigest()
    suffix = _EMBEDDED_BITMAP.match(uri)[1].lower()
    name = f'embedded/{digest}.{suffix}'
    return {'name': name, 'path': str(source), 'digest': digest, 'asset': True,
            'inlineData': uri, **bitmap_resource_metadata(name, name)}


def replace_inline_bitmap_urls(content, resources):
    for resource in resources:
        if 'inlineData' in resource:
            content = content.replace(resource['inlineData'], resource['name'])
    return content


def bitmap_resource_metadata(source, relative_name):
    if Path(source).suffix.lower() not in BITMAP_SUFFIXES:
        return {}
    stem = re.sub(r'[^a-z0-9_]+', '_', Path(relative_name).stem.lower()).strip('_')[:48] or 'image'
    digest = hashlib.sha256(relative_name.encode('utf-8')).hexdigest()[:12]
    name = f'design_{stem}_{digest}'
    return {'nativeBitmap': True, 'outputFormat': 'webp', 'androidResourceName': name,
            'androidResource': f'R.drawable.{name}', 'androidXmlResource': f'@drawable/{name}',
            'androidResourcePath': f'app/src/main/res/drawable-nodpi/{name}.webp',
            'assetKey': f'assets/design/{name}.webp',
            'encodingPolicy': 'PNG lossless; JPEG quality 85 (or lossless if smaller); WebP passthrough; no resizing'}


def _pillow():
    try:
        from PIL import Image, ImageOps, features
    except ImportError as error:
        raise RuntimeError('Native bitmap conversion requires Pillow: install requirements-bitmap.txt') from error
    if not features.check('webp'):
        raise RuntimeError('Pillow was built without WebP support; install a Pillow wheel with libwebp')
    return Image, ImageOps


def write_native_bitmap(resource, destination):
    """Preserve source files, alpha and dimensions; report actual size changes."""
    Image, ImageOps = _pillow()
    source, destination = Path(resource['path']), Path(destination)
    embedded = decode_embedded_bitmap(resource['inlineData'], source) if 'inlineData' in resource else None
    original_bytes = len(embedded) if embedded is not None else source.stat().st_size
    try:
        with Image.open(io.BytesIO(embedded) if embedded is not None else source) as image:
            image.load()
            original_format = image.format
            if original_format not in {'PNG', 'JPEG', 'WEBP'}:
                raise ValueError(f'Unexpected bitmap format {original_format}: {source}')
            frames = getattr(image, 'n_frames', 1)
            width, height = image.size
            if original_format == 'WEBP':
                encoded = None  # Preserve original WebP bytes, including animation and metadata.
                encoding = 'passthrough'
            else:
                if frames != 1:
                    raise ValueError(f'Animated PNG requires an explicit native animation contract: {source}')
                normalized = ImageOps.exif_transpose(image)
                normalized = normalized.convert('RGBA' if 'A' in normalized.getbands() or 'transparency' in normalized.info else 'RGB')
                width, height = normalized.size
                lossless = io.BytesIO()
                normalized.save(lossless, format='WEBP', lossless=True, method=6, exact=True)
                encoded, encoding = lossless.getvalue(), 'lossless'
                if original_format == 'JPEG':
                    lossy = io.BytesIO()
                    normalized.save(lossy, format='WEBP', quality=85, method=6)
                    if len(lossy.getvalue()) < len(encoded):
                        encoded, encoding = lossy.getvalue(), 'quality-85'
    except (OSError, SyntaxError) as error:
        raise ValueError(f'Cannot decode native bitmap: {source}') from error
    destination.parent.mkdir(parents=True, exist_ok=True)
    if encoded is None and embedded is None:
        shutil.copy2(source, destination)
    else:
        destination.write_bytes(embedded if encoded is None else encoded)
    return {'source': resource['name'], 'output': resource['assetKey'] if '/assets/design/' in destination.as_posix()
            else resource['androidResourcePath'], 'encoding': encoding, 'width': width, 'height': height,
            'frames': frames, 'sourceBytes': original_bytes, 'outputBytes': destination.stat().st_size,
            'sizeReduced': destination.stat().st_size < original_bytes,
            'androidResource': resource['androidResource'], 'assetKey': resource['assetKey']}


def validate_bitmap_references(resources, files, platform):
    """Reject generated code that omits the declared native bitmap mapping."""
    # Check implementation sources, not diagnostic JSON that may merely list the mappings.
    extensions = {'.dart'} if platform == 'flutter' else {'.kt', '.java', '.xml'}
    content = '\n'.join(str(f.get('content', '')) for f in files if Path(f.get('path', '')).suffix in extensions)
    missing = []
    for resource in resources:
        if not resource.get('nativeBitmap'):
            continue
        if platform == 'flutter':
            found = resource['assetKey'] in content
        else:
            name = re.escape(resource['androidResourceName'])
            found = re.search(rf'(?:R\.drawable\.{name}\b|@drawable/{name}\b)', content)
        if not found:
            missing.append(resource['assetKey'] if platform == 'flutter' else resource['androidResource'])
    if missing:
        raise ValueError(f'Generated UI omits native bitmap resource references: {missing}; use the supplied localResources mapping')
