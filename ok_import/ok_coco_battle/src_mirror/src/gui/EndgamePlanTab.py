"""自动打本 · 配队规划页。

角色池、命座、每个位置用谁都存在 configs/endgame_roster.json 与 configs/EndgameTab.json，
与 coco 的存盘格式一致。候选轴来自内置标准队、随包的 coco 工坊离线种子与手动指定队。
第一阶段只规划；现接入深塔/终焉矩阵/冥歌海墟三个执行层（从各自按钮启动，默认不进每日任务链）。
工坊轴从随包种子离线解包，不联网。
"""
# 来源: wk321425/coco-ww v2.0.0 (AGPL-3.0); 移植修改: ok-ww-cloud, 2026-12-10
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from ok import Icon, Logger
from ok.ui.qt.kit.buttons import Button
from ok.ui.qt.widget.CustomTab import CustomTab
from ok.util.config import Config

from coco_src.endgame import axis_catalog, planner
from coco_src.endgame.characters import ROVER, ROVER_FORMS, ROVER_FORM_ZH, all_characters, member_zh, team_zh, zh_name
from coco_src.endgame.roster import load_book, save_book
from coco_src.endgame.settings import SETTINGS_FILE, load_settings, plan_options

logger = Logger.get_logger(__name__)

FORM_ITEMS = [(ROVER_FORM_ZH[form], form) for form in ROVER_FORMS]


def _roster_path():
    from src.endgame.roster import default_roster_path
    return Path(default_roster_path())


def _settings_path():
    return Path(Config.config_folder) / SETTINGS_FILE.name


def _all_slots():
    """这个页面能手动指定的位置（和 planner.slot_id 一致）。"""
    slots = []
    for tower in planner.TOWER_ORDER:
        for floor in (1, 2, 3, 4):
            slots.append(planner.slot_id((planner.MODE_TOWER, tower, floor)))
    for sub in (planner.MATRIX_STABLE, planner.MATRIX_SINGULARITY):
        for index in range(1, planner.MATRIX_MAX_TEAMS + 1):
            slots.append(planner.slot_id((planner.MODE_MATRIX, sub, index)))
    for level in planner.WASTES_ALL_LEVELS:
        for half in planner.WASTES_HALVES:
            slots.append(planner.slot_id((planner.MODE_WASTES, level, half)))
    return slots


class EndgamePlanTab(CustomTab):
    def __init__(self):
        super().__init__()
        self.characters = all_characters()
        self.names = sorted(self.characters, key=lambda name: (zh_name(name), name))
        self.book = load_book()
        self.settings = load_settings()
        self.loaded = False

        header = QHBoxLayout()
        title = QLabel('自动打本 · 配队规划')
        title.setProperty('role', 'subtitle')
        header.addWidget(title)
        header.addStretch(1)
        self.reload_button = Button('重新加载', icon='refresh')
        self.save_button = Button('保存配置', icon='check', variant='primary')
        self.calculate_button = Button('计算配队', icon='play', variant='primary')
        header.addWidget(self.reload_button)
        header.addWidget(self.save_button)
        header.addWidget(self.calculate_button)
        self.addLayout(header)
        self.add_widget(QLabel('先在上方勾角色、算配队并保存，再从下方启动深塔/矩阵/海墟。'))

        self.roster_table = QTableWidget(0, 3)
        self.roster_table.setHorizontalHeaderLabels(['角色', '使用', '共鸣链'])
        self.roster_table.verticalHeader().hide()
        self.roster_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.roster_table.horizontalHeader().setStretchLastSection(True)
        self.roster_table.setFixedHeight(280)
        self.add_card('角色库（三本共用）', self.roster_table)

        picker = QHBoxLayout()
        self.slot_combo = QComboBox()
        self.slot_combo.addItems(_all_slots())
        picker.addWidget(QLabel('位置'))
        picker.addWidget(self.slot_combo)
        self.member_combos = []
        for index in range(3):
            combo = QComboBox()
            combo.addItem('(未选)')
            combo.addItems(f'{zh_name(name)} ({name})' for name in self.names)
            self.member_combos.append(combo)
            picker.addWidget(combo)
        self.form_combo = QComboBox()
        self.form_combo.addItem('漂泊者形态：自动')
        self.form_combo.addItems(label for label, _form in FORM_ITEMS)
        picker.addWidget(self.form_combo)
        self.add_team_button = Button('设为这个位置的队', icon='plus')
        self.clear_team_button = Button('清除这个位置', icon='x')
        picker.addWidget(self.add_team_button)
        picker.addWidget(self.clear_team_button)
        self.addLayout(picker)
        self.manual_label = QLabel()
        self.manual_label.setWordWrap(True)
        self.add_widget(self.manual_label)

        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setMinimumHeight(360)
        self.result.setPlaceholderText('点「计算配队」查看三个玩法的配队结果。')
        self.add_card('配队结果', self.result)

        # 深塔执行层入口（来源 coco-ww v2.0.0 AGPL-3.0 / MaaWuwa-WSL2 v0.2.0）
        run_layout = QHBoxLayout()
        self.tower_rehearsal = QCheckBox('只编队不开打（先验证每层编得对不对）')
        self.tower_button = Button('开始打深塔', icon='play', variant='primary')
        run_layout.addWidget(self.tower_rehearsal)
        run_layout.addStretch(1)
        run_layout.addWidget(self.tower_button)
        self.add_card('打本 · 逆境深塔', run_layout)
        self.add_widget(QLabel(
            '深塔会真的进游戏逐层编队、开打、结算，打一层扣一次疲劳。首次建议勾「只编队不开打」。'
            '支持本地 PC 客户端和云游戏（需 16:9、≥1280×720）；手机投屏/远程串流仍不支持。'
            '云游戏网络延迟或画面掉帧可能影响识别，建议使用稳定网络。'
        ))

        # 终焉矩阵执行层入口（来源 coco-ww v2.0.0 AGPL-3.0）
        matrix_layout = QHBoxLayout()
        self.matrix_rehearsal = QCheckBox('只编队不开打')
        self.matrix_button = Button('开始打终焉矩阵', icon='play', variant='primary')
        matrix_layout.addWidget(self.matrix_rehearsal)
        matrix_layout.addStretch(1)
        matrix_layout.addWidget(self.matrix_button)
        self.add_card('打本 · 终焉矩阵', matrix_layout)
        self.add_widget(QLabel(
            '矩阵一队队挑人、选增幅回路、开打、看结算，打到疲劳用完。首次建议勾「只编队不开打」。'
            '只支持本地 PC 客户端（16:9、≥1280×720），云游戏/手机投屏请勿启动。'
        ))

        # 冥歌海墟执行层入口（来源 coco-ww v2.0.0 AGPL-3.0）
        wastes_layout = QHBoxLayout()
        self.wastes_rehearsal = QCheckBox('只编队不开打')
        self.wastes_button = Button('开始打冥歌海墟', icon='play', variant='primary')
        wastes_layout.addWidget(self.wastes_rehearsal)
        wastes_layout.addStretch(1)
        wastes_layout.addWidget(self.wastes_button)
        self.add_card('打本 · 冥歌海墟', wastes_layout)
        self.add_widget(QLabel(
            '海墟一层层进海域详情，给上下半编队、切模态、换信物、开打、看结算。首次建议勾「只编队不开打」。'
            '只支持本地 PC 客户端（16:9、≥1280×720），云游戏/手机投屏请勿启动。上下半换队识别未实机验证。'
        ))

        self.reload_button.clicked.connect(self.reload_all)
        self.save_button.clicked.connect(self.save_all)
        self.calculate_button.clicked.connect(self.calculate)
        self.add_team_button.clicked.connect(self.set_manual_team)
        self.clear_team_button.clicked.connect(self.clear_manual_team)
        self.tower_button.clicked.connect(self.start_tower)
        self.matrix_button.clicked.connect(self.start_matrix)
        self.wastes_button.clicked.connect(self.start_wastes)
        self.slot_combo.currentTextChanged.connect(self.show_slot_team)
        self.reload_all()

    @property
    def name(self):
        return '自动打本配队'

    @property
    def icon(self):
        return Icon.GAME

    # ---------- 角色库 ----------
    def reload_all(self):
        self.book = load_book()
        self.settings = load_settings()
        self.roster_table.setRowCount(0)
        for name in self.names:
            row = self.roster_table.rowCount()
            self.roster_table.insertRow(row)
            self.roster_table.setItem(row, 0, QTableWidgetItem(f'{zh_name(name)} ({name})'))
            used = QCheckBox()
            used.setChecked(self.book.uses(name))
            used.stateChanged.connect(lambda state, n=name: self._toggle_used(n, state))
            self.roster_table.setCellWidget(row, 1, used)
            chain = QComboBox()
            chain.addItems(['未知', '0', '1', '2', '3', '4', '5', '6'])
            value = self.book.chain(name)
            chain.setCurrentIndex(0 if value is None else min(max(value, 0), 6) + 1)
            chain.currentIndexChanged.connect(lambda index, n=name: self._set_chain(n, index))
            self.roster_table.setCellWidget(row, 2, chain)
        for form, label in FORM_ITEMS:
            row = self.roster_table.rowCount()
            self.roster_table.insertRow(row)
            self.roster_table.setItem(row, 0, QTableWidgetItem(f'漂泊者形态 · {label}'))
            used = QCheckBox()
            used.setChecked(self.book.uses(ROVER, form))
            used.stateChanged.connect(lambda state, f=form: self._toggle_rover_form(f, state))
            self.roster_table.setCellWidget(row, 1, used)
            chain = QComboBox()
            chain.addItems(['未知', '0', '1', '2', '3', '4', '5', '6'])
            value = self.book.chain(ROVER, form)
            chain.setCurrentIndex(0 if value is None else min(max(value, 0), 6) + 1)
            chain.currentIndexChanged.connect(lambda index, f=form: self._set_rover_chain(f, index))
            self.roster_table.setCellWidget(row, 2, chain)
        self.show_slot_team()
        self.loaded = True

    def _toggle_used(self, name, state):
        self.book.set_used(name, state == Qt.CheckState.Checked)
        self.manual_label.setText('配置已改动，记得点「保存配置」。')

    def _set_chain(self, name, index):
        self.book.set_chain(name, None if index == 0 else index - 1)
        self.manual_label.setText('配置已改动，记得点「保存配置」。')

    def _toggle_rover_form(self, form, state):
        self.book.set_rover_used(form, state == Qt.CheckState.Checked)
        self.manual_label.setText('配置已改动，记得点「保存配置」。')

    def _set_rover_chain(self, form, index):
        self.book.set_chain(ROVER, None if index == 0 else index - 1, rover_form=form)
        self.manual_label.setText('配置已改动，记得点「保存配置」。')

    # ---------- 手动配队 ----------
    def _slot(self):
        return self.slot_combo.currentText()

    def show_slot_team(self, *_args):
        value = (self.settings.get('manual_teams') or {}).get(self._slot())
        parsed = planner.parse_team_value(value)
        if not parsed:
            self.manual_label.setText(f'{self._slot()}：未指定（由程序自动排）')
            return
        members, form = parsed
        self.manual_label.setText(f'{self._slot()}：{team_zh(members, form)}')

    def set_manual_team(self):
        members = []
        for combo in self.member_combos:
            name = self._name_from_combo(combo.currentIndex())
            if name and name not in members:
                members.append(name)
        if len(members) != 3:
            self.manual_label.setText('要给这个位置挑三个不同的角色。')
            return
        form = None
        if ROVER in members:
            index = self.form_combo.currentIndex() - 1
            if 0 <= index < len(FORM_ITEMS):
                form = FORM_ITEMS[index][1]
        value = planner.team_value(members, form)
        teams = dict(self.settings.get('manual_teams') or {})
        teams[self._slot()] = value
        self.settings['manual_teams'] = teams
        self.manual_label.setText(f'{self._slot()}：{team_zh(members, form)}（未保存）')

    def clear_manual_team(self):
        teams = dict(self.settings.get('manual_teams') or {})
        teams.pop(self._slot(), None)
        self.settings['manual_teams'] = teams
        self.show_slot_team()

    def _name_from_combo(self, index):
        return self.names[index - 1] if index and index <= len(self.names) else None

    def save_all(self):
        save_book(self.book)
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(self.settings)
        temp = path.with_name(path.name + '.tmp')
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(path)
        self.manual_label.setText('已保存角色库与手动配队。')

    # ---------- 规划验证 ----------
    def calculate(self):
        try:
            lines = self._plan_lines()
        except Exception as error:  # 计算失败也要在界面上说话, 不能点了没反应
            logger.error(f'endgame plan failed: {error}', exception=error)
            lines = [f'配队计算失败：{error}']
        self.result.setPlainText('\n'.join(lines))

    def _plan_lines(self):
        roster = self.book.roster()
        entries = axis_catalog.build_catalog(include_local=False, include_native=True)
        native = sum(1 for entry in entries if entry.source == axis_catalog.SOURCE_NATIVE)
        workshop = sum(1 for entry in entries if entry.source == axis_catalog.SOURCE_WORKSHOP)
        lines = [f'内置标准队 {native} 支；工坊轴 {workshop} 支；角色库 {len(roster.owned_classes())} 人。', '']
        if len(roster.owned_classes()) <= 1:
            lines += ['角色库里还没勾选角色：先在上面的表格勾上你练好的角色（和命座），再点「计算配队」。', '']
        for mode, label in ((planner.MODE_TOWER, '逆境深塔'),
                            (planner.MODE_MATRIX, '终焉矩阵'),
                            (planner.MODE_WASTES, '冥歌海墟')):
            try:
                options = plan_options(self.settings, mode)
                plan = planner.plan_mode(mode, entries, roster, options)
            except Exception as error:  # 规划失败不能拖垮界面
                logger.error(f'endgame plan {mode} failed: {error}', exception=error)
                lines += [f'【{label}】规划失败：{error}', '']
                continue
            lines.append(f'【{label}】排上 {len(plan.picks)} 格，排不上 {len(plan.unfilled)} 格。')
            for row in plan.rows:
                if isinstance(row, planner.CopiedRow):
                    # 复写的层不用打, 但上期那队的人这期照样扣疲劳。原来漏了这一类,
                    # 走到 row.candidate 就抛 AttributeError, 整页结果一个字都不出。
                    text = team_zh(row.members) if row.members else '（没填复写的队）'
                    detail = f'复写，每人扣 {row.cost} 疲劳'
                    if row.note:
                        detail += '；' + row.note
                    lines.append(f'  - {row.slot}：{text}（{detail}）')
                    continue
                if isinstance(row, planner.EmptySlot):
                    lines.append(f'  - {row.slot}：排不上（{row.reason}）')
                    continue
                members = row.candidate.members
                form = row.candidate.entry.rover_form
                text = team_zh(members, form)
                detail = f'{row.candidate.entry.kind_label} {row.candidate.score:.0f}分'
                missing = row.candidate.entry.runtime_missing
                if missing:
                    detail += '；轴缺 ' + '/'.join(missing) + '（仅规划参考，暂不可导入执行）'
                if row.issues:
                    detail += '；' + '；'.join(row.issues)
                lines.append(f'  - {row.slot}：{text}（{detail}）')
            lines.append('')
        return lines

    # ---------- 打本执行层（深塔 / 矩阵 / 海墟） ----------
    def _guard_pc_only(self, label, allow_cloud=False):
        """手机投屏/远程串流拒绝启动；深塔显式放行云浏览器，矩阵和海墟仍拦截。"""
        from ok import og
        device_manager = getattr(og, 'device_manager', None)
        if device_manager is None:
            return
        if getattr(device_manager, 'stream_window_mode', False):
            raise RuntimeError(f'{label}远程串流模式暂不支持，请切回本地 PC 或云游戏设备')
        if getattr(device_manager, 'phone_mirror_mode', False) or getattr(
            device_manager, 'phone_mirror_engine_mode', False
        ):
            raise RuntimeError(f'{label}手机投屏模式暂不支持，请切回本地 PC 或云游戏设备')
        try:
            preferred = device_manager.get_preferred_device() or {}
            if str(preferred.get('device', '')).lower() == 'browser':
                if allow_cloud:
                    logger.info(f'{label}允许在云游戏浏览器设备上启动')
                    return
                raise RuntimeError(f'{label}执行层暂不支持云游戏，请切到本地 PC 客户端')
        except AttributeError:
            pass

    def _start_run_task(self, module_name, class_name, label, rehearsal_checkbox, allow_cloud=False):
        """从 executor 取打本 Task 实例启动。配队数据由任务自己读磁盘。"""
        from ok import og
        from ok.ui.qt.kit.feedback import show_toast
        from src.coco_battle import coco_battle_enabled
        if not coco_battle_enabled(None):
            show_toast(self.window(), 'COCO 战斗已关闭（设置 → COCO 战斗），自动打本不会启动',
                       title=f'{label}未启动', tone='warning')
            return
        try:
            import importlib
            module = importlib.import_module(module_name)
            task_class = getattr(module, class_name)
            executor = getattr(self, 'executor', None) or getattr(og, 'executor', None)
            if executor is None:
                raise RuntimeError('任务执行器还没准备好，请重启 ok-ww 再试')
            task = executor.get_task_by_class(task_class)
            if task is None:
                raise RuntimeError(f'自动{label}任务未注册，请重启 ok-ww 再试')
            self._guard_pc_only(label, allow_cloud=allow_cloud)
            task.config[task_class.CONFIG_REHEARSAL] = rehearsal_checkbox.isChecked()
            # 先保存，确保任务读到的是刚算出来的配队。
            self.save_all()
            from ok.ui.qt.tasks.tasks_page import start_task, stop_task, task_active
            if task_active(task):
                stop_task(task)
            else:
                start_task(task, self)
        except Exception as error:  # noqa: BLE001 界面层显示确切错误，不吞
            logger.error(f'自动{label}启动失败: {error}', exception=error)
            show_toast(self.window(), str(error), title=f'{label}启动失败', tone='danger')

    def start_tower(self):
        self._start_run_task(
            'coco_src.task.TowerTask', 'TowerTask', '深塔', self.tower_rehearsal,
            allow_cloud=True,
        )

    def start_matrix(self):
        self._start_run_task('coco_src.task.MatrixTask', 'MatrixTask', '终焉矩阵', self.matrix_rehearsal)

    def start_wastes(self):
        self._start_run_task('coco_src.task.WastesTask', 'WastesTask', '冥歌海墟', self.wastes_rehearsal)
