"""Qt-side pieces of the picture migration (the storage layer itself has no Qt)."""
from __future__ import annotations

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QImage


def qt_can_decode(data: bytes) -> bool:
    """True if Qt decodes ``data`` to a non-empty image: the "verify by decoding"
    step. Anything else (corrupt, or a format this build cannot read, such as
    SVG) is left inline by the migration."""
    image = QImage.fromData(QByteArray(data))
    return not image.isNull() and image.width() > 0 and image.height() > 0
