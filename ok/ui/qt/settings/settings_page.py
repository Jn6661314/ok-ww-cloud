"""The Settings page: appearance plus every global config option.

A section list on the left jumps to, and follows, the sections on the right.
"""

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ok import og
from ok.ui.qt.common.config import Language, cfg
from ok.ui.qt.kit.cards import SettingGroup, SettingRow
from ok.ui.qt.kit.icons import icon
from ok.ui.qt.kit.inputs import ComboBox
from ok.ui.qt.kit.labels import Label
from ok.ui.qt.kit.tabs import TabStrip
from ok.ui.qt.kit.theme import Backdrop, set_style_property, supported_backdrops, theme
from ok.ui.qt.settings.config_section import ConfigSection, _app_tr, group_config_keys
from ok.util.GlobalConfig import APP_LAUNCHER_OPTION_NAME

ANCHOR_WIDTH = 200

# Native names, in the order of the Language enum (AUTO last).
LANGUAGE_NAMES = ['简体中文', '繁體中文', 'English', 'Español', '日本語', '한국어']


def _t(text: str) -> str:
    return QCoreApplication.translate("SettingTab", text)


def _section_search_text(section) -> str:
    """收集一个设置分区的可搜索文本：分区名、说明、分组名、键名与键说明。

    纯函数（不依赖 Qt 实例化），便于单测；云游戏项即使只搜"兼容模式"或
    "分辨率"这类子键，也能定位到它所在的分区。
    """
    parts = []
    title = getattr(section, 'title_label', None)
    if title is not None:
        parts.append(title.text())
    description = getattr(section, 'description_label', None)
    if description is not None:
        parts.append(description.text())
    group = getattr(section, 'group', None)
    if group:
        parts.append(str(group))
    config = getattr(section, 'config', None)
    if isinstance(config, dict):
        parts.extend(str(key) for key in config.keys())
    option = getattr(section, 'option', None)
    if option is not None:
        for attr in ('name', 'display_name', 'description'):
            parts.append(str(getattr(option, attr, None) or ''))
        for attr in ('config_description', 'config_type'):
            value = getattr(option, attr, None)
            if isinstance(value, dict):
                parts.extend(str(key) for key in value.keys())
                parts.extend(str(item) for item in value.values() if isinstance(item, str))
    return ' '.join(parts)


def section_matches(section, needle: str) -> bool:
    needle = (needle or '').strip().lower()
    return not needle or needle in _section_search_text(section).lower()


class AnchorItem(QPushButton):
    def __init__(self, text: str, target: QWidget, parent=None):
        super().__init__(text, parent)
        self.target = target
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(34)
        self.toggled.connect(lambda on: set_style_property(self, "current", on))


class SettingsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsPage")
        self.sections = []
        self.anchors = []

        self.anchor_group = QButtonGroup(self)
        self.anchor_group.setExclusive(True)
        anchor_column = QVBoxLayout()
        anchor_column.setContentsMargins(0, 0, 0, 0)
        anchor_column.setSpacing(2)
        anchor_column.addWidget(Label(QCoreApplication.translate("MainWindow", "Settings"), "display", self))
        anchor_column.addSpacing(10)
        self.search_box = QLineEdit(self)
        self.search_box.setPlaceholderText('搜索设置（如：云游戏、分辨率）')
        self.search_box.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._apply_search)
        anchor_column.addWidget(self.search_box)
        anchor_column.addSpacing(14)
        self.anchor_layout = QVBoxLayout()
        self.anchor_layout.setSpacing(2)
        anchor_column.addLayout(self.anchor_layout)
        anchor_column.addStretch(1)
        anchor_holder = QWidget(self)
        anchor_holder.setFixedWidth(ANCHOR_WIDTH)
        anchor_holder.setLayout(anchor_column)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        contents = QWidget()
        contents.setObjectName("scrollContents")
        self.column = QVBoxLayout(contents)
        self.column.setContentsMargins(0, 62, 16, 40)
        self.column.setSpacing(32)
        self.scroll.setWidget(contents)
        self.scroll.verticalScrollBar().valueChanged.connect(self._sync_anchor)

        self._add_appearance()
        self._add_global_configs()
        self._add_userdata_section()
        self.column.addStretch(1)
        if self.anchors:
            self.anchors[0].setChecked(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(28, 20, 12, 0)
        layout.setSpacing(28)
        layout.addWidget(anchor_holder)
        layout.addWidget(self.scroll, 1)
        theme.install(self)

    # --- sections -------------------------------------------------------------

    def _add_section(self, title: str, widget: QWidget) -> None:
        anchor = AnchorItem(title, widget, self)
        anchor.clicked.connect(lambda: self.scroll_to(widget))
        self.anchor_group.addButton(anchor)
        self.anchor_layout.addWidget(anchor)
        self.anchors.append(anchor)
        self.column.addWidget(widget)

    def _add_appearance(self) -> None:
        group = SettingGroup()
        group.title_label.hide()
        self.theme_tabs = TabStrip()
        for key, text in (("auto", _t('Use system setting')), ("light", _t('Light')), ("dark", _t('Dark'))):
            self.theme_tabs.add_tab(key, text)
        self.theme_tabs.set_current(cfg.theme_mode)
        self.theme_tabs.current_changed.connect(self._set_theme)
        group.add_row(SettingRow(_t('Application Theme'), _t("Change the appearance of the application"),
                                 self.theme_tabs, control_width=360))

        backdrops = supported_backdrops()
        if len(backdrops) > 1:  # Windows 11
            names = {Backdrop.MICA: _t('Mica'), Backdrop.ACRYLIC: _t('Acrylic'), Backdrop.NONE: _t('None')}
            self.backdrop_tabs = TabStrip()
            for backdrop in sorted(backdrops, key=list(names).index):
                self.backdrop_tabs.add_tab(backdrop.value, names[backdrop])
            # The material in use, which falls back when the saved one is unsupported.
            self.backdrop_tabs.set_current(theme.backdrop().value)
            self.backdrop_tabs.current_changed.connect(cfg.set_backdrop)
            group.add_row(SettingRow(_t('Window Material'),
                                     _t('Mica tints the window with your wallpaper, Acrylic blurs what is behind it'),
                                     self.backdrop_tabs, control_width=360))

        # Language.AUTO wraps QLocale() and can alias another member, so build the
        # list from the members that actually exist.
        languages = list(Language)
        names = [LANGUAGE_NAMES[i] if i < len(LANGUAGE_NAMES) and language.name != 'AUTO'
                 else _t('Use system setting') for i, language in enumerate(languages)]
        self.language_combo = ComboBox(names)
        current = cfg.language
        self.language_combo.setCurrentIndex(languages.index(current) if current in languages else len(languages) - 1)
        self.language_combo.activated.connect(lambda index: cfg.set_language(languages[index]))
        group.add_row(SettingRow(_t('Language'), _t('Set your preferred language'), self.language_combo))

        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(Label(_t('App Config'), "subtitle", section))
        layout.addWidget(group)
        self.appearance_section = section
        self._add_section(_t('App Config'), section)

    def _add_global_configs(self) -> None:
        configs = og.executor.global_config.get_all_visible_configs() if og.executor is not None else []
        configs = sorted(configs, key=lambda item: item[0] != APP_LAUNCHER_OPTION_NAME)
        for name, config, option in configs:
            if getattr(option, 'show_at_tab', False):
                continue
            groups = group_config_keys(config, option.config_type)
            if groups is None:
                section = ConfigSection(config, option)
                self.sections.append(section)
                self._add_section(_app_tr(option.name), section)
                continue
            # A grouped option shows each group as its own section with its own nav entry.
            for index, (group, keys) in enumerate(groups):
                section = ConfigSection(config, option, group=group, keys=keys, show_description=index == 0)
                if section.is_empty:
                    section.deleteLater()
                    continue
                self.sections.append(section)
                self._add_section(_app_tr(group), section)

    def _add_userdata_section(self) -> None:
        """配置备份 / 迁移：导出/导入账号登录态，内嵌到设置页并可被搜索。

        用 title_label / description_label 暴露搜索文本, 让搜索 "备份/导出/导入/
        迁移/账号配置" 都能定位到本分区（_section_search_text 已支持这两个属性）。
        """
        section = QWidget()
        section.setObjectName('UserDataSection')
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        section.title_label = Label(_t('配置备份 / 迁移'), 'subtitle', section)
        section.description_label = Label(
            _t('导出/导入账号登录态与多账号配置，换版本包时一键迁移；导出 zip 不含代码。'),
            'secondary', section, word_wrap=True)
        layout.addWidget(section.title_label)
        layout.addWidget(section.description_label)
        try:
            from src.gui.UserDataTab import UserDataActions
            layout.addWidget(UserDataActions(section))
        except Exception as exc:
            from ok import Logger
            Logger.get_logger(__name__).warning(f'user data section load failed: {exc}')
            layout.addWidget(Label(_t('配置备份组件加载失败'), 'secondary', section))
        self.userdata_section = section
        # 加进 sections 才会被 _apply_search / goto_config 遍历到
        self.sections.append(section)
        self._add_section(_t('配置备份 / 迁移'), section)

    # --- search ---------------------------------------------------------------

    def _apply_search(self, text: str) -> None:
        """按关键字过滤设置分区；匹配分区名/说明/配置键名/键说明。"""
        needle = (text or '').strip().lower()
        first_visible = None
        for section in self.sections:
            visible = section_matches(section, needle)
            section.setVisible(visible)
            if visible and first_visible is None:
                first_visible = section
        for anchor in self.anchors:
            anchor.setVisible(not anchor.target.isHidden())
        if needle and first_visible is not None:
            self.scroll_to(first_visible)
        checked = self.anchor_group.checkedButton()
        if needle and (checked is None or not checked.isVisible()):
            for anchor in self.anchors:
                if anchor.isVisible():
                    anchor.setChecked(True)
                    break

    # --- navigation -----------------------------------------------------------

    def scroll_to(self, widget: QWidget) -> None:
        self.scroll.verticalScrollBar().setValue(widget.y() - 8)

    def goto_config(self, key) -> None:
        for section in self.sections:
            if section.has_key(key):
                self.scroll_to(section)
                return

    def _sync_anchor(self, value: int) -> None:
        bar = self.scroll.verticalScrollBar()
        if value >= bar.maximum() and self.anchors:
            self.anchors[-1].setChecked(True)
            return
        current = None
        for anchor in self.anchors:
            if anchor.target.y() - 24 <= value:
                current = anchor
        if current is not None:
            current.setChecked(True)

    # --- appearance -----------------------------------------------------------

    def _set_theme(self, key: str) -> None:
        cfg.set_theme_mode(key)
