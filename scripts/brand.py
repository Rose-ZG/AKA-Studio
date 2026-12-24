"""Compile the Studio vector mark to the desktop and browser icons."""
from pathlib import Path
from struct import pack
from PySide6.QtCore import Qt, QBuffer, QIODevice
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

root = Path(__file__).resolve().parents[1]
renderer = QSvgRenderer(str(root/'logo.svg'))
if not renderer.isValid():
    raise ValueError('Invalid logo.svg')
sizes = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
directory = bytearray(pack('<HHH', 0, 1, len(sizes)))
payload = bytearray()
for size in (*sizes, 512):
    image = QImage(size*4, size*4, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    image = image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    if size == 512:
        if not image.save(str(root/'logo.png')):
            raise OSError('Unable to save logo.png')
        continue
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    if not image.save(buffer, 'PNG'):
        raise OSError('Unable to encode icon')
    png = bytes(buffer.data())
    directory.extend(pack('<BBBBHHII', size%256, size%256, 0, 0, 1, 32,
                          len(png), 6+16*len(sizes)+len(payload)))
    payload.extend(png)
(root/'logo.ico').write_bytes(directory+payload)
