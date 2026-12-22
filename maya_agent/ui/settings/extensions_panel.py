"""Extensions tab — Agent Skills configuration (agentskills.io packages)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from maya_agent.core import skills_manager
from maya_agent.i18n import init_from_config, t
from maya_agent.ui.palette import COLOR_MUTED, COLOR_TEST_FAIL, COLOR_TEST_OK
from maya_agent.ui.qt_bind import QtCore, QtGui, QtWidgets
from maya_agent.ui.settings.config_defaults import ConfigDefaults
from maya_agent.ui.settings.form_helpers import SettingsFormMixin
from maya_agent.utils.config import get_config


class _ElidedLabel(QtWidgets.QLabel):
    """Single-line label that elides overflowing text (middle by default)."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = text or ""
        self._elide = QtCore.Qt.ElideMiddle
        self.setWordWrap(False)
        self.setText(self._full)

    def set_full_text(self, text: str) -> None:
        self._full = text or ""
        self._update_elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_elide()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._update_elide()

    def _update_elide(self) -> None:
        width = max(0, self.width())
        if width <= 0:
            return
        elided = self.fontMetrics().elidedText(self._full, self._elide, width)
        if elided != self.text():
            self.setText(elided)


class ExtensionsPanel(SettingsFormMixin, QtWidgets.QWidget):
    def __init__(self, parent=None, *, on_saved: Optional[Callable[..., None]] = None):
        super().__init__(parent)
        self.setObjectName("settingsPanel")
        self.cfg = get_config()
        self._on_saved = on_saved
        self._suppress_dirty = False
        self._baseline = None
        self._build()
        self._load()

    def _build(self) -> None:
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 6, 0, 0)
        outer.setSpacing(10)

        scroll, root = self._scroll_page()

        rules, rules_lay = self._section(
            t("rules.section"),
            t("rules.section_hint"),
        )
        rules_head = QtWidgets.QHBoxLayout()
        rules_head.setContentsMargins(0, 0, 0, 0)
        rules_head.setSpacing(6)
        self.user_rules_enabled = QtWidgets.QCheckBox(t("rules.enabled"))
        self.user_rules_enabled.setToolTip(t("rules.enabled_tip"))
        rules_head.addWidget(self.user_rules_enabled, 1)
        self.rules_new_btn = QtWidgets.QPushButton(t("rules.new"))
        self.rules_new_btn.setObjectName("rulesListBtn")
        self.rules_new_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.rules_new_btn.clicked.connect(self._rules_new)
        self.rules_refresh_btn = QtWidgets.QPushButton(t("rules.refresh"))
        self.rules_refresh_btn.setObjectName("rulesListBtn")
        self.rules_refresh_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.rules_refresh_btn.clicked.connect(self._rules_reload)
        self.rules_open_btn = QtWidgets.QPushButton(t("rules.open_dir"))
        self.rules_open_btn.setObjectName("rulesListBtn")
        self.rules_open_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.rules_open_btn.clicked.connect(self._rules_open_dir)
        rules_head.addWidget(self.rules_new_btn, 0)
        rules_head.addWidget(self.rules_refresh_btn, 0)
        rules_head.addWidget(self.rules_open_btn, 0)
        rules_lay.addLayout(rules_head)

        self.rules_list = QtWidgets.QListWidget()
        self.rules_list.setObjectName("rulesList")
        self.rules_list.setMinimumHeight(100)
        self.rules_list.setMaximumHeight(160)
        self.rules_list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.rules_list.currentItemChanged.connect(self._on_rule_selected)
        rules_lay.addWidget(self.rules_list)

        self._rules_status = QtWidgets.QLabel("")
        self._rules_status.setObjectName("settingsSectionHint")
        self._rules_status.setWordWrap(True)
        rules_lay.addWidget(self._rules_status)

        self.rules_title_edit = QtWidgets.QLineEdit()
        self.rules_title_edit.setMinimumHeight(30)
        self.rules_title_edit.setPlaceholderText(t("rules.title_ph"))
        self.rules_title_edit.textChanged.connect(self._on_rule_editor_changed)
        rules_lay.addWidget(self.rules_title_edit)
        self.rules_content_edit = QtWidgets.QPlainTextEdit()
        self.rules_content_edit.setObjectName("rulesEditor")
        self.rules_content_edit.setMinimumHeight(120)
        self.rules_content_edit.setPlaceholderText(t("rules.content_ph"))
        self.rules_content_edit.textChanged.connect(self._on_rule_editor_changed)
        rules_lay.addWidget(self.rules_content_edit)
        self.rules_file_hint = QtWidgets.QLabel(t("rules.file_readonly"))
        self.rules_file_hint.setObjectName("settingsSectionHint")
        self.rules_file_hint.setWordWrap(True)
        self.rules_file_hint.hide()
        rules_lay.addWidget(self.rules_file_hint)
        save_row = QtWidgets.QHBoxLayout()
        save_row.addStretch(1)
        self.rules_save_btn = QtWidgets.QPushButton(t("rules.save"))
        self.rules_save_btn.setObjectName("secondaryBtn")
        self.rules_save_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.rules_save_btn.setMinimumHeight(28)
        self.rules_save_btn.clicked.connect(self._rules_save_current)
        save_row.addWidget(self.rules_save_btn)
        rules_lay.addLayout(save_row)
        root.addWidget(rules)

        self._rules_by_id = {}
        self._current_rule_id = None
        self._loading_rule = False

        skills, skills_lay = self._section(
            t("extensions.skills.section"),
            t("extensions.skills.section_hint"),
        )
        self.skills_enabled = QtWidgets.QCheckBox(t("extensions.skills.enabled"))
        self.skills_enabled.setToolTip(t("extensions.skills.enabled_tip"))
        skills_lay.addWidget(self.skills_enabled)

        list_head = QtWidgets.QHBoxLayout()
        list_head.setContentsMargins(0, 4, 0, 0)
        list_head.setSpacing(6)
        list_label = QtWidgets.QLabel(t("extensions.skills.list"))
        list_label.setObjectName("settingsFieldLabel")
        list_head.addWidget(list_label, 1)
        self.skills_dir_open = QtWidgets.QPushButton(t("extensions.skills.open_dir"))
        self.skills_dir_open.setObjectName("skillsListBtn")
        self.skills_dir_open.setCursor(QtCore.Qt.PointingHandCursor)
        self.skills_dir_open.clicked.connect(self._open_skills_dir)
        list_head.addWidget(self.skills_dir_open, 0)
        self.skills_refresh_btn = QtWidgets.QPushButton(t("extensions.skills.refresh"))
        self.skills_refresh_btn.setObjectName("skillsListBtn")
        self.skills_refresh_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.skills_refresh_btn.clicked.connect(self._refresh_skills_list)
        list_head.addWidget(self.skills_refresh_btn, 0)
        skills_lay.addLayout(list_head)

        self.skills_list = QtWidgets.QListWidget()
        self.skills_list.setObjectName("skillsList")
        self.skills_list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.skills_list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.skills_list.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.skills_list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.skills_list.setSpacing(2)
        self.skills_list.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed
        )
        self.skills_list.setToolTip(t("extensions.skills.list_tip"))
        self.skills_list.itemDoubleClicked.connect(self._on_skill_double_clicked)
        self.skills_list.currentItemChanged.connect(self._on_skill_selection_changed)
        self.skills_list.installEventFilter(self)
        self.skills_list.viewport().installEventFilter(self)
        skills_lay.addWidget(self.skills_list)
        self._fitting_skills_list = False

        self.skills_status = QtWidgets.QLabel("")
        self.skills_status.setObjectName("testConnStatus")
        self.skills_status.setWordWrap(True)
        skills_lay.addWidget(self.skills_status)

        preview_head = QtWidgets.QHBoxLayout()
        preview_head.setContentsMargins(0, 4, 0, 0)
        preview_head.setSpacing(8)
        preview_label = QtWidgets.QLabel(t("extensions.skills.preview"))
        preview_label.setObjectName("settingsFieldLabel")
        preview_head.addWidget(preview_label, 1)
        self.skills_mode_md_btn = QtWidgets.QPushButton(t("extensions.skills.mode_markdown"))
        self.skills_mode_md_btn.setObjectName("skillsModeBtn")
        self.skills_mode_md_btn.setCheckable(True)
        self.skills_mode_md_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.skills_mode_md_btn.setMinimumHeight(28)
        self.skills_mode_md_btn.clicked.connect(
            lambda: self._set_skill_preview_mode("markdown")
        )
        preview_head.addWidget(self.skills_mode_md_btn, 0)
        self.skills_mode_preview_btn = QtWidgets.QPushButton(
            t("extensions.skills.mode_preview")
        )
        self.skills_mode_preview_btn.setObjectName("skillsModeBtn")
        self.skills_mode_preview_btn.setCheckable(True)
        self.skills_mode_preview_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.skills_mode_preview_btn.setMinimumHeight(28)
        self.skills_mode_preview_btn.clicked.connect(
            lambda: self._set_skill_preview_mode("preview")
        )
        preview_head.addWidget(self.skills_mode_preview_btn, 0)
        skills_lay.addLayout(preview_head)

        self.skills_preview_stack = QtWidgets.QStackedWidget()
        self.skills_preview_stack.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed
        )
        self.skills_preview = QtWidgets.QPlainTextEdit()
        self.skills_preview.setObjectName("skillsPreview")
        self.skills_preview.setReadOnly(True)
        self.skills_preview.setPlaceholderText(t("extensions.skills.preview_empty"))
        self.skills_preview.setLineWrapMode(QtWidgets.QPlainTextEdit.WidgetWidth)
        self.skills_preview.textChanged.connect(self._on_skill_markdown_changed)
        self.skills_preview_view = QtWidgets.QTextBrowser()
        self.skills_preview_view.setObjectName("skillsPreviewHtml")
        self.skills_preview_view.setReadOnly(True)
        self.skills_preview_view.setOpenExternalLinks(True)
        for editor in (self.skills_preview, self.skills_preview_view):
            editor.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            editor.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
            editor.setSizePolicy(
                QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed
            )
            editor.installEventFilter(self)
            editor.viewport().installEventFilter(self)
            editor.document().contentsChanged.connect(self._fit_skill_preview_height)
        self.skills_preview_stack.addWidget(self.skills_preview)
        self.skills_preview_stack.addWidget(self.skills_preview_view)
        skills_lay.addWidget(self.skills_preview_stack)

        preview_actions = QtWidgets.QHBoxLayout()
        preview_actions.setContentsMargins(0, 2, 0, 0)
        preview_actions.setSpacing(8)
        preview_actions.addStretch(1)
        self.skills_restore_btn = QtWidgets.QPushButton(t("extensions.skills.restore"))
        self.skills_restore_btn.setObjectName("secondaryBtn")
        self.skills_restore_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.skills_restore_btn.setMinimumHeight(28)
        self.skills_restore_btn.clicked.connect(self._restore_skill_markdown)
        preview_actions.addWidget(self.skills_restore_btn, 0)
        self.skills_save_btn = QtWidgets.QPushButton(t("extensions.skills.save"))
        self.skills_save_btn.setObjectName("secondaryBtn")
        self.skills_save_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.skills_save_btn.setMinimumHeight(28)
        self.skills_save_btn.clicked.connect(self._save_skill_markdown)
        preview_actions.addWidget(self.skills_save_btn, 0)
        skills_lay.addLayout(preview_actions)
        self._fitting_skill_preview = False

        self._skill_md_path = None
        self._skill_md_saved = ""
        self._skill_md_dirty = False
        self._skill_list_name = ""
        self._loading_skill_md = False
        self._skill_preview_mode = "preview"
        self._set_skill_preview_mode("preview")

        root.addWidget(skills)
        self._stretch_end(root)
        outer.addWidget(scroll, 1)

        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(14, 0, 14, 10)
        foot.setSpacing(10)
        self.save_hint = QtWidgets.QLabel(t("settings.autosave_hint"))
        self.save_hint.setObjectName("settingsAutosaveHint")
        self.save_hint.setWordWrap(True)
        foot.addWidget(self.save_hint, 1)
        self.reset_btn = QtWidgets.QPushButton(t("extensions.reset"))
        self.reset_btn.setObjectName("secondaryBtn")
        self.reset_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.reset_btn.setMinimumHeight(30)
        self.reset_btn.clicked.connect(self._restore_defaults)
        foot.addWidget(self.reset_btn, 0)
        outer.addLayout(foot)

        self._autosave_timer = QtCore.QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(450)
        self._autosave_timer.timeout.connect(self._autosave_now)
        self._wire_dirty_tracking()
        self._apply_no_wheel()

    def _set_status(self, text: str, kind: str = "") -> None:
        self.skills_status.setText(text or "")
        colors = {
            "ok": COLOR_TEST_OK,
            "fail": COLOR_TEST_FAIL,
            "info": COLOR_MUTED,
        }
        color = colors.get(kind, COLOR_MUTED)
        self.skills_status.setStyleSheet(
            f"QLabel#testConnStatus {{ color: {color}; font-size: 12px; "
            f"background: transparent; border: none; padding: 0; }}"
        )

    def _snapshot(self) -> tuple:
        return (
            bool(self.user_rules_enabled.isChecked()),
            bool(self.skills_enabled.isChecked()),
        )

    def _mark_clean(self) -> None:
        self._baseline = self._snapshot()
        self.save_hint.setText(t("settings.autosave_hint"))

    def _schedule_autosave(self, *_args) -> None:
        if self._suppress_dirty or self._baseline is None:
            return
        if self._snapshot() == self._baseline:
            self.save_hint.setText(t("settings.autosave_hint"))
            return
        self.save_hint.setText(t("settings.saving"))
        self._autosave_timer.start()

    def _autosave_now(self) -> None:
        if self._suppress_dirty or self._baseline is None:
            return
        if self._snapshot() == self._baseline:
            self.save_hint.setText(t("settings.autosave_hint"))
            return
        self._save()

    def _wire_dirty_tracking(self) -> None:
        self.user_rules_enabled.toggled.connect(self._schedule_autosave)
        self.skills_enabled.toggled.connect(self._schedule_autosave)

    def _load(self) -> None:
        self._suppress_dirty = True
        try:
            if self._autosave_timer.isActive():
                self._autosave_timer.stop()
            self.user_rules_enabled.setChecked(
                bool(self.cfg.get("agent.user_rules_enabled", True))
            )
            self.skills_enabled.setChecked(
                bool(self.cfg.get("agent.skills_enabled", True))
            )
            self._rules_reload(select_id=self._current_rule_id)
            self._refresh_skills_list(notify=False)
        finally:
            self._suppress_dirty = False
        self._mark_clean()

    def reload_from_config(self) -> None:
        self.cfg.reload()
        self._load()

    def _save(self) -> None:
        self.cfg.set(
            "agent.user_rules_enabled",
            bool(self.user_rules_enabled.isChecked()),
        )
        self.cfg.set("agent.skills_enabled", bool(self.skills_enabled.isChecked()))
        self.cfg.save_user()
        self._mark_clean()
        skills_manager.reload_skills()
        self._refresh_skills_list(notify=False)
        self._notify_skills_changed()
        self._notify_rules_changed()
        self.save_hint.setText(t("settings.saved"))

    def _restore_defaults(self) -> None:
        reply = QtWidgets.QMessageBox.question(
            self,
            t("extensions.reset_title"),
            t("extensions.reset_body"),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if reply != QtWidgets.QMessageBox.Yes:
            return
        if self._autosave_timer.isActive():
            self._autosave_timer.stop()
        defaults = ConfigDefaults.load()
        self.cfg.set(
            "agent.user_rules_enabled",
            defaults.get("user_rules_enabled", True),
        )
        self.cfg.set(
            "agent.skills_enabled",
            defaults.get("skills_enabled", True),
        )
        self.cfg.save_user()
        skills_manager.reload_skills()
        self._load()
        self._notify_skills_changed()
        self._notify_rules_changed()

    def _open_skills_dir(self) -> None:
        if self._snapshot() != self._baseline:
            self._save()
        try:
            path = skills_manager.ensure_skills_dir()
            QtGui.QDesktopServices.openUrl(
                QtCore.QUrl.fromLocalFile(str(path.resolve()))
            )
            self._set_status(
                t("extensions.skills.opened_dir", path=str(path)),
                "info",
            )
        except Exception as e:
            self._set_status(str(e), "fail")

    def _make_skill_row(
        self,
        *,
        name: str,
        path_full: str,
        description: str,
        manual: bool,
        unsaved: bool = False,
    ) -> QtWidgets.QWidget:
        """List row: title left, optional badges, absolute path right (elided)."""
        row = QtWidgets.QWidget(self.skills_list)
        row.setObjectName("skillsListRow")
        row.setProperty("skill_name", name)
        row.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed
        )
        lay = QtWidgets.QHBoxLayout(row)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(12)

        title = QtWidgets.QLabel(name, row)
        title.setObjectName("skillsListTitle")
        title.setWordWrap(False)
        title.setSizePolicy(
            QtWidgets.QSizePolicy.Maximum, QtWidgets.QSizePolicy.Preferred
        )
        lay.addWidget(title, 0, QtCore.Qt.AlignVCenter)

        if manual:
            badge = QtWidgets.QLabel(t("extensions.skills.manual"), row)
            badge.setObjectName("skillsListBadge")
            badge.setAlignment(QtCore.Qt.AlignCenter)
            lay.addWidget(badge, 0, QtCore.Qt.AlignVCenter)

        unsaved_badge = QtWidgets.QLabel(t("extensions.skills.badge_unsaved"), row)
        unsaved_badge.setObjectName("skillsBadgeUnsaved")
        unsaved_badge.setAlignment(QtCore.Qt.AlignCenter)
        unsaved_badge.setVisible(bool(unsaved))
        lay.addWidget(unsaved_badge, 0, QtCore.Qt.AlignVCenter)

        # Path fills remaining width; text stays right-aligned and middle-elided.
        path_lab = _ElidedLabel(path_full, row)
        path_lab.setObjectName("skillsListPath")
        path_lab.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        path_lab.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred
        )
        path_lab.setMinimumWidth(120)
        lay.addWidget(path_lab, 1, QtCore.Qt.AlignVCenter)

        tip_parts = []
        if description:
            tip_parts.append(description)
        tip_parts.append(path_full)
        tip_parts.append(t("extensions.skills.dblclick_tip"))
        tip = "\n".join(tip_parts)
        row.setToolTip(tip)
        title.setToolTip(tip)
        path_lab.setToolTip(tip)
        unsaved_badge.setToolTip(tip)
        return row

    def _find_skill_row(self, name: str):
        key = str(name or "")
        if not key:
            return None
        for i in range(self.skills_list.count()):
            item = self.skills_list.item(i)
            if item is None:
                continue
            if str(item.data(QtCore.Qt.UserRole) or "") == key:
                return self.skills_list.itemWidget(item)
        return None

    def _current_dirty_skill_name(self) -> str:
        if not self._skill_md_dirty or self._skill_md_path is None:
            return ""
        return str(self._skill_list_name or "")

    def _refresh_skill_unsaved_badges(self) -> None:
        dirty_name = self._current_dirty_skill_name()
        for i in range(self.skills_list.count()):
            item = self.skills_list.item(i)
            if item is None:
                continue
            row = self.skills_list.itemWidget(item)
            if row is None:
                continue
            badge = row.findChild(QtWidgets.QLabel, "skillsBadgeUnsaved")
            if badge is not None:
                badge.setVisible(False)
        if not dirty_name:
            return
        row = self._find_skill_row(dirty_name)
        if row is None:
            return
        badge = row.findChild(QtWidgets.QLabel, "skillsBadgeUnsaved")
        if badge is not None:
            badge.setVisible(True)

    def _sync_skill_row_widths(self) -> None:
        """Make item widgets span the list viewport so the path stays visible."""
        viewport = self.skills_list.viewport()
        if viewport is None:
            return
        width = max(0, int(viewport.width()) - 4)
        if width <= 0:
            self._fit_skills_list_height()
            return
        for i in range(self.skills_list.count()):
            item = self.skills_list.item(i)
            if item is None:
                continue
            row = self.skills_list.itemWidget(item)
            height = 34
            if row is not None:
                hint = row.sizeHint()
                if hint.isValid() and hint.height() > 0:
                    height = max(34, int(hint.height()))
                row.setFixedWidth(width)
            item.setSizeHint(QtCore.QSize(width, height))
        self._fit_skills_list_height()

    def _fit_skills_list_height(self) -> None:
        """Grow the skill list to every row so it does not scroll inside."""
        lst = getattr(self, "skills_list", None)
        if lst is None or getattr(self, "_fitting_skills_list", False):
            return
        self._fitting_skills_list = True
        try:
            count = lst.count()
            frame = int(lst.frameWidth() or 0) * 2
            chrome = max(frame, int(lst.height() or 0) - int(lst.viewport().height() or 0))
            if count <= 0:
                height = max(48, chrome + 16)
            else:
                lst.scrollToTop()
                rows = 0
                spacing = int(lst.spacing() or 0)
                for i in range(count):
                    row_h = int(lst.sizeHintForRow(i) or 0)
                    if row_h <= 0:
                        item = lst.item(i)
                        hint = item.sizeHint() if item is not None else None
                        row_h = int(hint.height()) if hint is not None and hint.isValid() else 34
                    rows += max(34, row_h)
                rows += spacing * max(0, count + 1)
                # QSS padding is 4px on each side; keep a couple of pixels of slack.
                height = rows + chrome + 10
                last = lst.item(count - 1)
                if last is not None:
                    rect = lst.visualItemRect(last)
                    if rect.isValid() and rect.bottom() > 0:
                        height = max(height, int(rect.bottom()) + 1 + chrome + 6)
            height = max(48, height)
            if lst.height() != height:
                lst.setFixedHeight(height)
            bar = lst.verticalScrollBar()
            if bar is not None:
                bar.setValue(0)
        finally:
            self._fitting_skills_list = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_skill_row_widths()
        self._fit_skill_preview_height()

    def eventFilter(self, obj, event):
        if obj in (self.skills_list, self.skills_list.viewport()) and event.type() in (
            QtCore.QEvent.Resize,
            QtCore.QEvent.Show,
        ):
            QtCore.QTimer.singleShot(0, self._sync_skill_row_widths)
        if event.type() == QtCore.QEvent.Wheel and self._is_skill_list_target(obj):
            from maya_agent.ui.qt_wheel import redirect_wheel_to_parent_scroll

            if redirect_wheel_to_parent_scroll(self.skills_list, event):
                return True
        if event.type() == QtCore.QEvent.Wheel and self._is_skill_preview_target(obj):
            from maya_agent.ui.qt_wheel import redirect_wheel_to_parent_scroll

            if redirect_wheel_to_parent_scroll(self.skills_preview_stack, event):
                return True
        return super().eventFilter(obj, event)

    def _is_skill_list_target(self, obj) -> bool:
        lst = getattr(self, "skills_list", None)
        if lst is None:
            return False
        return obj is lst or obj is lst.viewport()

    def _is_skill_preview_target(self, obj) -> bool:
        editors = (
            getattr(self, "skills_preview", None),
            getattr(self, "skills_preview_view", None),
        )
        for editor in editors:
            if editor is None:
                continue
            if obj is editor or obj is editor.viewport():
                return True
        return False

    def _fit_skill_preview_height(self) -> None:
        """Grow the preview to the full document so it does not scroll inside."""
        if getattr(self, "_fitting_skill_preview", False):
            return
        stack = getattr(self, "skills_preview_stack", None)
        if stack is None:
            return
        editor = stack.currentWidget()
        if editor is None:
            return
        self._fitting_skill_preview = True
        try:
            width = int(stack.width() or 0)
            if width < 80:
                width = max(80, int(self.width() or 0) - 80)
            frame = int(editor.frameWidth() or 0) * 2
            doc = editor.document()
            text_width = max(40, width - frame - 8)
            doc.setTextWidth(text_width)
            doc_h = self._editor_document_pixel_height(editor)
            margins = editor.contentsMargins()
            height = doc_h + frame + int(margins.top()) + int(margins.bottom()) + 12
            height = max(48, height)
            if editor.height() != height:
                editor.setFixedHeight(height)
            if stack.height() != height:
                stack.setFixedHeight(height)
            bar = editor.verticalScrollBar()
            if bar is not None:
                bar.setValue(0)
        finally:
            self._fitting_skill_preview = False

    def _editor_document_pixel_height(self, editor) -> int:
        """Return document height in pixels.

        QPlainTextEdit reports document size in line counts, not pixels.
        """
        doc = editor.document()
        if isinstance(editor, QtWidgets.QPlainTextEdit):
            layout = doc.documentLayout()
            height = 0.0
            block = doc.firstBlock()
            while block.isValid():
                try:
                    height += float(layout.blockBoundingRect(block).height())
                except Exception:
                    height += float(editor.fontMetrics().lineSpacing())
                block = block.next()
            try:
                height += float(doc.documentMargin()) * 2.0
            except Exception:
                pass
            return max(1, int(height + 0.5))
        return max(1, int(doc.size().height()))

    def _refresh_skills_list(self, notify: bool = True) -> None:
        if not self._confirm_skill_md_leave():
            return
        previous = ""
        current = self.skills_list.currentItem()
        if current is not None:
            previous = str(current.data(QtCore.Qt.UserRole) or "")
        self.skills_list.clear()
        self._clear_skill_preview()
        try:
            if self._baseline is not None and self._snapshot() != self._baseline:
                self.cfg.set(
                    "agent.skills_enabled",
                    bool(self.skills_enabled.isChecked()),
                )
                self.cfg.save_user()
                self._mark_clean()
            skills_manager.reload_skills()
            skills = skills_manager.discover_skills(force_reload=True)
        except Exception as e:
            self._set_status(str(e), "fail")
            return

        viewport = self.skills_list.viewport()
        row_width = max(200, int(viewport.width()) - 4) if viewport else 200

        for s in skills:
            path_full = str(s.path).replace("\\", "/")
            item = QtWidgets.QListWidgetItem()
            item.setData(QtCore.Qt.UserRole, s.name)
            item.setData(QtCore.Qt.UserRole + 1, path_full)
            row = self._make_skill_row(
                name=s.name,
                path_full=path_full,
                description=s.description or "",
                manual=bool(s.disable_model_invocation),
                unsaved=bool(self._current_dirty_skill_name() == s.name),
            )
            item.setSizeHint(QtCore.QSize(row_width, 34))
            self.skills_list.addItem(item)
            self.skills_list.setItemWidget(item, row)
            row.setFixedWidth(row_width)

        self._fit_skills_list_height()
        QtCore.QTimer.singleShot(0, self._sync_skill_row_widths)

        count = len(skills)
        root_text = skills_manager.skills_root_display()
        self._set_status(
            t("extensions.skills.status", count=count, path=root_text),
            "ok" if count else "info",
        )
        self._restore_skill_selection(previous)
        if notify:
            self._notify_skills_changed()

    def _clear_skill_preview(self) -> None:
        self._skill_md_path = None
        self._skill_md_saved = ""
        self._skill_md_dirty = False
        self._skill_list_name = ""
        self._refresh_skill_unsaved_badges()
        self._loading_skill_md = True
        try:
            preview = getattr(self, "skills_preview", None)
            if preview is not None:
                preview.clear()
                preview.setPlaceholderText(t("extensions.skills.preview_empty"))
                preview.setReadOnly(True)
            view = getattr(self, "skills_preview_view", None)
            if view is not None:
                view.clear()
        finally:
            self._loading_skill_md = False
        self._sync_skill_save_btn()

    def _restore_skill_selection(self, previous_name: str) -> None:
        target_row = -1
        if previous_name:
            for i in range(self.skills_list.count()):
                item = self.skills_list.item(i)
                if (
                    item is not None
                    and str(item.data(QtCore.Qt.UserRole) or "") == previous_name
                ):
                    target_row = i
                    break
        if target_row < 0 and self.skills_list.count() > 0:
            target_row = 0
        if target_row >= 0:
            self.skills_list.setCurrentRow(target_row)
        else:
            self._clear_skill_preview()

    def _on_skill_selection_changed(self, current, previous=None) -> None:
        current_name = ""
        if current is not None:
            current_name = str(current.data(QtCore.Qt.UserRole) or "")
        loaded_name = ""
        if self._skill_md_path is not None:
            loaded_name = self._skill_md_path.parent.name
        if current_name and current_name == loaded_name and not self._skill_md_dirty:
            return
        if self._skill_md_dirty and previous is not None:
            if not self._confirm_skill_md_leave():
                self.skills_list.blockSignals(True)
                self.skills_list.setCurrentItem(previous)
                self.skills_list.blockSignals(False)
                return
        if current is None:
            self._clear_skill_preview()
            return
        self._load_skill_markdown(current)

    def _resolve_skill_md_path(self, item) -> Optional[Path]:
        if item is None:
            return None
        name = str(item.data(QtCore.Qt.UserRole) or "")
        info = skills_manager.get_skill(name) if name else None
        if info is not None:
            return Path(info.skill_md_path)
        path_text = item.data(QtCore.Qt.UserRole + 1)
        if path_text:
            candidate = Path(str(path_text)) / "SKILL.md"
            if candidate.is_file():
                return candidate
            alt = Path(str(path_text)) / "skill.md"
            if alt.is_file():
                return alt
        return None

    def _load_skill_markdown(self, item) -> None:
        md_path = self._resolve_skill_md_path(item)
        name = str(item.data(QtCore.Qt.UserRole) or "") if item is not None else ""
        if md_path is None or not md_path.is_file():
            self._clear_skill_preview()
            fail = t("extensions.skills.preview_fail", error=name or "SKILL.md")
            self.skills_preview.setPlainText(fail)
            self.skills_preview_view.setPlainText(fail)
            return
        try:
            text = md_path.read_text(encoding="utf-8")
        except OSError as e:
            self._clear_skill_preview()
            fail = t("extensions.skills.preview_fail", error=str(e))
            self.skills_preview.setPlainText(fail)
            self.skills_preview_view.setPlainText(fail)
            return
        self._skill_md_path = md_path
        self._skill_md_saved = text
        self._skill_md_dirty = False
        self._skill_list_name = name
        self._refresh_skill_unsaved_badges()
        self._loading_skill_md = True
        try:
            self.skills_preview.setPlainText(text)
        finally:
            self._loading_skill_md = False
        self._render_skill_preview_html(text)
        self._apply_skill_editor_mode()
        self._sync_skill_save_btn()
        self._fit_skill_preview_height()

    def _skill_markdown_text(self) -> str:
        return self.skills_preview.toPlainText()

    def _on_skill_markdown_changed(self) -> None:
        if self._loading_skill_md or self._skill_md_path is None:
            return
        if self._skill_preview_mode != "markdown":
            return
        self._skill_md_dirty = self._skill_markdown_text() != self._skill_md_saved
        self._sync_skill_save_btn()
        self._refresh_skill_unsaved_badges()

    def _set_skill_preview_mode(self, mode: str) -> None:
        mode = "markdown" if mode == "markdown" else "preview"
        self._skill_preview_mode = mode
        self.skills_mode_md_btn.setChecked(mode == "markdown")
        self.skills_mode_preview_btn.setChecked(mode == "preview")
        if mode == "preview":
            self._render_skill_preview_html(self._skill_markdown_text())
            self.skills_preview_stack.setCurrentWidget(self.skills_preview_view)
        else:
            self.skills_preview_stack.setCurrentWidget(self.skills_preview)
        self._apply_skill_editor_mode()
        self._sync_skill_save_btn()
        self._fit_skill_preview_height()
        QtCore.QTimer.singleShot(0, self._fit_skill_preview_height)

    def _apply_skill_editor_mode(self) -> None:
        editable = (
            self._skill_preview_mode == "markdown" and self._skill_md_path is not None
        )
        self.skills_preview.setReadOnly(not editable)

    def _sync_skill_save_btn(self) -> None:
        dirty = bool(self._skill_md_dirty and self._skill_md_path is not None)
        save_btn = getattr(self, "skills_save_btn", None)
        if save_btn is not None:
            save_btn.setEnabled(dirty)
        restore_btn = getattr(self, "skills_restore_btn", None)
        if restore_btn is not None:
            restore_btn.setEnabled(dirty)

    def _restore_skill_markdown(self, *_args) -> None:
        if self._skill_md_path is None or not self._skill_md_dirty:
            return
        text = self._skill_md_saved
        self._loading_skill_md = True
        try:
            self.skills_preview.setPlainText(text)
        finally:
            self._loading_skill_md = False
        self._skill_md_dirty = False
        self._render_skill_preview_html(text)
        self._sync_skill_save_btn()
        self._refresh_skill_unsaved_badges()
        self._fit_skill_preview_height()

    def _render_skill_preview_html(self, text: str) -> None:
        view = getattr(self, "skills_preview_view", None)
        if view is None:
            return
        raw = text or ""
        if not raw.strip():
            view.setHtml(
                '<p style="color:#8a8a93;">'
                + t("extensions.skills.preview_empty")
                + "</p>"
            )
            self._fit_skill_preview_height()
            return
        view.setHtml(self._skill_md_to_preview_html(raw))
        self._fit_skill_preview_height()

    def _skill_md_to_preview_html(self, text: str) -> str:
        from maya_agent.ui import chat_format

        try:
            frontmatter, body = skills_manager.parse_skill_md(text)
        except ValueError:
            return chat_format.markdown_to_html(text)

        rows = []
        for key in (
            "name",
            "description",
            "license",
            "compatibility",
            "allowed-tools",
            "disable-model-invocation",
        ):
            if key not in frontmatter or frontmatter.get(key) in (None, ""):
                continue
            value = frontmatter.get(key)
            rows.append((key, value))
        metadata = frontmatter.get("metadata")
        if isinstance(metadata, dict):
            for mk, mv in metadata.items():
                rows.append((f"metadata.{mk}", mv))
        elif metadata not in (None, ""):
            rows.append(("metadata", metadata))

        parts = []
        if rows:
            html_rows = []
            for key, value in rows:
                if isinstance(value, (list, tuple)):
                    shown = ", ".join(str(x) for x in value)
                else:
                    shown = str(value)
                html_rows.append(
                    "<tr>"
                    f'<td style="padding:4px 10px 4px 0;color:#8a8a93;white-space:nowrap;'
                    f'vertical-align:top;">{chat_format.escape(str(key))}</td>'
                    f'<td style="padding:4px 0;color:#e8e8ea;">{chat_format.escape(shown)}</td>'
                    "</tr>"
                )
            parts.append(
                '<table width="100%" cellspacing="0" cellpadding="0" '
                'style="margin:0 0 10px 0;">'
                + "".join(html_rows)
                + "</table>"
            )
        parts.append(chat_format.markdown_to_html(body or ""))
        return "".join(parts)

    def _confirm_skill_md_leave(self) -> bool:
        if not self._skill_md_dirty:
            return True
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle(t("extensions.skills.unsaved_title"))
        box.setText(t("extensions.skills.unsaved_body"))
        save_btn = box.addButton(
            t("extensions.skills.unsaved_save"), QtWidgets.QMessageBox.AcceptRole
        )
        discard_btn = box.addButton(
            t("extensions.skills.unsaved_discard"), QtWidgets.QMessageBox.DestructiveRole
        )
        cancel_btn = box.addButton(
            t("extensions.skills.unsaved_cancel"), QtWidgets.QMessageBox.RejectRole
        )
        box.setDefaultButton(save_btn)
        box.exec_()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return self._save_skill_markdown()
        if clicked is discard_btn:
            self._skill_md_dirty = False
            self._refresh_skill_unsaved_badges()
            return True
        if clicked is cancel_btn:
            return False
        return False

    def _save_skill_markdown(self, *_args) -> bool:
        path = self._skill_md_path
        if path is None:
            return False
        text = self._skill_markdown_text()
        try:
            path.write_text(text, encoding="utf-8")
        except OSError as e:
            self._set_status(
                t("extensions.skills.save_fail", error=str(e)),
                "fail",
            )
            return False
        self._skill_md_saved = text
        self._skill_md_dirty = False
        self._sync_skill_save_btn()
        self._refresh_skill_unsaved_badges()
        try:
            skills_manager.reload_skills()
        except Exception:
            pass
        self._notify_skills_changed()
        self._set_status(t("extensions.skills.saved", path=str(path).replace("\\", "/")), "ok")
        self._refresh_skills_list(notify=False)
        return True

    def _on_skill_double_clicked(self, item) -> None:
        if item is None:
            return
        path_text = item.data(QtCore.Qt.UserRole + 1)
        if not path_text:
            name = item.data(QtCore.Qt.UserRole)
            info = skills_manager.get_skill(str(name or ""))
            path_text = str(info.path) if info else ""
        if not path_text:
            return
        try:
            path = Path(str(path_text))
            if not path.is_dir():
                self._set_status(
                    t("extensions.skills.open_fail", path=path_text),
                    "fail",
                )
                return
            QtGui.QDesktopServices.openUrl(
                QtCore.QUrl.fromLocalFile(str(path.resolve()))
            )
            self._set_status(
                t("extensions.skills.opened_dir", path=str(path)),
                "info",
            )
        except Exception as e:
            self._set_status(str(e), "fail")

    def _notify_skills_changed(self) -> None:
        if self._on_saved:
            try:
                self._on_saved(language_changed=False, skills_only=True)
            except TypeError:
                try:
                    self._on_saved(language_changed=False)
                except Exception:
                    pass
            except Exception:
                pass

    def _set_rules_status(self, text: str) -> None:
        label = getattr(self, "_rules_status", None)
        if label is not None:
            label.setText(text or "")

    def _make_rule_row_widget(
        self,
        rid: str,
        label: str,
        *,
        enabled: bool,
        can_edit: bool,
        unsaved: bool = False,
    ):
        """List row: enable + title + status badges + delete (UI rules only)."""
        row = QtWidgets.QWidget(self.rules_list)
        row.setObjectName("rulesListRow")
        row.setProperty("rule_id", rid)
        lay = QtWidgets.QHBoxLayout(row)
        lay.setContentsMargins(8, 0, 6, 0)
        lay.setSpacing(6)
        enable_cb = QtWidgets.QCheckBox(row)
        enable_cb.setObjectName("rulesRowEnableCb")
        enable_cb.setToolTip(t("rules.item_enabled"))
        enable_cb.setChecked(bool(enabled))
        enable_cb.setEnabled(can_edit)
        enable_cb.setCursor(
            QtCore.Qt.PointingHandCursor if can_edit else QtCore.Qt.ArrowCursor
        )
        if can_edit:
            enable_cb.toggled.connect(
                lambda checked, rule_id=rid: self._on_rule_enabled_toggled(
                    rule_id, checked
                )
            )
        lay.addWidget(enable_cb, 0, QtCore.Qt.AlignVCenter)
        title_lab = QtWidgets.QLabel(label, row)
        title_lab.setObjectName("rulesListTitle")
        title_lab.setWordWrap(False)
        title_lab.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred
        )
        lay.addWidget(title_lab, 1, QtCore.Qt.AlignVCenter)

        inactive_badge = QtWidgets.QLabel(t("rules.badge_inactive"), row)
        inactive_badge.setObjectName("rulesBadgeInactive")
        inactive_badge.setAlignment(QtCore.Qt.AlignCenter)
        inactive_badge.setVisible(not bool(enabled))
        lay.addWidget(inactive_badge, 0, QtCore.Qt.AlignVCenter)

        unsaved_badge = QtWidgets.QLabel(t("rules.badge_unsaved"), row)
        unsaved_badge.setObjectName("rulesBadgeUnsaved")
        unsaved_badge.setAlignment(QtCore.Qt.AlignCenter)
        unsaved_badge.setVisible(bool(unsaved) and can_edit)
        lay.addWidget(unsaved_badge, 0, QtCore.Qt.AlignVCenter)

        del_btn = QtWidgets.QPushButton("\u00d7", row)
        del_btn.setObjectName("rulesRowDeleteBtn")
        del_btn.setFixedSize(22, 22)
        del_btn.setCursor(QtCore.Qt.PointingHandCursor)
        del_btn.setToolTip(t("rules.delete"))
        del_btn.setFlat(True)
        del_btn.setAutoDefault(False)
        del_btn.setDefault(False)
        del_btn.setFocusPolicy(QtCore.Qt.NoFocus)
        del_btn.setVisible(can_edit)
        del_btn.setEnabled(can_edit)
        if can_edit:
            del_btn.clicked.connect(
                lambda _checked=False, rule_id=rid: self._rules_delete(rule_id)
            )
        lay.addWidget(del_btn, 0, QtCore.Qt.AlignVCenter)
        return row

    def _find_rule_row(self, rule_id: str):
        rid = str(rule_id or "")
        if not rid:
            return None
        for i in range(self.rules_list.count()):
            item = self.rules_list.item(i)
            if item is None:
                continue
            if str(item.data(QtCore.Qt.UserRole) or "") == rid:
                return self.rules_list.itemWidget(item)
        return None

    def _is_rule_unsaved(self, rule_id: str) -> bool:
        rid = str(rule_id or "")
        if not rid or rid != self._current_rule_id or self._loading_rule:
            return False
        rule = self._rules_by_id.get(rid) or {}
        if str(rule.get("source") or "ui") == "file":
            return False
        saved_title = str(rule.get("title") or "").strip()
        saved_content = str(rule.get("content") or "")
        cur_title = self.rules_title_edit.text().strip()
        cur_content = self.rules_content_edit.toPlainText()
        return cur_title != saved_title or cur_content != saved_content

    def _refresh_rule_badges(self, rule_id: str = "") -> None:
        rid = str(rule_id or self._current_rule_id or "")
        row = self._find_rule_row(rid)
        if row is None:
            return
        rule = self._rules_by_id.get(rid) or {}
        enabled = bool(rule.get("enabled", True))
        can_edit = str(rule.get("source") or "ui") != "file"
        inactive = row.findChild(QtWidgets.QLabel, "rulesBadgeInactive")
        unsaved = row.findChild(QtWidgets.QLabel, "rulesBadgeUnsaved")
        if inactive is not None:
            inactive.setVisible(not enabled)
        if unsaved is not None:
            unsaved.setVisible(can_edit and self._is_rule_unsaved(rid))

    def _on_rule_editor_changed(self, *_args) -> None:
        if self._loading_rule or not self._current_rule_id:
            return
        self._refresh_rule_badges(self._current_rule_id)

    def _rules_reload(self, *_args, select_id=None) -> None:
        from maya_agent.core.rules_manager import get_all_rules, reload_rules

        reload_rules()
        rules = get_all_rules(force_reload=True)
        self._rules_by_id = {str(r.get("id")): r for r in rules}
        keep = select_id if select_id else self._current_rule_id
        self.rules_list.blockSignals(True)
        self.rules_list.clear()
        select_row = -1
        for i, rule in enumerate(rules):
            rid = str(rule.get("id") or "")
            title = str(rule.get("title") or t("rules.untitled")).strip() or t(
                "rules.untitled"
            )
            source = str(rule.get("source") or "ui")
            tag = t("rules.source_file") if source == "file" else t("rules.source_ui")
            enabled = bool(rule.get("enabled", True))
            can_edit = source != "file"
            label = f"{title}  [{tag}]"
            item = QtWidgets.QListWidgetItem()
            item.setData(QtCore.Qt.UserRole, rid)
            item.setSizeHint(QtCore.QSize(0, 32))
            self.rules_list.addItem(item)
            row = self._make_rule_row_widget(
                rid,
                label,
                enabled=enabled,
                can_edit=can_edit,
                unsaved=False,
            )
            self.rules_list.setItemWidget(item, row)
            if keep and rid == keep:
                select_row = i
        self.rules_list.blockSignals(False)
        if select_row < 0 and self.rules_list.count() > 0:
            select_row = 0
        if select_row >= 0:
            self.rules_list.setCurrentRow(select_row)
        else:
            self._current_rule_id = None
            self._clear_rule_editor()
        if not rules:
            self._set_rules_status(t("rules.empty_hint"))
        else:
            self._set_rules_status("")

    def _clear_rule_editor(self) -> None:
        self._loading_rule = True
        try:
            self.rules_title_edit.clear()
            self.rules_content_edit.clear()
            self.rules_title_edit.setEnabled(False)
            self.rules_content_edit.setEnabled(False)
            self.rules_save_btn.setEnabled(False)
            self.rules_file_hint.hide()
        finally:
            self._loading_rule = False

    def _on_rule_selected(self, current, _previous=None) -> None:
        prev_id = self._current_rule_id
        if current is None:
            self._current_rule_id = None
            self._clear_rule_editor()
            if prev_id:
                self._refresh_rule_badges(prev_id)
            return
        rid = str(current.data(QtCore.Qt.UserRole) or "")
        rule = self._rules_by_id.get(rid) or {}
        self._current_rule_id = rid
        is_file = str(rule.get("source") or "ui") == "file"
        self._loading_rule = True
        try:
            self.rules_title_edit.setText(str(rule.get("title") or ""))
            self.rules_content_edit.setPlainText(str(rule.get("content") or ""))
            self.rules_title_edit.setEnabled(not is_file)
            self.rules_content_edit.setEnabled(not is_file)
            self.rules_save_btn.setEnabled(not is_file)
            self.rules_file_hint.setVisible(is_file)
        finally:
            self._loading_rule = False
        if prev_id and prev_id != rid:
            self._refresh_rule_badges(prev_id)
        self._refresh_rule_badges(rid)

    def _on_rule_enabled_toggled(self, rule_id: str, checked: bool) -> None:
        rid = str(rule_id or "")
        if not rid:
            return
        rule = self._rules_by_id.get(rid) or {}
        if str(rule.get("source") or "ui") == "file":
            return
        from maya_agent.core.rules_manager import update_rule

        update_rule(rid, enabled=bool(checked))
        if rid in self._rules_by_id:
            self._rules_by_id[rid]["enabled"] = bool(checked)
        self._refresh_rule_badges(rid)
        self._notify_rules_changed()

    def _rules_new(self) -> None:
        from maya_agent.core.rules_manager import add_rule

        rule = add_rule(title=t("rules.new_title"), content="")
        self._rules_reload(select_id=str(rule.get("id")))
        self._notify_rules_changed()
        self._set_rules_status(t("rules.created"))

    def _rules_delete(self, rule_id: str = "") -> None:
        rid = str(rule_id or self._current_rule_id or "")
        if not rid:
            return
        rule = self._rules_by_id.get(rid) or {}
        if str(rule.get("source") or "ui") == "file":
            self._set_rules_status(t("rules.file_readonly"))
            return
        reply = QtWidgets.QMessageBox.question(
            self,
            t("rules.delete_title"),
            t("rules.delete_confirm", title=str(rule.get("title") or "")),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if reply != QtWidgets.QMessageBox.Yes:
            return
        from maya_agent.core.rules_manager import delete_rule

        delete_rule(rid)
        if self._current_rule_id == rid:
            self._current_rule_id = None
        self._rules_reload()
        self._notify_rules_changed()
        self._set_rules_status(t("rules.deleted"))

    def _rules_save_current(self) -> None:
        rid = self._current_rule_id
        if not rid:
            return
        rule = self._rules_by_id.get(rid) or {}
        if str(rule.get("source") or "ui") == "file":
            self._set_rules_status(t("rules.file_readonly"))
            return
        from maya_agent.core.rules_manager import update_rule

        update_rule(
            rid,
            title=self.rules_title_edit.text().strip(),
            content=self.rules_content_edit.toPlainText(),
        )
        self._rules_reload(select_id=rid)
        self._notify_rules_changed()
        self._set_rules_status(t("rules.saved"))

    def _rules_open_dir(self) -> None:
        from maya_agent.core.rules_manager import ensure_rules_dir

        path = ensure_rules_dir()
        try:
            QtGui.QDesktopServices.openUrl(
                QtCore.QUrl.fromLocalFile(str(path.resolve()))
            )
            self._set_rules_status(t("rules.opened_dir", path=str(path)))
        except Exception as e:
            self._set_rules_status(str(e))

    def _notify_rules_changed(self) -> None:
        if self._on_saved:
            try:
                self._on_saved(language_changed=False, rules_only=True)
            except TypeError:
                try:
                    self._on_saved(language_changed=False)
                except Exception:
                    pass
            except Exception:
                pass


def create_extensions_panel(parent=None, *, on_saved=None):
    init_from_config()
    return ExtensionsPanel(parent, on_saved=on_saved)
