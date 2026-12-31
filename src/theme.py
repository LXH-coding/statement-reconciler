"""TDesign 风格主题：中性灰画布 + 白色扁平面板 + 品牌蓝强调色。

设计令牌与「课酬支付信息核对」项目同源（品牌色 #0052D9），所以两个工具看起来是一家的。

### 两条必须守住的性能约定（改样式时勿破坏）
- **表格行色由 `item.setBackground()` 逐格设置**，不要改成 QSS 选择器着色：
  逐格匹配选择器在大表上明显更慢。
- **不要给 `QTableWidget::item` 加 `:hover` 背景**：样式表优先级高于 item 的
  background 角色，会把状态行标好的底色盖掉。行悬停用「选中行浅蓝高亮」体现。
- **刻意不做**卡片投影 / 毛玻璃 / 悬停过渡动画：Qt 里都要离屏渲染或手写动画，收益不成比例。
"""
from PySide6.QtGui import QBrush, QColor, QFont


def brush(color):
    """`#RRGGBB` → QBrush。

    `QTableWidgetItem.setBackground()` **只收 QBrush/QColor/Qt.GlobalColor，不收字符串**，
    直接传 "#E8F5E9" 会抛 TypeError。逐格上色是表格状态表达的唯一手段，所以统一走这里。
    """
    return QBrush(QColor(color))


# ---------------------------------------------------------------- 设计令牌
BRAND = "#0052D9"
BRAND_HOVER = "#366EF4"
BRAND_ACTIVE = "#003CAB"
BRAND_DISABLED = "#B5C7F7"
BRAND_LIGHT = "#ECF2FE"

PAGE_BG = "#F3F3F3"
CARD_BG = "#FFFFFF"
FIELD_BG = "#FFFFFF"
FIELD_BG_READONLY = "#FAFAFA"
BORDER = "#DCDCDC"
BORDER_HOVER = "#B3B3B3"
DIVIDER = "#E7E7E7"
HEAD_BG = "#F3F3F3"

TEXT_PRIMARY = "#1A1A1A"
TEXT_SECONDARY = "#666666"
TEXT_TERTIARY = "#999999"
TEXT_DISABLED = "#B3B3B3"
TEXT_ON_BRAND = "#FFFFFF"

SUCCESS = "#2BA471"
DANGER = "#D54941"
WARNING = "#E37318"
WARN_BG = "#FEF3E6"
WARN_BORDER = "#FAD4A5"
WARN_TEXT = "#8A4B0A"

# 可信度徽章：三档色与导出 Excel 的底纹色一一对应，屏幕和表里能对上号
BADGE = {
    "strict": ("#E8F5E9", "#BFE4D2", "#1A7F4B"),   # 高可信
    "loose": ("#FFF7E6", "#FAD4A5", "#8A4B0A"),    # 低可信·仅本金
    "margin": ("#E8F1FE", "#C6D7F7", "#1B4C9E"),   # 低可信·保证金同额
    "none": (PAGE_BG, DIVIDER, TEXT_SECONDARY),
}
# SA 明细行底色：本金蓝、利息绿、收保证金紫。
# ⚠️ 2026-10-16 起界面**不再用它**：左右对照一律用 `PAIR_ROW_BG`（同一对左右同色、
#    相邻对交替），三种配对模式与公诚向导页统一 —— 角色信息改由「角色」列文字表达。
ROLE_BG = {
    "principal": "#EDF3FE",
    "interest": "#E9F6F0",
    "receipt": "#F3EDFE",
}

# 配对模式左右对照表的底纹：**同一对（左 n ↔ 右 n）用同一个底色**，相邻对交替。
# 按「对」而不是按「行」着色 —— 金额配平模式下一对可能占左表两行（本金 + 利息），
# 两行必须同色才看得出是一对（用户 2026-10-16 要求）。
# 只用两种、且都极淡：橙色警告 / 绿色已清账是**信息色**，底纹抢了就看不见了。
PAIR_ROW_BG = ("#F1F6FF", "#FFFFFF")
# 一对多（税金）右侧「本对小计」行的底色：**中性浅灰**，与配对的浅蓝/白都很容易区分，
# 也不会和橙色警告、绿色已清账这两类信息色打架。整块灰底 + 金额加粗 = 一眼看出这是小计。
SUMMARY_ROW_BG = "#ECF0F5"

RAW_QSS = """
/* ============================ 基础 ============================ */
QWidget { font-family: "Microsoft YaHei UI", "Segoe UI"; color: %(text)s; }
QMainWindow, QDialog { background: %(page_bg)s; }
QToolTip {
    background: %(card_bg)s; color: %(text)s;
    border: 1px solid %(divider)s; border-radius: 4px; padding: 6px 10px;
}

/* ============================ 卡片 ============================ */
QFrame#card {
    background: %(card_bg)s;
    border: 1px solid %(divider)s;
    border-radius: 8px;
}
QFrame#cardBar { background: %(brand)s; border: none; border-radius: 1px; }
QLabel[role="cardTitle"] { color: %(text)s; font-size: 14px; font-weight: 600; }

/* 顶部工具栏。
   ⚠️ 这条规则必须放在应用级样式表里，不要改成在 gui.py 里对工具栏控件调
   `setStyleSheet()`：**父控件的内联样式表会盖住子控件的应用级规则**，
   主按钮（白字）的背景会被冲成白色 → 按钮直接看不见。 */
QFrame#topBar {
    background: %(card_bg)s;
    border: none;
    border-bottom: 1px solid %(divider)s;
}
/* 顶栏是门面：里面的控件统一抬到 26px，比向导页/配对页那些密集工具条的按钮舒展一点。
   用**后代选择器**只作用在顶栏内部 —— 别处竖向空间紧张，不能跟着长高。 */
QFrame#topBar QPushButton, QFrame#topBar QComboBox { min-height: 26px; }

/* ============================ 按钮 ============================ */
QPushButton {
    background: %(field_bg)s;
    border: 1px solid %(border)s;
    border-radius: 6px;
    padding: 5px 16px;
    color: %(text)s;
    min-height: 22px;
}
QPushButton:hover { border-color: %(brand)s; color: %(brand)s; }
QPushButton:pressed { background: %(brand_light)s; border-color: %(brand_active)s; color: %(brand_active)s; }
QPushButton:disabled { background: %(page_bg)s; border-color: %(divider)s; color: %(text_disabled)s; }

QPushButton#primaryButton {
    background: %(brand)s; border: 1px solid %(brand)s; border-radius: 6px;
    color: %(on_brand)s; font-weight: 500; padding: 7px 26px;
}
QPushButton#primaryButton:hover { background: %(brand_hover)s; border-color: %(brand_hover)s; color: %(on_brand)s; }
QPushButton#primaryButton:pressed { background: %(brand_active)s; }
QPushButton#primaryButton:disabled { background: %(brand_disabled)s; border-color: %(brand_disabled)s; color: %(on_brand)s; }

/* 大号操作按钮：复制 / 已处理，一次点击的主要目标 */
QPushButton#bigButton {
    background: %(card_bg)s; border: 1px solid %(border)s; border-radius: 8px;
    padding: 11px 20px; font-size: 13px; font-weight: 500;
}
QPushButton#bigButton:hover { border-color: %(brand)s; color: %(brand)s; background: %(brand_light)s; }
QPushButton#bigButton:pressed {
    background: %(brand_light)s; border-color: %(brand_active)s; color: %(brand_active)s;
}
QPushButton#bigButton:disabled { color: %(text_disabled)s; border-color: %(divider)s; }

QPushButton#goButton {
    background: %(brand)s; border: 1px solid %(brand)s; border-radius: 8px;
    padding: 11px 24px; font-size: 13px; font-weight: 500; color: %(on_brand)s;
}
QPushButton#goButton:hover { background: %(brand_hover)s; border-color: %(brand_hover)s; }
QPushButton#goButton:pressed { background: %(brand_active)s; }
QPushButton#goButton:disabled { background: %(brand_disabled)s; border-color: %(brand_disabled)s; }

/* ============================ 输入与下拉 ============================ */
QLineEdit, QComboBox {
    background: %(field_bg)s; border: 1px solid %(border)s; border-radius: 6px;
    padding: 5px 10px; color: %(text)s; min-height: 22px;
    selection-background-color: %(brand)s; selection-color: %(on_brand)s;
}
QLineEdit:hover, QComboBox:hover { border-color: %(border_hover)s; }
QLineEdit:focus, QComboBox:focus, QComboBox:on { border-color: %(brand)s; }
QComboBox::drop-down { border: none; width: 26px; }
QComboBox::down-arrow {
    image: none; width: 0px; height: 0px;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid %(text_secondary)s; margin-right: 9px;
}
QComboBox QAbstractItemView {
    background: %(card_bg)s; border: 1px solid %(divider)s; border-radius: 8px;
    padding: 6px; outline: none;
    selection-background-color: %(brand_light)s; selection-color: %(brand)s;
}
/* 下拉项：给够高度与内边距，鼠标划过是**一整条**高亮，而不是贴着文字的细边。
   ⚠️ 一旦给 `::item` 写了样式，Qt 就用它来画项的背景 —— 上面那两句
   `selection-background-color` **同时失效**，当前项会变成"只有蓝字、没有底色"。
   所以 `:selected` 必须自己写一条（这个坑实测踩过）。 */
QComboBox QAbstractItemView::item {
    min-height: 30px; padding: 5px 12px; border-radius: 6px;
    color: %(text)s; border: none;
}
/* 鼠标悬停：中性浅灰，明确回答"鼠标停在这一项上" */
QComboBox QAbstractItemView::item:hover {
    background: %(head_bg)s; color: %(text)s;
}
/* 当前选中项：浅蓝底 + 品牌蓝字（主按钮那套配色的轻量版）。
   ⚠️ 必须写在 `:hover` **之后**：同特异性下后写的胜出，这样"选中项被划过"时
   仍然保持蓝色（一眼看出哪个是当前模式），而划过别的项是灰底。 */
QComboBox QAbstractItemView::item:selected {
    background: %(brand_light)s; color: %(brand)s; font-weight: 500;
}

/* 顶栏「业务模式」下拉框。
   2026-10-14 由三个并排的分段按钮改成下拉：三段按钮占掉顶栏左半边、选中态还是品牌蓝，
   和旁边的「选择 Excel」主按钮**两个蓝块抢视线**，层级反而糊了；
   下拉只占一个控件位，蓝色也就还给主操作。 */
QComboBox#modeCombo {
    min-width: 170px; font-size: 13px; font-weight: 500; padding: 5px 10px;
}
/* 悬停/展开时边框点亮品牌蓝：这是"可点的选择器"，给一点可点性暗示。
   （闭合态只点边框、不填色 —— 蓝色填色留给主按钮，别两个蓝块抢视线。） */
QComboBox#modeCombo:hover { border-color: %(brand)s; }

/* ============================ 表格 ============================ */
QTableWidget {
    background: %(card_bg)s; border: 1px solid %(divider)s; border-radius: 6px;
    gridline-color: %(divider)s;
    selection-background-color: %(brand_light)s; selection-color: %(text)s;
}
QTableWidget::item { padding: 6px 10px; }
QTableWidget::item:selected { background: %(brand_light)s; color: %(text)s; }
QHeaderView::section {
    background: %(head_bg)s; color: %(text_secondary)s;
    font-size: 12px; font-weight: 500;
    border: none; border-right: 1px solid %(divider)s; border-bottom: 1px solid %(divider)s;
    padding: 8px 10px;
}
QHeaderView::section:first { border-top-left-radius: 6px; }
QHeaderView::section:last { border-right: none; border-top-right-radius: 6px; }
QTableCornerButton::section { background: %(head_bg)s; border: none; }

/* ============================ 进度条 ============================ */
QProgressBar { background: %(divider)s; border: none; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: %(brand)s; border-radius: 3px; }

/* ============================ 滚动条 ============================ */
QScrollBar:vertical { background: transparent; width: 12px; margin: 4px 2px; }
QScrollBar::handle:vertical { background: %(border)s; border-radius: 4px; min-height: 32px; }
QScrollBar::handle:vertical:hover { background: %(border_hover)s; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px 4px; }
QScrollBar::handle:horizontal { background: %(border)s; border-radius: 4px; min-width: 32px; }
QScrollBar::handle:horizontal:hover { background: %(border_hover)s; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0px; height: 0px; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ============================ 文字角色 ============================ */
QLabel[role="hint"] { color: %(text_secondary)s; font-size: 12px; }
QLabel[role="muted"] { color: %(text_tertiary)s; font-size: 12px; }
/* 配对页摘要：承载条数 / 金额合计，比普通说明文字重要，颜色要够读（#4B5563 ≈ 7:1） */
QLabel[role="summary"] { color: #4B5563; font-size: 12px; }
/* 配对页底部的"未匹配 / 需核对"说明条：浅蓝底 + 左侧品牌色竖线，
   从"一行飘着的灰字"变成可扫读的状态块；没有内容时整块隐藏。 */
QLabel[role="noteStrip"] {
    background: #F7F9FC; border: 1px solid #E3EAF4; border-left: 3px solid %(brand)s;
    border-radius: 6px; color: #4B5563; padding: 8px 12px; font-size: 12px;
}
QLabel[role="warn"] {
    background: %(warn_bg)s; border: 1px solid %(warn_border)s; border-radius: 6px;
    color: %(warn_text)s; padding: 8px 12px;
}
QLabel[role="empty"] {
    color: %(text_tertiary)s; font-size: 13px; background: %(card_bg)s;
    border: 1px solid %(divider)s; border-radius: 6px; padding: 24px;
}
QLabel[role="moneyBig"] {
    color: %(brand)s; font-size: 30px; font-weight: 600;
}
QLabel[role="kvLabel"] { color: %(text_tertiary)s; font-size: 12px; }
QLabel[role="kvValue"] { color: %(text)s; font-size: 13px; }
/* 顶栏里控件前的说明性小标签（如「业务模式」） */
QLabel[role="fieldLabel"] { color: %(text_secondary)s; font-size: 12px; }
/* 顶栏右侧的统计读数：浅底胶囊，让它读起来像"状态"而不是一段飘着的灰字。
   刻意**不用**品牌蓝底：蓝色只留给主操作（选择 Excel），否则又变成两个蓝块抢视线。 */
QLabel[role="statChip"] {
    background: %(head_bg)s; border: 1px solid %(divider)s; border-radius: 6px;
    color: %(text_secondary)s; font-size: 12px; padding: 4px 12px;
}
QLabel[role="toast"] {
    background: %(success)s; color: #FFFFFF; border-radius: 6px;
    padding: 8px 16px; font-size: 13px; font-weight: 500;
}

/* ===================== 顶部导航分段按钮 ===================== */
QPushButton#segTab {
    background: %(field_bg)s; border: 1px solid %(divider)s;
    border-radius: 6px; padding: 5px 16px; font-size: 12px; color: %(text_secondary)s;
}
QPushButton#segTab:hover { border-color: %(brand)s; color: %(brand)s; }
/* 按下态（2026-10-16 补：用户要求"所有按钮点了都要看得出效果"）——
   `#segTab` / `#pinButton` 原来只有 hover / checked，**按下去没有任何变化**；
   与 `:checked` 同特异性，所以"选中 + 按下"要单独写，否则被 checked 的蓝底盖住。
   统一语言：按下 = 淡蓝底 + 品牌色描边 + 品牌深色字（明显但不刺眼）。 */
QPushButton#segTab:pressed {
    background: %(brand_light)s; border-color: %(brand_active)s; color: %(brand_active)s;
}
QPushButton#segTab:checked:pressed {
    background: %(brand_active)s; border-color: %(brand_active)s; color: #FFFFFF;
}
QPushButton#segTab:checked {
    background: %(brand)s; border: 1px solid %(brand)s; color: #FFFFFF; font-weight: 500;
}
QPushButton#segTab:disabled { color: %(text_disabled)s; border-color: %(divider)s; }
/* ⚠️ 选中 + 禁用要单独写：只写 `:disabled` 时 color 会被 `:checked` 的白色压住
   （同特异性下 Qt 对 `:checked` 的处理优先），结果**一颗蓝底白字的按钮看着完全能点、
   点下去没反应**。禁用态统一成"淡蓝底 + 白字"，与禁用主按钮一个语言。 */
QPushButton#segTab:checked:disabled {
    background: %(brand_disabled)s; border-color: %(brand_disabled)s; color: #FFFFFF;
}

/* 配对页的「每批间隔确认」。**只给这一条 objectName 加规则**：
   QCheckBox 一旦被 QSS 接管，Windows 上的勾选指示符有可能被画成空白
   （托盘菜单那次的教训），所以范围越小越好；这条只改文字颜色，不动 ::indicator。 */
QCheckBox#stepCheck:disabled { color: %(text_disabled)s; }

/* ===================== 顶栏「钉住」按钮 ===================== */
/* 状态全靠背景色表达（未钉住 = 白底灰字，已钉住 = 品牌蓝底白字），
   文字固定为「钉住」不变——文字长短变化会让顶栏布局左右跳动。
   ⚠️ `:checked:hover` 必须写在 `:checked` 之后：同特异性下后写的规则胜出。 */
QPushButton#pinButton {
    background: %(field_bg)s; border: 1px solid %(border)s; border-radius: 6px;
    color: %(text_secondary)s; padding: 5px 12px; font-size: 12px;
}
QPushButton#pinButton:hover { border-color: %(brand)s; color: %(brand)s; }
QPushButton#pinButton:pressed {
    background: %(brand_light)s; border-color: %(brand_active)s; color: %(brand_active)s;
}
QPushButton#pinButton:checked:pressed {
    background: %(brand_active)s; border-color: %(brand_active)s; color: #FFFFFF;
}
QPushButton#pinButton:checked {
    background: %(brand)s; border: 1px solid %(brand)s; color: #FFFFFF; font-weight: 500;
}
QPushButton#pinButton:checked:hover {
    background: %(brand_hover)s; border-color: %(brand_hover)s; color: #FFFFFF;
}

/* 托盘右键菜单刻意不加样式：QMenu 一旦被 QSS 接管，checkable 项的勾选指示符
   在 Windows 上会显示成空白（勾不见了，用户无法分辨开关状态）。
   跟随系统原生外观反而最清楚，也与"托盘菜单就该是系统菜单"的直觉一致。 */
"""

QSS = RAW_QSS % {
    "brand": BRAND, "brand_hover": BRAND_HOVER, "brand_active": BRAND_ACTIVE,
    "brand_disabled": BRAND_DISABLED, "brand_light": BRAND_LIGHT,
    "page_bg": PAGE_BG, "card_bg": CARD_BG, "field_bg": FIELD_BG,
    "border": BORDER, "border_hover": BORDER_HOVER, "divider": DIVIDER,
    "head_bg": HEAD_BG, "text": TEXT_PRIMARY, "text_secondary": TEXT_SECONDARY,
    "text_tertiary": TEXT_TERTIARY, "text_disabled": TEXT_DISABLED,
    "on_brand": TEXT_ON_BRAND, "success": SUCCESS, "danger": DANGER,
    "warn_bg": WARN_BG, "warn_border": WARN_BORDER, "warn_text": WARN_TEXT,
}


def apply(app):
    """为应用套用主题（在创建 QApplication 后调用）。"""
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(QSS)
