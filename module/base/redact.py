"""
The player's UID never reaches a log: the game writes 「48ms UID:<number>」 at the bottom left of every page, an OCR of
that corner would copy it into the log file, the log panel and the error zip, all of which players post in issues.

install() wraps the one method every log line passes, so the file, the console and the GUI get the same text; the
error zip takes its log from the file.

The same for the phone number of the account, the login SDK shows it as 123****4567 when the game starts.
"""
import re
from functools import wraps

from alasio.logger.logger import AlasioLogger

# The label as OCR reads it (I as l, 1 or |, no blank before it: 「48msUID:」), then the number, blanks inside allowed.
# Not the end of GUID / UUID
UID_PATTERN = re.compile(r'(?<![GgUu])([Uu][Ii1l|][Dd][^\w\n]{0,6})\d(?: ?\d){5,}')
UID_MASK = r'\1***'
PHONE_PATTERN = re.compile(r'(?<!\d)\d{2,4}\*{3,}\d{2,4}(?!\d)')


def redact(text):
    """
    Args:
        text (str):

    Returns:
        str: text without the number of a UID, the label stays, and without a phone number
    """
    return PHONE_PATTERN.sub('***', UID_PATTERN.sub(UID_MASK, text))


def install():
    """
    Redact every line of the logger, once per process
    """
    emit = AlasioLogger._emit
    if getattr(emit, 'apc_redact', False):
        return

    @wraps(emit)
    def _emit(self, text_rich, text_plain, backend_event):
        event = {k: redact(v) if isinstance(v, str) else v for k, v in backend_event.items()}
        return emit(self, redact(text_rich), redact(text_plain), event)

    _emit.apc_redact = True
    AlasioLogger._emit = _emit
