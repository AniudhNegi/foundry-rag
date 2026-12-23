"""Explicit keyless Azure Speech fast-transcription adapter for bounded segments."""

import json
import re
from secrets import token_hex
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from ..extractors.audio_ingestion import MAX_AUDIO_PREVIEW_BYTES, Utterance, pcm
from ..azure_models import _NoRedirect
from .provider_retry import retry_after_seconds


class SpeechError(RuntimeError):
    def __init__(self, message, *, status=None, retry_after=0, transient=False):
        super().__init__(message)
        self.status, self.retry_after, self.transient = status, retry_after, transient


def _post(url, body, headers, timeout):
    request = Request(url, data=body, headers=headers, method='POST')
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            payload = response.read(512 * 1024 + 1)
        if len(payload) > 512 * 1024:
            raise ValueError
        return json.loads(payload)
    except HTTPError as error:
        delay = retry_after_seconds(error.headers)
        error.close()
        raise SpeechError(f'Speech returned HTTP {error.code}', status=error.code, retry_after=delay) from None
    except (URLError, TimeoutError, OSError):
        raise SpeechError('Speech transcription request could not complete', transient=True) from None
    except (ValueError, RecursionError):
        raise SpeechError('Speech returned an invalid transcription envelope') from None


class AzureSpeech:
    """Caller must supply an authorized pinned segment and an Entra-scoped token provider."""

    def __init__(self, endpoint, get_token, *, locale='en-US', timeout=25, post=_post):
        if (not isinstance(endpoint, str)
                or not re.fullmatch(r'https://[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.cognitiveservices\.azure\.com/?', endpoint)
                or not isinstance(locale, str) or not re.fullmatch(r'[a-z]{2,3}-[A-Z]{2}', locale)
                or type(timeout) is not int or not 1 <= timeout <= 60):
            raise ValueError('invalid fixed Speech configuration')
        self.url = endpoint.rstrip('/') + '/speechtotext/transcriptions:transcribe?api-version=2025-10-15'
        self.get_token, self.locale, self.timeout, self.post = get_token, locale, timeout, post

    def transcribe(self, clip):
        pcm(clip, limit=MAX_AUDIO_PREVIEW_BYTES)
        try:
            token = self.get_token()
        except Exception:
            raise SpeechError('Could not acquire a Speech Entra token') from None
        if not isinstance(token, str) or not token or not token.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in token):
            raise SpeechError('Speech Entra token is missing or invalid')
        boundary = 'foundry-' + token_hex(16)
        sep = ('--' + boundary + '\r\n').encode()
        definition = json.dumps({'locales': [self.locale]}, separators=(',', ':')).encode()
        body = (sep + b'Content-Disposition: form-data; name="definition"\r\n\r\n' + definition +
                b'\r\n' + sep + b'Content-Disposition: form-data; name="audio"; filename="segment.wav"\r\n'
                b'Content-Type: audio/wav\r\n\r\n' + clip + b'\r\n' +
                ('--' + boundary + '--\r\n').encode())
        payload = self.post(self.url, body, {'Authorization': 'Bearer ' + token,
                                           'Content-Type': 'multipart/form-data; boundary=' + boundary},
                            self.timeout)
        try:
            phrases = payload['phrases']
            if not isinstance(phrases, list) or len(phrases) > 64:
                raise ValueError
            return tuple(Utterance(p['offsetMilliseconds'], p['durationMilliseconds'], p['text']) for p in phrases)
        except (TypeError, KeyError, ValueError, RecursionError):
            raise SpeechError('Speech returned invalid phrase timestamps') from None
