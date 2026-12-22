"""Default-off private Blob profile; reject formats until their hosted path exists."""
import re

from .contracts import Modality

DEFAULT = frozenset({"pdf"})
TEXT_MAX = 2 * 1024 * 1024
AUDIO_MAX = 20 * 1024 * 1024
TEXT = frozenset({"pdf", "txt"})
AUDIO = TEXT | {"wav"}
IMAGE = AUDIO | {"png"}
IMAGE_MAX = 4 * 1024 * 1024
VIDEO = IMAGE | {"mp4"}
VIDEO_MAX = 64 * 1024 * 1024
_FORMATS = {"pdf": (Modality.PDF, "application/pdf", 12 * 1024 * 1024),
            "txt": (Modality.TEXT, "text/plain", TEXT_MAX),
            "wav": (Modality.AUDIO, "audio/wav", AUDIO_MAX),
            "png": (Modality.IMAGE, "image/png", IMAGE_MAX),
            "mp4": (Modality.VIDEO, "video/mp4", VIDEO_MAX)}


def admitted(settings):
    value = settings.get("FOUNDRY_T41_PRIVATE_BLOB_FORMATS", "pdf")
    if value not in ("pdf", "pdf,txt", "pdf,txt,wav", "pdf,txt,wav,png", "pdf,txt,wav,png,mp4"):
        raise ValueError("unsupported private Blob format configuration")
    return frozenset(value.split(","))


def speech_configuration(settings):
    """An audio worker must have an explicitly pinned, keyless Speech endpoint."""
    if "wav" not in admitted(settings):
        return None
    endpoint = settings.get("FOUNDRY_SPEECH_ENDPOINT", "")
    version = settings.get("FOUNDRY_SPEECH_PROVIDER_VERSION", "")
    locale = settings.get("FOUNDRY_SPEECH_LOCALE", "en-US")
    if (not isinstance(endpoint, str) or not re.fullmatch(r"https://[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.cognitiveservices\.azure\.com/?", endpoint)
            or not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", version)
            or not isinstance(locale, str) or not re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}", locale)):
        raise ValueError("audio requires pinned Speech endpoint, provider version and locale")
    return endpoint, version, locale


def image_configuration(settings):
    if "png" not in admitted(settings):
        return None
    endpoint = settings.get("FOUNDRY_OCR_ENDPOINT", "")
    deployment = settings.get("FOUNDRY_VISION_DEPLOYMENT", "")
    version = settings.get("FOUNDRY_VISION_PROVIDER_VERSION", "")
    if (not isinstance(endpoint, str) or not re.fullmatch(r"https://[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.cognitiveservices\.azure\.com/?", endpoint)
            or not isinstance(deployment, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", deployment)
            or not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", version)):
        raise ValueError("image requires pinned OCR endpoint and vision deployment/version")
    return endpoint, deployment, version


def video_configuration(settings):
    if "mp4" not in admitted(settings):
        return None
    from .azure_video_indexer import _RESOURCE, _GUID
    resource = settings.get("FOUNDRY_VIDEO_INDEXER_RESOURCE_ID", "")
    account = settings.get("FOUNDRY_VIDEO_INDEXER_ACCOUNT_ID", "")
    location = settings.get("FOUNDRY_VIDEO_INDEXER_LOCATION", "")
    version = settings.get("FOUNDRY_VIDEO_INDEXER_PROVIDER_VERSION", "")
    if (not isinstance(resource, str) or not _RESOURCE.fullmatch(resource)
            or not isinstance(account, str) or not _GUID.fullmatch(account)
            or not isinstance(location, str) or not re.fullmatch(r"[a-z0-9]{3,24}", location)
            or not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", version)):
        raise ValueError("video requires exact reviewed Video Indexer resource, account, region and provider version")
    return resource, account, location, version


def check_formats(formats):
    if not isinstance(formats, frozenset) or formats not in (DEFAULT, TEXT, AUDIO, IMAGE, VIDEO):
        raise ValueError("unsupported private Blob format set")
    return formats


def from_name(name, formats=DEFAULT, *, prefix=None):
    check_formats(formats)
    root = r"(?:[A-Za-z0-9_-]+/)+" if prefix is None else re.escape(prefix)
    match = re.fullmatch(root + r"[a-f0-9]{32}\.([a-z0-9]+)", name) if isinstance(name, str) else None
    return _FORMATS[match[1]][0] if match and match[1] in formats else None


def from_media_type(media_type, formats=DEFAULT):
    check_formats(formats)
    for extension in formats:
        _, mime, limit = _FORMATS[extension]
        if mime == media_type:
            return extension, limit
    return None


def text_lines(raw):
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= TEXT_MAX:
        raise ValueError("invalid bounded text")
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeError:
        raise ValueError("invalid UTF-8 text") from None
    if not text.strip() or any(ord(ch) < 32 and ch not in "\r\n\t" for ch in text):
        raise ValueError("invalid text controls or empty text")
    # A physical line uses only CRLF, LF or CR; Unicode separators are not offsets.
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def validate_body(extension, raw):
    if extension == "pdf":
        if not isinstance(raw, bytes) or not raw.startswith(b"%PDF-"):
            raise ValueError("not a PDF")
    elif extension == "txt":
        text_lines(raw)
    elif extension == "wav":
        from .audio_ingestion import pcm
        pcm(raw)
    elif extension == "png":
        from .image_ingestion import png_dimensions
        if len(raw) > IMAGE_MAX:
            raise ValueError("image exceeds vision budget")
        png_dimensions(raw)
    elif extension == "mp4":
        if not 12 <= len(raw) <= VIDEO_MAX or raw[4:8] != b"ftyp":
            raise ValueError("expected bounded MP4")
    else:
        raise ValueError("unadmitted private upload")
