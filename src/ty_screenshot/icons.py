"""Small vector tool icons, kept native to Qt and sharp at mixed display DPI."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF


def tool_icon(kind,color="#ededed"):
    pixmap=QPixmap(48,48)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    p=QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color),1.6,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
    if kind=="new":
        p.drawLine(12,4,12,20);p.drawLine(4,12,20,12)
    elif kind=="select":
        p.drawPolygon(QPolygonF([QPointF(5,3),QPointF(5,19),QPointF(10,15),QPointF(14,22),
                                 QPointF(17,20),QPointF(13,13),QPointF(20,12)]))
    elif kind=="arrow":
        p.drawLine(4,19,20,5);p.drawLine(11,5,20,5);p.drawLine(20,5,20,14)
    elif kind=="rectangle":
        p.drawRoundedRect(QRectF(4,5,16,14),1.5,1.5)
    elif kind=="highlighter":
        fill = QColor(color)
        fill.setAlpha(110)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(3.5,7,17,10),2,2)
        p.drawLine(7,12,17,12)
    elif kind=="step":
        p.drawEllipse(QRectF(3.5,3.5,17,17));p.drawLine(10,9,12,7);p.drawLine(12,7,12,17)
    elif kind=="blur":
        for x,y,alpha in ((5,5,255),(10,5,190),(15,5,110),(5,10,190),(10,10,110),
                           (15,10,70),(5,15,110),(10,15,70),(15,15,40)):
            p.fillRect(x,y,4,4,QColor(237,237,237,alpha))
    elif kind=="text":
        p.drawLine(5,5,19,5);p.drawLine(12,5,12,20);p.drawLine(9,20,15,20)
    elif kind=="picker":
        p.drawLine(5,19,7,13);p.drawLine(5,19,11,17)
        p.drawLine(7,13,15,5);p.drawLine(11,17,19,9)
        p.drawLine(13,4,20,11)
    elif kind=="callout":
        path=QPainterPath();path.moveTo(5,4);path.lineTo(19,4);path.quadTo(21,4,21,6)
        path.lineTo(21,15);path.quadTo(21,17,19,17);path.lineTo(11,17)
        path.lineTo(6,21);path.lineTo(6,17);path.lineTo(5,17);path.quadTo(3,17,3,15)
        path.lineTo(3,6);path.quadTo(3,4,5,4);p.drawPath(path)
    elif kind in ("undo","redo"):
        if kind=="redo":p.translate(24,0);p.scale(-1,1)
        p.drawLine(4,10,4,4);p.drawLine(4,10,10,10)
        path=QPainterPath();path.moveTo(4,10);path.cubicTo(11,0,24,10,18,18)
        p.drawPath(path)
    elif kind=="copy":
        p.drawRoundedRect(QRectF(8,8,12,13),2,2)
        path=QPainterPath();path.moveTo(5,16);path.lineTo(4,16);path.lineTo(4,4)
        path.lineTo(16,4);path.lineTo(16,5);p.drawPath(path)
    elif kind=="save":
        p.drawRoundedRect(QRectF(4,3,16,18),1.5,1.5)
        p.drawRect(QRectF(8,3,8,6));p.drawRect(QRectF(8,14,8,7))
    elif kind=="more":
        p.setBrush(QColor(color))
        for x in (5,12,19):p.drawEllipse(QPointF(x,12),1,1)
    p.end()
    return QIcon(pixmap)
