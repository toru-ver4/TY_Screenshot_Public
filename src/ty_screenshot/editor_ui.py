"""Compact, neutral Windows capture toolbar with an uncluttered image workspace."""
from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel,
    QAbstractButton, QMenu, QPushButton, QToolButton, QToolTip, QVBoxLayout, QWidget,
    QScrollArea, QSplitter, QSizePolicy, QListView, QListWidget, QAbstractItemView)

from .color import Mode
from .icons import tool_icon
from .colour_picker import ColourPanel
from .theme import ACCENT, ACCENT_HOVER

DRAW_TOOLS = (
    ("select", "選択・移動", "V"), ("arrow", "矢印", "A"), ("rectangle", "矩形", "R"),
    ("highlighter", "蛍光ペン", "F"), ("step", "番号スタンプ", "N"), ("blur", "ぼかし", "B"),
    ("text", "テキスト", "T"), ("callout", "吹き出し", "C"),
)
TOOL_LABELS = {kind: label for kind, label, _ in DRAW_TOOLS}

STYLE="""
QWidget { background:#202020; color:#f0f0f0; font-family:'Yu Gothic UI'; font-size:13px; }
QMainWindow { background:#2c2c2c; }
QFrame#toolbar { background:#202020; border-bottom:1px solid #363636; }
QFrame#properties { background:#252525; border-left:1px solid #363636; }
QWidget#inspectorContent,QFrame#inspectorHeader,QFrame#inspectorSection { background:#252525; }
QFrame#inspectorHeader,QFrame#inspectorSection { border-bottom:1px solid #363636; }
QLabel { background:transparent; }
QLabel#inspectorTitle { font-size:16px; font-weight:600; }
QLabel#sectionTitle { color:#dedede; font-weight:600; }
QWidget#parameterControl,QSlider { background:transparent; }
QFrame#colourSection { background:#303030; border:1px solid #454545; border-radius:5px; }
QWidget#colourPanel,QToolButton#colourControl { background:transparent; }
QToolButton#colourControl { border:1px solid transparent; border-radius:4px; text-align:left; padding:5px 8px; }
QToolButton#colourControl:hover { background:#3b3b3b; }
QToolButton#colourControl:focus { border-color:@accent; }
QToolButton#recentToggle { background:#303030; border:1px solid #454545; border-radius:5px; padding:4px 10px; }
QToolButton#recentToggle:hover { background:#3b3b3b; }
QToolButton#recentToggle:pressed,QToolButton#recentToggle:checked { background:#414141; }
QToolButton#recentToggle:focus { border-color:@accent; }
QSplitter::handle { background:#363636; }
QScrollArea { border:0; background:#252525; }
QLabel#empty { background:#2c2c2c; color:#f0f0f0; font-size:15px; }
QLabel#muted { color:#b5b5b5; background:transparent; }
QPushButton,QToolButton { background:transparent; border:1px solid transparent; border-radius:5px; padding:5px 9px; }
QToolButton { padding:4px; }
QPushButton:hover,QToolButton:hover { background:#383838; }
QPushButton:pressed,QToolButton:pressed { background:#414141; }
QPushButton:checked,QToolButton:checked { background:#383838; border-bottom:2px solid @accent; }
QPushButton#newCapture { background:#303030; border:1px solid #393939; padding:5px 13px; font-size:15px; }
QPushButton#newCapture:hover { background:#3b3b3b; }
QPushButton:disabled,QToolButton:disabled { color:#767676; }
QComboBox,QSpinBox,QLineEdit { background:#303030; border:1px solid #414141; border-radius:4px; padding:4px; }
QFrame#properties QComboBox,QFrame#properties QSpinBox,QFrame#properties QLineEdit { padding:2px 4px; }
QSpinBox { min-width:45px; }
QSpinBox::up-button,QSpinBox::down-button { width:0px; }
QSlider::groove:horizontal { background:#494949; height:4px; border-radius:2px; }
QSlider::sub-page:horizontal { background:@accent; border-radius:2px; }
QSlider::handle:horizontal { background:@accent; border:3px solid #303030; width:12px; margin:-7px 0; border-radius:9px; }
QSlider::handle:horizontal:hover { background:@accentHover; }
QFrame#modeGroup { background:#292929; border:1px solid #3c3c3c; border-radius:5px; }
QStatusBar { background:#252525; color:#b5b5b5; font-size:12px; }
QMenu { background:#2d2d2d; border:1px solid #494949; padding:5px; }
QMenu::item { padding:7px 22px; }
QMenu::item:selected { background:#444444; border-radius:3px; }
QToolTip { background:#333333; color:#ffffff; border:1px solid #555555; padding:5px; }
""".replace("@accentHover", ACCENT_HOVER).replace("@accent", ACCENT)


def _button(icon,label,callback,parent=None):
    button=QToolButton(parent)
    button.setIcon(tool_icon(icon))
    button.setIconSize(QSize(22,22))
    button.setFixedSize(36,36)
    button.setToolTip(label)
    button.setAccessibleName(label)
    button.clicked.connect(callback)
    return button


class ToolbarHints(QObject):
    """Show the button's hint below it after a short hover."""
    def __init__(self, toolbar):
        super().__init__(toolbar)
        self.button = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(350)
        self.delay.timeout.connect(self.show_hint)
        for button in toolbar.findChildren(QAbstractButton):
            button.installEventFilter(self)

    def show_hint(self):
        button = self.button
        if button is not None and button.isVisible() and button.underMouse():
            anchor = button.mapToGlobal(QPoint(0,button.height()+4))
            QToolTip.showText(anchor,button.toolTip(),button,button.rect())

    def eventFilter(self, button, event):
        kind = event.type()
        if kind == QEvent.Type.Enter:
            self.button = button
            self.delay.start()
        elif kind in (QEvent.Type.Leave,QEvent.Type.MouseButtonPress,QEvent.Type.Hide):
            if button is self.button:
                self.delay.stop()
                self.button = None
                QToolTip.hideText()
        elif kind == QEvent.Type.ToolTip:
            return True
        return super().eventFilter(button,event)


def _separator(row):
    line=QFrame()
    line.setFrameShape(QFrame.Shape.VLine)
    line.setStyleSheet("color:#444444; background:#444444;")
    line.setFixedSize(1,24)
    row.addSpacing(5);row.addWidget(line);row.addSpacing(5)


def _section(column,title=None):
    frame=QFrame()
    frame.setObjectName("inspectorSection")
    body=QVBoxLayout(frame)
    body.setContentsMargins(16,10,16,12)
    body.setSpacing(8)
    if title:
        label=QLabel(title)
        label.setObjectName("sectionTitle")
        body.addWidget(label)
    column.addWidget(frame)
    return body


def _colour_section(column, panel, label, hint, toggle):
    frame = QFrame()
    frame.setObjectName("colourSection")
    body = QVBoxLayout(frame)
    body.setContentsMargins(1, 1, 1, 1)
    body.setSpacing(0)
    button = QToolButton()
    button.setObjectName("colourControl")
    button.setText(label)
    button.setCheckable(True)
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    button.setArrowType(Qt.ArrowType.RightArrow)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    button.setToolTip(hint)
    button.clicked.connect(toggle)
    body.addWidget(button)
    body.addWidget(panel)
    panel.hide()
    column.addWidget(frame)
    return button


def build_editor_ui(editor):
    editor.resize(1160,850)
    editor.setMinimumSize(900,560)
    root=QWidget()
    layout=QVBoxLayout(root)
    layout.setContentsMargins(0,0,0,0)
    layout.setSpacing(0)
    toolbar=QFrame()
    toolbar.setObjectName("toolbar")
    row=QHBoxLayout(toolbar)
    row.setContentsMargins(16,10,16,10)
    row.setSpacing(5)
    editor.capture_button=QPushButton("新規")
    editor.capture_button.setObjectName("newCapture")
    editor.capture_button.setIcon(tool_icon("new", ACCENT))
    editor.capture_button.setIconSize(QSize(23,23))
    editor.capture_button.setToolTip("新しいキャプチャ（PrintScreen / Ctrl+N）")
    editor.capture_button.clicked.connect(editor.begin_capture)
    row.addWidget(editor.capture_button)
    _separator(row)
    mode_group=QFrame()
    mode_group.setObjectName("modeGroup")
    mode_row=QHBoxLayout(mode_group)
    mode_row.setContentsMargins(2,2,2,2)
    mode_row.setSpacing(0)
    editor.mode_buttons=QButtonGroup(editor)
    editor.sdr_button,editor.hdr_button=QPushButton("SDR"),QPushButton("HDR")
    for button,mode in ((editor.sdr_button,Mode.SDR),(editor.hdr_button,Mode.HDR)):
        button.setCheckable(True)
        button.setFixedSize(48,30)
        button.setToolTip("SDR（sRGB）で編集・保存（切り替え S）" if mode==Mode.SDR else "HDR（BT.2020 / PQ）で編集・保存（切り替え S）")
        editor.mode_buttons.addButton(button)
        button.clicked.connect(lambda checked=False,m=mode:editor.set_mode(m))
        mode_row.addWidget(button)
    editor.sdr_button.setChecked(True)
    row.addWidget(mode_group)
    row.addSpacing(6)
    editor.copy_button=_button("copy","画像をコピー（Ctrl+C） · 注釈を合成したsRGB画像",editor.copy_image)
    editor.save_button=_button("save","名前を付けて保存（Ctrl+S）",editor.save)
    row.addWidget(editor.copy_button)
    row.addWidget(editor.save_button)
    _separator(row)
    editor.tool_group=QButtonGroup(editor)
    editor.tool_buttons={}
    for kind,label,key in DRAW_TOOLS:
        button=_button(kind,f"{label}（{key}）",lambda checked=False,k=kind:editor.set_tool(k))
        button.setCheckable(True)
        editor.tool_group.addButton(button)
        editor.tool_buttons[kind]=button
        row.addWidget(button)
        action=QAction(editor)
        action.setShortcut(key)
        action.triggered.connect(button.click)
        editor.addAction(action)
    editor.tool_buttons["select"].setChecked(True)
    _separator(row)
    editor.undo_button=_button("undo","元に戻す（Ctrl+Z）",editor.undo)
    editor.redo_button=_button("redo","やり直す（Ctrl+Y）",editor.redo)
    row.addWidget(editor.undo_button)
    row.addWidget(editor.redo_button)
    editor.pixel_picker_button=_button("picker","カラーピッカー（画素値を表示、Q）",editor.canvas.set_pixel_picker)
    editor.pixel_picker_button.setCheckable(True)
    row.addWidget(editor.pixel_picker_button)
    row.addStretch(1)
    more=_button("more","その他の操作",lambda:None)
    menu=QMenu(more)
    menu.addAction("新しいキャプチャ",editor.begin_capture)
    menu.addAction("画像をコピー（sRGB）",editor.copy_image)
    menu.addAction("画像を保存",editor.save)
    menu.addSeparator()
    menu.addAction("トレイへ格納",editor.hide)
    menu.addAction("終了",editor.quit)
    more.setMenu(menu)
    more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    row.addWidget(more)
    editor.toolbar_hints = ToolbarHints(toolbar)
    layout.addWidget(toolbar)

    splitter=QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(1)
    workspace=QWidget()
    workspace.setMinimumWidth(420)
    workspace_column=QVBoxLayout(workspace)
    workspace_column.setContentsMargins(0,0,0,0)
    workspace_column.setSpacing(0)
    splitter.addWidget(workspace)
    layout.addWidget(splitter,1)

    editor.properties=QFrame()
    editor.properties.setObjectName("properties")
    editor.properties.setMinimumWidth(250)
    editor.properties.setMaximumWidth(380)
    inspector=QVBoxLayout(editor.properties)
    inspector.setContentsMargins(0,0,0,0)
    inspector.setSpacing(0)
    header=QFrame()
    header.setObjectName("inspectorHeader")
    header_column=QVBoxLayout(header)
    header_column.setContentsMargins(16,16,16,14)
    title=QLabel("調整")
    title.setObjectName("inspectorTitle")
    header_column.addWidget(title)
    editor.parameter_target=QLabel("新しいオブジェクトの設定")
    editor.parameter_target.setObjectName("muted")
    editor.parameter_target.setWordWrap(True)
    header_column.addWidget(editor.parameter_target)
    inspector.addWidget(header)
    scroll=QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content=QWidget()
    content.setObjectName("inspectorContent")
    sections=QVBoxLayout(content)
    sections.setContentsMargins(0,0,0,0)
    sections.setSpacing(0)
    scroll.setWidget(content)
    inspector.addWidget(scroll,1)
    properties=_section(sections)
    editor.annotation_controls = properties.parentWidget()
    editor.colour_panel=ColourPanel(editor.canvas.color,Mode.SDR,80)
    editor.colour_panel.colour_changed.connect(editor.annotation_colour_changed)
    editor.colour_panel.editing_started.connect(lambda:editor.begin_parameter_edit("color"))
    editor.colour_panel.editing_finished.connect(editor.end_parameter_edit)
    editor.color_button = _colour_section(properties, editor.colour_panel,
        "色  #FF4040", "色の調整を展開／折りたたみ", editor.choose_color)
    editor.opacity_spin=editor.spin(properties,"不透明度","opacity",0,100,100,editor.opacity_changed,suffix="%")
    editor.width_spin=editor.spin(properties,"線幅","width",1,30,4,editor.width_changed)
    editor.font_spin=editor.spin(properties,"文字","font_size",8,180,24,editor.font_changed)
    alignment=QVBoxLayout()
    alignment.setSpacing(5)
    alignment.addWidget(QLabel("文字の位置"))
    alignment_row=QHBoxLayout()
    for attr,label,choices,callback in (
        ("text_horizontal","横方向",(("左寄せ","left"),("中央寄せ","center"),("右寄せ","right")),editor.horizontal_changed),
        ("text_vertical","縦方向",(("上寄せ","top"),("中央寄せ","center"),("下寄せ","bottom")),editor.vertical_changed),
    ):
        control=QComboBox()
        control.setAccessibleName(f"文字の位置・{label}")
        control.setToolTip(label)
        for name,value in choices:
            control.addItem(name,value)
        control.currentIndexChanged.connect(lambda _index,combo=control,change=callback:change(combo.currentData()))
        setattr(editor,f"{attr}_combo",control)
        alignment_row.addWidget(control,1)
    alignment.addLayout(alignment_row)
    properties.addLayout(alignment)
    editor.blur_spin=editor.spin(properties,"ぼかし","blur_radius",1,60,12,editor.blur_changed)
    border_properties=_section(sections,"画像の外枠")
    editor.border_spin=editor.spin(border_properties,"外枠","border",0,10,0,editor.border_changed)
    editor.border_colour_panel=ColourPanel((0,0,0),Mode.SDR,80)
    editor.border_colour_panel.colour_changed.connect(editor.border_colour_changed)
    editor.border_colour_panel.editing_started.connect(lambda:editor.begin_parameter_edit("border_color"))
    editor.border_colour_panel.editing_finished.connect(editor.end_parameter_edit)
    editor.border_color_button = _colour_section(border_properties, editor.border_colour_panel,
        "枠の色", "外枠の色調整を展開／折りたたみ", editor.choose_border_color)
    display_properties=_section(sections,"表示")
    zoom_row=QHBoxLayout()
    zoom_row.addWidget(QLabel("表示倍率"))
    zoom_row.addStretch()
    editor.zoom_combo=QComboBox()
    editor.zoom_combo.setEditable(True)
    editor.zoom_combo.setFixedWidth(100)
    editor.zoom_combo.addItems(["Fit","25%","50%","75%","100%","128%","150%","200%","300%","400%"])
    editor.zoom_combo.activated.connect(lambda _:editor.zoom_changed())
    editor.zoom_combo.lineEdit().editingFinished.connect(editor.zoom_changed)
    zoom_row.addWidget(editor.zoom_combo)
    display_properties.addLayout(zoom_row)
    sections.addStretch(1)
    splitter.addWidget(editor.properties)
    splitter.setStretchFactor(0,1)
    splitter.setStretchFactor(1,0)
    splitter.setSizes([880,280])

    editor.empty=QLabel("PrintScreen キーでキャプチャを開始")
    editor.empty.setObjectName("empty")
    editor.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
    workspace_column.addWidget(editor.empty,1)
    workspace_column.addWidget(editor.canvas,1)
    editor.canvas.setToolTip("ドラッグで移動  ·  選択中のハンドルでサイズ変更  ·  ホイールでズーム  ·  中ボタンで画面移動")
    editor.canvas.hide()
    recent_bar=QHBoxLayout()
    recent_bar.setContentsMargins(12,2,12,2)
    editor.recent_toggle=QToolButton()
    editor.recent_toggle.setObjectName("recentToggle")
    editor.recent_toggle.setText("最近のキャプチャを表示")
    editor.recent_toggle.setArrowType(Qt.ArrowType.RightArrow)
    editor.recent_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    editor.recent_toggle.setCheckable(True)
    editor.recent_toggle.toggled.connect(editor.toggle_recent)
    recent_bar.addWidget(editor.recent_toggle)
    recent_bar.addStretch()
    layout.addLayout(recent_bar)
    editor.recent_panel=QWidget()
    recent_column=QVBoxLayout(editor.recent_panel)
    recent_column.setContentsMargins(12,0,12,8)
    recent_header=QHBoxLayout()
    editor.recent_status=QLabel()
    editor.recent_status.setWordWrap(True)
    recent_header.addWidget(editor.recent_status,1)
    folder=QPushButton("履歴フォルダーを開く")
    folder.clicked.connect(editor.open_recent_folder)
    recent_header.addWidget(folder)
    recent_column.addLayout(recent_header)
    editor.recent_list=QListWidget()
    editor.recent_list.setViewMode(QListView.ViewMode.IconMode)
    editor.recent_list.setFlow(QListView.Flow.LeftToRight)
    editor.recent_list.setMovement(QListView.Movement.Static)
    editor.recent_list.setWrapping(False)
    editor.recent_list.setIconSize(QSize(144,80))
    editor.recent_list.setGridSize(QSize(166,110))
    editor.recent_list.setFixedHeight(134)
    editor.recent_list.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    editor.recent_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    editor.recent_list.itemClicked.connect(editor.open_recent_item)
    recent_column.addWidget(editor.recent_list)
    layout.addWidget(editor.recent_panel)
    editor.recent_panel.hide()
    editor.setCentralWidget(root)
    for shortcut,callback in (("Ctrl+S",editor.save),("Ctrl+C",editor.copy_image),("Ctrl+Z",editor.undo),
        ("Ctrl+Y",editor.redo),("Ctrl+Shift+Z",editor.redo),("Ctrl+N",editor.begin_capture)):
        action=QAction(editor)
        action.setShortcut(shortcut)
        action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        action.triggered.connect(callback)
        editor.addAction(action)

    shortcuts = [("Q", editor.pixel_picker_button.click), ("S", editor.toggle_mode)]
    for key, zoom in enumerate(("Fit", "100%", "200%", "300%", "400%")):
        shortcuts.append((str(key), lambda checked=False, value=zoom: editor.set_zoom_preset(value)))
    for key, callback in shortcuts:
        action = QAction(editor)
        action.setShortcut(key)
        action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        action.setAutoRepeat(False)
        action.triggered.connect(callback)
        editor.addAction(action)
