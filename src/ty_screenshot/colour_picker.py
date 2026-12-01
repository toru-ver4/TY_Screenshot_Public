"""Eight-colour picker with sRGB fine adjustment and an actual HDR preview."""
import colorsys
from math import sqrt
import numpy as np
from PySide6.QtCore import Qt, Signal, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QLinearGradient, QPen
from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QPushButton,
    QLineEdit, QSlider, QGridLayout, QVBoxLayout, QHBoxLayout)

from .palette import PALETTE, ColourChoice


def hex_colour(codes):
    return "#"+"".join(f"{int(round(v)):02X}" for v in np.clip(codes,0,255))


class SaturationValue(QWidget):
    edited = Signal(float,float)
    editing_started = Signal()
    editing_finished = Signal()

    def __init__(self):
        super().__init__()
        self.hue, self.saturation, self.value = 0., 1., 1.
        self.setMinimumSize(160,130)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("基準色の彩度と明度")

    def paintEvent(self,event):
        p=QPainter(self)
        rect=QRectF(self.rect()).adjusted(1,1,-1,-1)
        hue=QColor.fromHsvF(self.hue,1,1)
        first=QLinearGradient(rect.topLeft(),rect.topRight())
        first.setColorAt(0,QColor("white")); first.setColorAt(1,hue)
        p.fillRect(rect,first)
        second=QLinearGradient(rect.topLeft(),rect.bottomLeft())
        second.setColorAt(0,QColor(0,0,0,0)); second.setColorAt(1,QColor("black"))
        p.fillRect(rect,second)
        center=QPointF(rect.left()+self.saturation*rect.width(),rect.top()+(1-self.value)*rect.height())
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("black"),3)); p.drawEllipse(center,6,6)
        p.setPen(QPen(QColor("white"),1.5)); p.drawEllipse(center,6,6)

    def choose(self,event):
        self.saturation=float(np.clip((event.position().x()-1)/max(1,self.width()-2),0,1))
        self.value=float(np.clip(1-(event.position().y()-1)/max(1,self.height()-2),0,1))
        self.edited.emit(self.saturation,self.value)
        self.update()

    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            self.editing_started.emit()
            self.choose(event)

    def mouseMoveEvent(self,event):
        if event.buttons() & Qt.MouseButton.LeftButton:self.choose(event)

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            self.choose(event)
            self.editing_finished.emit()


class ColourPreview(QWidget):
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.presenter=None
        self.rgb=np.zeros(3,np.float32)
        self.native=QApplication.platformName()!="offscreen"
        if self.native:
            for flag in (Qt.WidgetAttribute.WA_NativeWindow,Qt.WidgetAttribute.WA_PaintOnScreen,
                         Qt.WidgetAttribute.WA_NoSystemBackground):self.setAttribute(flag)
        self.setMinimumHeight(68)
        self.setAccessibleName("選択色のHDR対応プレビュー")

    def paintEngine(self):
        return None if self.native else super().paintEngine()

    def set_colour(self,model):
        self.rgb=np.asarray(model.scrgb,np.float32)
        self.update()

    def paintEvent(self,event):
        if not self.native:
            p=QPainter(self); p.fillRect(self.rect(),QColor("#808080")); return
        try:
            from .windows.d3d import Presenter
            ratio=self.devicePixelRatioF()
            w,h=max(1,round(self.width()*ratio)),max(1,round(self.height()*ratio))
            if self.presenter is None:self.presenter=Presenter(int(self.winId()),w,h)
            self.presenter.present(np.broadcast_to(self.rgb,(h,w,3)).copy())
        except Exception as error:
            self.failed.emit(str(error))

    def shutdown(self):
        if self.presenter:self.presenter.close(); self.presenter=None


class ColourPanel(QWidget):
    colour_changed = Signal(object)
    editing_started = Signal()
    editing_finished = Signal()

    def __init__(self,initial,mode,white_nits,parent=None):
        super().__init__(parent)
        self.setObjectName("colourPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.model=ColourChoice(initial,mode,white_nits)
        self._syncing=False
        self._context=None
        self.preview_error=False
        column=QVBoxLayout(self); column.setContentsMargins(8,8,8,8);column.setSpacing(8)
        column.addWidget(QLabel("パレット"))
        grid=QGridLayout();grid.setSpacing(8)
        self.palette_buttons=[]
        for index,(name,rgb) in enumerate(PALETTE):
            button=QPushButton()
            code=hex_colour(rgb)
            button.setMinimumSize(36,28)
            button.setStyleSheet(f"background:{code};border:1px solid #666666;border-radius:4px;")
            button.setAccessibleName(f"{name} {code}")
            button.setToolTip(f"{name}  {code}")
            button.clicked.connect(lambda checked=False,rgb=rgb:self.set_srgb(rgb))
            grid.addWidget(button,index//4,index%4)
            self.palette_buttons.append(button)
        column.addLayout(grid)
        column.addWidget(QLabel("基準色を微調整（sRGB）"))
        self.square=SaturationValue();column.addWidget(self.square)
        self.square.edited.connect(self.square_edited)
        self.square.editing_started.connect(self.editing_started.emit)
        self.square.editing_finished.connect(self.editing_finished.emit)
        hue_row=QHBoxLayout();hue_row.addWidget(QLabel("色相"))
        self.hue_slider=QSlider(Qt.Orientation.Horizontal)
        self.hue_slider.setRange(0,3599);self.hue_slider.setAccessibleName("基準色の色相")
        self.hue_slider.setStyleSheet("QSlider::groove:horizontal {height:10px;background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 red,stop:0.167 yellow,stop:0.333 lime,stop:0.5 cyan,stop:0.667 blue,stop:0.833 magenta,stop:1 red);} QSlider::sub-page:horizontal {background:transparent;}")
        self.hue_slider.valueChanged.connect(self.hue_edited)
        self.hue_slider.sliderPressed.connect(self.editing_started.emit)
        self.hue_slider.sliderReleased.connect(self.editing_finished.emit)
        hue_row.addWidget(self.hue_slider);column.addLayout(hue_row)
        hex_row=QHBoxLayout();hex_row.addWidget(QLabel("Hex"))
        self.hex_edit=QLineEdit();self.hex_edit.setMaxLength(7)
        self.hex_edit.setAccessibleName("基準色のsRGB Hex")
        self.hex_edit.editingFinished.connect(self.hex_edited)
        hex_row.addWidget(self.hex_edit);column.addLayout(hex_row)
        brightness_row=QHBoxLayout();brightness_row.addWidget(QLabel("白換算の輝度"))
        self.level_label=QLabel();brightness_row.addStretch();brightness_row.addWidget(self.level_label)
        self.level_label.setToolTip("線形RGBの最大成分をR・G・Bすべてに設定した白の輝度です。HDRではPQ復号後のBT.2020 RGBを使います。")
        column.addLayout(brightness_row)
        self.brightness_slider=QSlider(Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(0,10000)
        self.brightness_slider.setAccessibleName("白換算の輝度")
        self.brightness_slider.valueChanged.connect(self.brightness_edited)
        self.brightness_slider.sliderPressed.connect(self.editing_started.emit)
        self.brightness_slider.sliderReleased.connect(self.editing_finished.emit)
        column.addWidget(self.brightness_slider)
        reset=QPushButton("基準色の明るさに戻す")
        reset.clicked.connect(lambda:self.set_brightness(self.model.base_white_equivalent))
        column.addWidget(reset)
        self.preview=ColourPreview();column.addWidget(self.preview)
        self.note=QLabel();self.note.setWordWrap(True);column.addWidget(self.note)
        self.note.setText("xy 色度を保ったまま輝度を調整します。")
        self.preview.failed.connect(self.preview_failed)
        self.sync_base();self.sync_result()

    def bind_colour(self,initial,mode,white_nits,context=None):
        # Keep the base RGB ratios through live refreshes, including at black.
        if (tuple(initial)==self.model.codes and self.model.mode==mode and
                self.model.white_nits==white_nits and self._context==context):
            return
        self._context=context
        self.model=ColourChoice(initial,mode,white_nits)
        self.sync_base();self.sync_result()

    def sync_base(self):
        h,s,v=colorsys.rgb_to_hsv(*(self.model.base_codes/255))
        self._syncing=True
        self.square.hue,self.square.saturation,self.square.value=h,s,v
        self.square.update();self.hue_slider.setValue(round(h*3599))
        self.hex_edit.setText(hex_colour(self.model.base_codes))
        self._syncing=False

    def sync_result(self):
        nits = self.model.white_equivalent_luminance
        # Give lower luminance values more slider travel.
        position = sqrt(nits / self.model.limit)
        self._syncing=True
        self.brightness_slider.setValue(round(position*10000))
        self._syncing=False
        self.level_label.setText(f"{nits:,.2f} nits")
        self.preview.set_colour(self.model)

    def set_srgb(self,rgb):
        self.model.set_srgb(rgb);self.sync_base();self.sync_result()
        self.colour_changed.emit(self.model.codes)

    def square_edited(self,s,v):
        self.set_srgb(np.array(colorsys.hsv_to_rgb(self.square.hue,s,v))*255)

    def hue_edited(self,value):
        if self._syncing:return
        self.set_srgb(np.array(colorsys.hsv_to_rgb(value/3599,self.square.saturation,self.square.value))*255)

    def hex_edited(self):
        if not self.hex_edit.isModified():
            return
        text=self.hex_edit.text().lstrip("#")
        if len(text)==6:
            try:
                self.set_srgb(tuple(int(text[i:i+2],16) for i in (0,2,4)));return
            except ValueError:pass
        self.hex_edit.setText(hex_colour(self.model.base_codes))

    def brightness_edited(self,value):
        if self._syncing:return
        position = value / 10000
        self.set_brightness(position**2 * self.model.limit)

    def set_brightness(self, nits):
        self.model.set_white_equivalent_luminance(nits)
        self.sync_result()
        self.colour_changed.emit(self.model.codes)

    def preview_failed(self,message):
        self.note.setText(f"色プレビューを表示できません：{message}")
        self.preview_error=True
        self.setEnabled(False)

    def shutdown(self):
        self.preview.shutdown()

    def hideEvent(self,event):
        self.editing_finished.emit()
        self.shutdown()
        self.preview_error=False
        self.note.setText("xy 色度を保ったまま輝度を調整します。")
        self.setEnabled(True)
        super().hideEvent(event)

    @property
    def selected_colour(self):
        return self.model.codes
