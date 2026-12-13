"""AR_MotionTrail for Autodesk Maya (v33).

Features:
- Ultra-compact studio-grade Maya UI with collapsible Style and Camera Space sections
- Preserves and restores active viewport focus, selection, and manipulator tool
- Multi-object management: Only Selected, Add, Remove, and Clear All
- Decoupled motionTrailShape evaluation outward from current frame during idle cycles
- Reliable Auto-Update via persistent window-parented scriptJobs
- Independent Frame Numbers and Keyframe Ticks visibility (1:1 Tick Size scale)
- Per-object Trail Color override + Auto reset
- Draw Style selector (Alternating Stripes, Solid Line, Past / Future)
- Fade presets (all, 3, 6, 12, 24, 48) + Custom integer input (0-100)
- Custom Start/End frame range override
- Show in Outliner toggle for AR_motionTrail_grp
"""

import time
import maya.cmds as cmds
import maya.mel as mel
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma
from maya.api.OpenMaya import MMatrix, MPoint

try:
    from PySide6 import QtCore
except ImportError:
    from PySide2 import QtCore

_ACTIVE_TRAIL_UI = globals().get("_ACTIVE_TRAIL_UI")


def _on_scene_edited_cb():
    global _ACTIVE_TRAIL_UI
    if _ACTIVE_TRAIL_UI:
        _ACTIVE_TRAIL_UI.on_scene_edited()


class ARMotionTrail(object):
    WINDOW_NAME = "AR_MotionTrailWin"
    TRAIL_GROUP = "AR_motionTrail_grp"
    OFFSET_GROUP = "AR_motionTrail_offsets_grp"
    BATCH_SECONDS = 0.008  # work per tick before handing control back to Maya

    PALETTE = [
        (1.0, 0.25, 0.1),   # Red-Orange
        (0.1, 0.85, 1.0),   # Cyan
        (0.2, 1.0, 0.35),   # Green
        (1.0, 0.8, 0.1),    # Yellow
        (0.85, 0.3, 1.0),   # Magenta
        (1.0, 0.55, 0.0),   # Orange
    ]

    FADE_PRESETS = ["all", "3", "6", "12", "24", "48", "Custom"]

    DRAW_STYLES = {
        "Alternating Stripes": 1,
        "Solid Line": 0,
        "Past / Future": 2,
    }

    COL_CARD_BG = (0.21, 0.21, 0.22)
    COL_BTN_PRIMARY = (0.26, 0.36, 0.48)
    COL_BTN_SUBTLE = (0.27, 0.27, 0.29)
    COL_BTN_DANGER = (0.44, 0.24, 0.24)

    def __init__(self):
        self.trails = []
        self.range_to_process = []
        self.trail_length = 0
        self.first_tracked_frame = 0
        self.reference_camera = "world"
        self.script_jobs = []
        self.callback_ids = []
        self.trail_panels = set()
        self._is_recalculating = False
        self._pending_eval = False
        self._eval_started = 0.0
        self._timer = QtCore.QTimer()
        self._timer.setInterval(1)
        self._timer.timeout.connect(self.step_idle_calculation)

        self.current_fade_mode = "12"
        self.custom_fade_value = 12
        self.current_draw_style = "Alternating Stripes"
        self.key_tick_color = (1.0, 0.95, 0.2)
        self.key_tick_size = 1.0

        ctx = self._capture_user_context()

        self.cleanup_scene()
        self.build_ui()
        self.register_persistent_script_jobs()

        if ctx["selection"]:
            cmds.checkBox(self.cb_on_off, edit=True, value=True)
            self.toggle_trail(True, restore_ctx=ctx)
        else:
            self._restore_user_context(ctx)

    # ------------------------------------------------------------------
    # Context Preservation (Manipulator Tool + Selection + Viewport Focus)
    # ------------------------------------------------------------------
    def _capture_user_context(self):
        sel = cmds.ls(selection=True, flatten=True) or []
        try:
            current_ctx = cmds.currentCtx()
        except Exception:
            current_ctx = None

        active_panel = None
        try:
            panel = cmds.getPanel(withFocus=True)
            if panel and cmds.getPanel(typeOf=panel) == "modelPanel":
                active_panel = panel
            else:
                vis_panels = cmds.getPanel(visiblePanels=True) or []
                for p in vis_panels:
                    if cmds.getPanel(typeOf=p) == "modelPanel":
                        active_panel = p
                        break
        except Exception:
            pass

        return {
            "selection": sel,
            "ctx": current_ctx,
            "panel": active_panel,
        }

    def _restore_user_context(self, ctx):
        if not ctx:
            return
        try:
            if ctx.get("selection"):
                valid_sel = [s for s in ctx["selection"] if cmds.objExists(s.split(".")[0])]
                if valid_sel:
                    cmds.select(valid_sel, replace=True)
            if ctx.get("ctx") and cmds.contextInfo(ctx["ctx"], exists=True):
                cmds.setToolTo(ctx["ctx"])
            if ctx.get("panel") and cmds.panel(ctx["panel"], exists=True):
                cmds.setFocus(ctx["panel"])
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Compact Studio-Grade UI Layout (Collapsible Secondary Panels)
    # ------------------------------------------------------------------
    def build_ui(self):
        if cmds.window(self.WINDOW_NAME, exists=True):
            cmds.deleteUI(self.WINDOW_NAME)

        if cmds.windowPref(self.WINDOW_NAME, exists=True):
            cmds.windowPref(self.WINDOW_NAME, remove=True)  # drop the old saved height

        self.window = cmds.window(
            self.WINDOW_NAME,
            title="AR_MotionTrail",
            width=470,
            sizeable=False,
            resizeToFitChildren=True,
            closeCommand=self.on_close,
        )

        main_col = cmds.columnLayout(
            adjustableColumn=True,
            rowSpacing=6,
            columnOffset=("both", 10),
        )
        cmds.separator(height=4, style="none")

        # --- Top Header Banner ---
        header_row = cmds.rowLayout(
            numberOfColumns=2,
            adjustableColumn=1,
            height=26,
            backgroundColor=(0.17, 0.18, 0.20),
        )
        cmds.rowLayout(header_row, edit=True, columnWidth=[(1, 290), (2, 150)])
        cmds.text(
            label="  AR_MotionTrail",
            align="left",
            font="boldLabelFont",
        )
        self.txt_status = cmds.text(
            label="Idle  |  0 Tracked  ",
            align="right",
            font="smallPlainLabelFont",
        )
        cmds.setParent(main_col)

        # --- Section 1: Tracking & Evaluation ---
        cmds.frameLayout(
            label="  Tracking & Evaluation",
            collapsable=False,
            marginWidth=8,
            marginHeight=7,
            backgroundColor=self.COL_CARD_BG,
        )
        sec1 = cmds.columnLayout(adjustableColumn=True, rowSpacing=6)

        r1 = cmds.rowLayout(numberOfColumns=5, adjustableColumn=2, height=26)
        cmds.rowLayout(
            r1,
            edit=True,
            columnWidth=[(1, 78), (2, 118), (3, 74), (4, 78), (5, 82)],
        )
        self.cb_on_off = cmds.checkBox(
            label="Trail ON",
            value=False,
            changeCommand=self.toggle_trail,
        )
        self.btn_only_sel = cmds.button(
            label="Only Selected",
            enable=True,
            height=24,
            backgroundColor=self.COL_BTN_PRIMARY,
            command=self.set_only_selected,
        )
        self.btn_add_sel = cmds.button(
            label="+ Add",
            enable=True,
            height=24,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=self.add_selected_targets,
        )
        self.btn_rem_sel = cmds.button(
            label="- Remove",
            enable=False,
            height=24,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=self.remove_selected_targets,
        )
        self.btn_clear_all = cmds.button(
            label="Clear All",
            enable=False,
            height=24,
            backgroundColor=self.COL_BTN_DANGER,
            command=self.clear_all_targets,
        )
        cmds.setParent(sec1)

        cmds.separator(height=2, style="in")

        r2 = cmds.rowLayout(numberOfColumns=7, adjustableColumn=2, height=24)
        cmds.rowLayout(
            r2,
            edit=True,
            columnWidth=[(1, 90), (2, 88), (3, 96), (4, 34), (5, 46), (6, 28), (7, 46)],
        )
        self.cb_auto_update = cmds.checkBox(
            label="Auto-Update",
            value=True,
            enable=False,
            changeCommand=self.on_auto_update_toggled,
        )
        self.btn_refresh = cmds.button(
            label="Force Refresh",
            enable=False,
            height=22,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=self.on_manual_refresh,
        )
        self.cb_custom_range = cmds.checkBox(
            label="Custom Range",
            value=False,
            enable=False,
            changeCommand=self.on_range_mode_changed,
        )
        cmds.text(label="Start:", align="right")
        self.int_start_frame = cmds.intField(
            value=int(cmds.playbackOptions(query=True, minTime=True)),
            enable=False,
            changeCommand=lambda *_: self.recalculate_trails(force=True),
            enterCommand=lambda *_: self.recalculate_trails(force=True),
        )
        cmds.text(label="End:", align="right")
        self.int_end_frame = cmds.intField(
            value=int(cmds.playbackOptions(query=True, maxTime=True)),
            enable=False,
            changeCommand=lambda *_: self.recalculate_trails(force=True),
            enterCommand=lambda *_: self.recalculate_trails(force=True),
        )
        cmds.setParent(main_col)

        # --- Section 2: Trail Style & Markers (Collapsed by Default) ---
        cmds.frameLayout(
            label="  Trail Style & Markers",
            collapsable=True,
            collapse=True,
            marginWidth=8,
            marginHeight=7,
            backgroundColor=self.COL_CARD_BG,
        )
        sec2 = cmds.columnLayout(adjustableColumn=True, rowSpacing=6)

        r2a = cmds.rowLayout(numberOfColumns=4, adjustableColumn=2, height=24)
        cmds.rowLayout(
            r2a,
            edit=True,
            columnWidth=[(1, 68), (2, 190), (3, 112), (4, 58)],
        )
        cmds.text(label="Draw Style:", align="left")
        self.opt_draw_style = cmds.optionMenu(
            enable=False,
            changeCommand=self.on_draw_style_changed,
        )
        for style_label in self.DRAW_STYLES.keys():
            cmds.menuItem(label=style_label, parent=self.opt_draw_style)
        cmds.optionMenu(self.opt_draw_style, edit=True, value=self.current_draw_style)
        self.btn_color = cmds.button(
            label="Selected Color",
            enable=False,
            height=22,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=self.pick_trail_color_for_selected,
        )
        self.btn_color_auto = cmds.button(
            label="Auto",
            enable=False,
            height=22,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=self.reset_trail_color_for_selected,
        )
        cmds.setParent(sec2)

        r2b = cmds.rowLayout(numberOfColumns=8, adjustableColumn=2, height=24)
        cmds.rowLayout(
            r2b,
            edit=True,
            columnWidth=[
                (1, 34), (2, 70), (3, 40), (4, 80),
                (5, 68), (6, 30), (7, 42), (8, 64),
            ],
        )
        cmds.text(label="Fade:", align="left")
        self.opt_fade = cmds.optionMenu(
            enable=False,
            changeCommand=self.on_fade_preset_changed,
        )
        for preset in self.FADE_PRESETS:
            cmds.menuItem(label=preset, parent=self.opt_fade)
        cmds.optionMenu(self.opt_fade, edit=True, value="12")
        self.int_custom_fade = cmds.intField(
            value=12,
            minValue=0,
            maxValue=100,
            enable=False,
            changeCommand=self.on_custom_fade_entered,
            enterCommand=self.on_custom_fade_entered,
        )
        self.cb_frame_nums = cmds.checkBox(
            label="Frame Nums",
            value=False,
            enable=False,
            changeCommand=self.on_display_options_changed,
        )
        self.cb_key_ticks = cmds.checkBox(
            label="Key Ticks",
            value=True,
            enable=False,
            changeCommand=self.on_display_options_changed,
        )
        cmds.text(label="Size:", align="right")
        self.flt_tick_size = cmds.floatField(
            value=1.0,
            minValue=0.1,
            maxValue=20.0,
            precision=1,
            enable=False,
            changeCommand=self.on_tick_style_changed,
            enterCommand=self.on_tick_style_changed,
        )
        self.btn_tick_color = cmds.button(
            label="Tick Col",
            enable=False,
            height=22,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=self.pick_tick_color,
        )
        cmds.setParent(sec2)

        cmds.rowLayout(numberOfColumns=2, height=24)
        self.cb_offset = cmds.checkBox(
            label="Offset Locator", value=False, enable=False, width=130,
            changeCommand=self.on_offset_toggled,
        )
        self.btn_offset_reset = cmds.button(
            label="Reset Offset", width=100, height=22, enable=False,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=self.reset_offset,
        )
        cmds.setParent(main_col)

        # --- Section 3: Camera Space & Outliner (Collapsed by Default) ---
        cmds.frameLayout(
            label="  Camera Space & Outliner",
            collapsable=True,
            collapse=True,
            marginWidth=8,
            marginHeight=7,
            backgroundColor=self.COL_CARD_BG,
        )
        cmds.columnLayout(adjustableColumn=True, rowSpacing=5)

        r3 = cmds.rowLayout(numberOfColumns=4, adjustableColumn=2, height=24)
        cmds.rowLayout(
            r3,
            edit=True,
            columnWidth=[(1, 46), (2, 200), (3, 60), (4, 120)],
        )
        cmds.text(label="Space:", align="left")
        self.opt_camera = cmds.optionMenu(
            enable=False,
            changeCommand=self.on_camera_changed,
        )
        self.btn_refresh_cams = cmds.button(
            label="Reload",
            enable=False,
            height=22,
            backgroundColor=self.COL_BTN_SUBTLE,
            command=lambda *_: self.populate_cameras(),
        )
        self.cb_show_outliner = cmds.checkBox(
            label="Show in Outliner",
            value=False,
            enable=False,
            changeCommand=self.on_show_outliner_changed,
        )
        cmds.setParent(main_col)

        self.populate_cameras()

        # Refit the window whenever a section is collapsed or expanded
        self.main_col = main_col
        for child in cmds.columnLayout(main_col, query=True, childArray=True):
            path = f"{main_col}|{child}"
            if cmds.frameLayout(path, exists=True):
                cmds.frameLayout(
                    path, edit=True,
                    collapseCommand=self._queue_fit,
                    expandCommand=self._queue_fit,
                )

        cmds.showWindow(self.window)
        self._queue_fit()

    def _queue_fit(self, *_):
        cmds.evalDeferred(self._fit_window)  # wait for Maya to finish the layout

    def _fit_window(self):
        if not cmds.window(self.WINDOW_NAME, exists=True):
            return
        children = cmds.columnLayout(self.main_col, query=True, childArray=True)
        height = sum(
            cmds.control(f"{self.main_col}|{c}", query=True, height=True) + 6
            for c in children
        )
        cmds.window(self.WINDOW_NAME, edit=True, height=height + 4)

    def _refresh_status_banner(self):
        if not cmds.window(self.WINDOW_NAME, exists=True):
            return
        count = len(self.trails)
        is_on = cmds.checkBox(self.cb_on_off, query=True, value=True)
        if not is_on or count == 0:
            cmds.text(self.txt_status, edit=True, label="Idle  |  0 Tracked  ")
        else:
            label_noun = "Object" if count == 1 else "Objects"
            cmds.text(self.txt_status, edit=True, label=f"Active  |  {count} {label_noun}  ")

    def populate_cameras(self):
        num_items = cmds.optionMenu(self.opt_camera, query=True, numberOfItems=True)
        current = cmds.optionMenu(self.opt_camera, query=True, value=True) if num_items else "world"
        items = cmds.optionMenu(self.opt_camera, query=True, itemListLong=True) or []
        for item in items:
            cmds.deleteUI(item)

        cmds.menuItem(label="world", parent=self.opt_camera)
        persp_cams = cmds.listCameras(perspective=True) or []
        for cam in persp_cams:
            cmds.menuItem(label=cam, parent=self.opt_camera)

        if current == "world" or current in persp_cams:
            cmds.optionMenu(self.opt_camera, edit=True, value=current)
        else:
            cmds.optionMenu(self.opt_camera, edit=True, value="world")
            self.reference_camera = "world"

    def on_auto_update_toggled(self, *_):
        self.update_ui_state()
        if cmds.checkBox(self.cb_auto_update, query=True, value=True):
            self.recalculate_trails(force=True)

    def update_ui_state(self, *_):
        is_on = cmds.checkBox(self.cb_on_off, query=True, value=True)
        auto_upd = cmds.checkBox(self.cb_auto_update, query=True, value=True)
        custom_rng = cmds.checkBox(self.cb_custom_range, query=True, value=True)
        ticks_on = cmds.checkBox(self.cb_key_ticks, query=True, value=True)

        cmds.button(self.btn_only_sel, edit=True, enable=True)
        cmds.button(self.btn_add_sel, edit=True, enable=True)
        cmds.button(self.btn_rem_sel, edit=True, enable=is_on)
        cmds.button(self.btn_clear_all, edit=True, enable=is_on)
        cmds.checkBox(self.cb_auto_update, edit=True, enable=is_on)
        cmds.button(self.btn_refresh, edit=True, enable=is_on and not auto_upd)
        cmds.checkBox(self.cb_custom_range, edit=True, enable=is_on)
        cmds.intField(self.int_start_frame, edit=True, enable=is_on and custom_rng)
        cmds.intField(self.int_end_frame, edit=True, enable=is_on and custom_rng)
        cmds.optionMenu(self.opt_draw_style, edit=True, enable=is_on)
        cmds.button(self.btn_color, edit=True, enable=is_on)
        cmds.button(self.btn_color_auto, edit=True, enable=is_on)
        cmds.optionMenu(self.opt_fade, edit=True, enable=is_on)
        cmds.intField(self.int_custom_fade, edit=True, enable=is_on)
        cmds.checkBox(self.cb_frame_nums, edit=True, enable=is_on)
        cmds.checkBox(self.cb_key_ticks, edit=True, enable=is_on)
        cmds.floatField(self.flt_tick_size, edit=True, enable=is_on and ticks_on)
        cmds.button(self.btn_tick_color, edit=True, enable=is_on and ticks_on)
        cmds.optionMenu(self.opt_camera, edit=True, enable=is_on)
        cmds.button(self.btn_refresh_cams, edit=True, enable=is_on)
        cmds.checkBox(self.cb_show_outliner, edit=True, enable=is_on)
        cmds.checkBox(self.cb_offset, edit=True, enable=is_on)
        cmds.button(self.btn_offset_reset, edit=True, enable=is_on)
        self._refresh_status_banner()

    # ------------------------------------------------------------------
    # Multi-Object Management (Restores Viewport Focus & Manipulator Tool)
    # ------------------------------------------------------------------
    def toggle_trail(self, state, restore_ctx=None):
        ctx = restore_ctx or self._capture_user_context()
        try:
            if state:
                targets = self.resolve_selection_targets()
                if not targets:
                    cmds.checkBox(self.cb_on_off, edit=True, value=False)
                    cmds.warning("Select one or more objects (or mesh vertices) first.")
                    self.update_ui_state()
                    return
                self.rebuild_trail_nodes(targets)
                self.update_ui_state()
                self.recalculate_trails(force=True)
            else:
                self.delete_trail_geometry(keep_trackers=False)
                self.trails = []
                self.range_to_process = []
                self.update_ui_state()
        finally:
            self._restore_user_context(ctx)

    def set_only_selected(self, *_):
        ctx = self._capture_user_context()
        try:
            targets = self.resolve_selection_targets()
            if targets:
                cmds.checkBox(self.cb_on_off, edit=True, value=True)
                existing_colors = {t["target"]: t.get("custom_color") for t in self.trails}
                self.rebuild_trail_nodes(targets, preserved_colors=existing_colors)
                self.update_ui_state()
                self.recalculate_trails(force=True)
            else:
                cmds.warning("Select one or more objects to track.")
        finally:
            self._restore_user_context(ctx)

    def add_selected_targets(self, *_):
        ctx = self._capture_user_context()
        try:
            new_targets = self.resolve_selection_targets()
            if not new_targets:
                cmds.warning("Select one or more objects to add.")
                return

            if not cmds.checkBox(self.cb_on_off, query=True, value=True):
                cmds.checkBox(self.cb_on_off, edit=True, value=True)

            current_targets = [t["target"] for t in self.trails if cmds.objExists(t["target"])]
            existing_colors = {t["target"]: t.get("custom_color") for t in self.trails}

            combined = list(current_targets)
            for tgt in new_targets:
                if tgt not in combined:
                    combined.append(tgt)

            self.rebuild_trail_nodes(combined, preserved_colors=existing_colors)
            self.update_ui_state()
            self.recalculate_trails(force=True)
        finally:
            self._restore_user_context(ctx)

    def remove_selected_targets(self, *_):
        ctx = self._capture_user_context()
        try:
            sel = set(cmds.ls(selection=True, flatten=True) or [])
            if not sel:
                cmds.warning("Select the tracked object(s) you want to remove.")
                return

            existing_colors = {t["target"]: t.get("custom_color") for t in self.trails}
            remaining = [
                t["target"]
                for t in self.trails
                if cmds.objExists(t["target"]) and t["target"] not in sel and t["locator"] not in sel
            ]

            if not remaining:
                self.clear_all_targets()
                return

            self.rebuild_trail_nodes(remaining, preserved_colors=existing_colors)
            self.update_ui_state()
            self.recalculate_trails(force=True)
        finally:
            self._restore_user_context(ctx)

    def clear_all_targets(self, *_):
        ctx = self._capture_user_context()
        try:
            cmds.checkBox(self.cb_on_off, edit=True, value=False)
            self.delete_trail_geometry(keep_trackers=False)
            self.trails = []
            self.range_to_process = []
            self.update_ui_state()
        finally:
            self._restore_user_context(ctx)

    def on_manual_refresh(self, *_):
        ctx = self._capture_user_context()
        try:
            self.recalculate_trails(force=True)
        finally:
            self._restore_user_context(ctx)

    # ------------------------------------------------------------------
    # Style, Color, Fade, Range & Outliner Handlers
    # ------------------------------------------------------------------
    def on_draw_style_changed(self, style_label):
        ctx = self._capture_user_context()
        self.current_draw_style = style_label
        self.apply_draw_style()
        self._restore_user_context(ctx)

    def on_fade_preset_changed(self, preset):
        ctx = self._capture_user_context()
        self.current_fade_mode = preset
        if preset == "all":
            self.apply_fade_frames(0)
        elif preset == "Custom":
            val = cmds.intField(self.int_custom_fade, query=True, value=True)
            val = max(0, min(100, val))
            self.custom_fade_value = val
            self.apply_fade_frames(val)
        else:
            val = int(preset)
            cmds.intField(self.int_custom_fade, edit=True, value=val)
            self.apply_fade_frames(val)
        self._restore_user_context(ctx)

    def on_custom_fade_entered(self, val):
        ctx = self._capture_user_context()
        val = max(0, min(100, int(val)))
        cmds.intField(self.int_custom_fade, edit=True, value=val)
        self.custom_fade_value = val
        self.current_fade_mode = "Custom"
        cmds.optionMenu(self.opt_fade, edit=True, value="Custom")
        self.apply_fade_frames(val)
        self._restore_user_context(ctx)

    def on_range_mode_changed(self, *_):
        ctx = self._capture_user_context()
        self.update_ui_state()
        if not cmds.checkBox(self.cb_custom_range, query=True, value=True):
            cmds.intField(
                self.int_start_frame,
                edit=True,
                value=int(cmds.playbackOptions(query=True, minTime=True)),
            )
            cmds.intField(
                self.int_end_frame,
                edit=True,
                value=int(cmds.playbackOptions(query=True, maxTime=True)),
            )
        self.recalculate_trails(force=True)
        self._restore_user_context(ctx)

    def on_display_options_changed(self, *_):
        ctx = self._capture_user_context()
        self.update_ui_state()
        self.apply_display_attributes()
        self.apply_tick_style()
        self.recalculate_trails(force=True)
        self._restore_user_context(ctx)
        cmds.refresh()  # redraw the viewport straight away

    def on_tick_style_changed(self, *_):
        ctx = self._capture_user_context()
        raw_val = cmds.floatField(self.flt_tick_size, query=True, value=True)
        clamped = max(0.1, min(20.0, float(raw_val)))
        cmds.floatField(self.flt_tick_size, edit=True, value=clamped)
        self.key_tick_size = clamped
        self.apply_tick_style()
        self._restore_user_context(ctx)

    def on_offset_toggled(self, *args):
        show = cmds.checkBox(self.cb_offset, query=True, value=True)
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            if cmds.objExists(self.OFFSET_GROUP):
                cmds.setAttr(f"{self.OFFSET_GROUP}.visibility", show)
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

        if not show:
            return
        panel = self._capture_user_context()["panel"]
        if panel:
            cmds.modelEditor(panel, edit=True, locators=True)
        # args is only filled when the artist clicks the checkbox
        locators = [t["locator"] for t in self._get_matching_selected_trails()]
        if args and locators:
            cmds.select(locators, replace=True)
            cmds.setToolTo("moveSuperContext")  # the manipulator shows through the mesh

    def reset_offset(self, *_):
        for t in self._get_matching_selected_trails():
            cmds.setAttr(f"{t['locator']}.translate", 0, 0, 0)
        self.recalculate_trails(force=True)

    def _create_offset_locator(self, idx, target, piv, offset):
        """Translate-only locator that rides on the target, starting at its pivot."""
        space = cmds.createNode(
            "transform", name=f"AR_trail_offsetSpace_{idx}",
            parent=self.OFFSET_GROUP, skipSelect=True,
        )
        cmds.setAttr(f"{space}.translate", piv[0], piv[1], piv[2])
        cmds.connectAttr(f"{target}.worldMatrix[0]", f"{space}.offsetParentMatrix")
        loc = cmds.createNode(
            "transform", name=f"AR_trail_offset_{idx}", parent=space, skipSelect=True,
        )
        shape = cmds.createNode("locator", name=f"{loc}Shape", parent=loc, skipSelect=True)
        cmds.setAttr(f"{shape}.overrideEnabled", True)
        cmds.setAttr(f"{shape}.overrideColor", 17)
        cmds.setAttr(f"{shape}.localScale", 4, 4, 4)
        cmds.setAttr(f"{loc}.translate", *offset)
        for attr in ("rx", "ry", "rz", "sx", "sy", "sz", "v"):
            cmds.setAttr(f"{loc}.{attr}", lock=True, keyable=False, channelBox=False)
        return loc

    # ------------------------------------------------------------------
    # API callbacks: catch key edits and attribute changes
    # ------------------------------------------------------------------
    def register_callbacks(self):
        self.remove_callbacks()
        self.callback_ids.append(
            oma.MAnimMessage.addAnimCurveEditedCallback(lambda *_: self.on_scene_edited())
        )
        nodes = set()
        for t in self.trails:
            nodes.add(t["locator"])
            # the target and every parent above it
            parts = cmds.ls(t["target"], long=True)[0].split("|")
            nodes.update("|".join(parts[:i]) for i in range(2, len(parts) + 1))
        for node in nodes:
            sel = om.MSelectionList()
            sel.add(node)
            self.callback_ids.append(
                om.MNodeMessage.addAttributeChangedCallback(
                    sel.getDependNode(0), self._on_attribute_changed
                )
            )

    def remove_callbacks(self):
        for callback_id in self.callback_ids:
            om.MMessage.removeCallback(callback_id)
        self.callback_ids = []

    def _on_attribute_changed(self, msg, *_):
        if msg & om.MNodeMessage.kAttributeSet:
            self.on_scene_edited()

    def _get_matching_selected_trails(self):
        sel = set(cmds.ls(selection=True, flatten=True) or [])
        matched = [t for t in self.trails if t["target"] in sel or t["locator"] in sel]
        return matched if matched else self.trails

    def pick_trail_color_for_selected(self, *_):
        ctx = self._capture_user_context()
        targets_to_color = self._get_matching_selected_trails()
        if not targets_to_color:
            return
        first_c = targets_to_color[0].get("custom_color") or self.PALETTE[0]
        cmds.colorEditor(rgbValue=first_c)
        if cmds.colorEditor(query=True, result=True):
            rgb = cmds.colorEditor(query=True, rgb=True)
            chosen = (rgb[0], rgb[1], rgb[2])
            for t in targets_to_color:
                t["custom_color"] = chosen
            self.apply_colors()
        self._restore_user_context(ctx)

    def reset_trail_color_for_selected(self, *_):
        ctx = self._capture_user_context()
        for t in self._get_matching_selected_trails():
            t["custom_color"] = None
        self.apply_colors()
        self._restore_user_context(ctx)

    def pick_tick_color(self, *_):
        ctx = self._capture_user_context()
        cmds.colorEditor(rgbValue=self.key_tick_color)
        if cmds.colorEditor(query=True, result=True):
            rgb = cmds.colorEditor(query=True, rgb=True)
            self.key_tick_color = (rgb[0], rgb[1], rgb[2])
            self.apply_tick_style()
        self._restore_user_context(ctx)

    def on_show_outliner_changed(self, *_):
        ctx = self._capture_user_context()
        self.apply_outliner_visibility()
        self._restore_user_context(ctx)

    def apply_outliner_visibility(self):
        show = cmds.checkBox(self.cb_show_outliner, query=True, value=True)
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            if cmds.objExists(self.TRAIL_GROUP):
                cmds.setAttr(f"{self.TRAIL_GROUP}.hiddenInOutliner", not show)
                for child in cmds.listRelatives(self.TRAIL_GROUP, children=True, fullPath=True) or []:
                    if cmds.attributeQuery("hiddenInOutliner", node=child, exists=True):
                        cmds.setAttr(f"{child}.hiddenInOutliner", not show)
            for panel in cmds.getPanel(type="outlinerPanel") or []:
                cmds.outlinerEditor(panel, edit=True, refresh=True)
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def on_camera_changed(self, cam_name):
        ctx = self._capture_user_context()
        if cam_name != "world" and not cmds.objExists(cam_name):
            cmds.warning(f"Camera '{cam_name}' no longer exists. Reverting to world.")
            cmds.optionMenu(self.opt_camera, edit=True, value="world")
            cam_name = "world"
        self.reference_camera = cam_name
        self.reset_trail_space()
        self.recalculate_trails(force=True)
        self._restore_user_context(ctx)

    def on_close(self, *_):
        global _ACTIVE_TRAIL_UI
        ctx = self._capture_user_context()
        self.cleanup_scene()
        self.disable_viewport_trails()
        _ACTIVE_TRAIL_UI = None
        self._restore_user_context(ctx)

    # ------------------------------------------------------------------
    # Active Frame Range Helper
    # ------------------------------------------------------------------
    def get_active_range(self):
        if cmds.checkBox(self.cb_custom_range, query=True, value=True):
            start_f = cmds.intField(self.int_start_frame, query=True, value=True)
            end_f = cmds.intField(self.int_end_frame, query=True, value=True)
            if end_f < start_f:
                end_f = start_f
                cmds.intField(self.int_end_frame, edit=True, value=end_f)
            return int(start_f), int(end_f)

        in_time = int(cmds.playbackOptions(query=True, minTime=True))
        out_time = int(cmds.playbackOptions(query=True, maxTime=True))
        return in_time, out_time

    # ------------------------------------------------------------------
    # Multi-Object & Component Target Resolution
    # ------------------------------------------------------------------
    def resolve_selection_targets(self):
        sel = cmds.ls(selection=True, flatten=True) or []
        if not sel:
            return []

        owners = {t["locator"]: t["target"] for t in self.trails}
        sel_original, sel = sel, [owners.get(item, item) for item in sel]
        targets = []
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for item in sel:
                if "." in item and cmds.objectType(item.split(".")[0]) == "mesh":
                    idx = len(targets)
                    tracker_name = f"AR_trail_mesh_tracker_{idx}"
                    if cmds.objExists(tracker_name):
                        cmds.delete(tracker_name)
                    cmds.select(item, replace=True)
                    mel.eval("Rivet")
                    tracker = cmds.rename("pinOutput", tracker_name)
                    cmds.setAttr(f"{tracker}.visibility", False)
                    cmds.setAttr(f"{tracker}.hiddenInOutliner", True)
                    targets.append(tracker)
                elif cmds.objExists(item) and "transform" in cmds.nodeType(item, inherited=True):
                    if item not in targets:
                        targets.append(item)
        except Exception as exc:
            cmds.warning(f"Error resolving selection: {exc}")
        finally:
            cmds.select(sel_original, replace=True)
            cmds.undoInfo(stateWithoutFlush=True)

        return targets

    # ------------------------------------------------------------------
    # Native motionTrailShape Setup
    # ------------------------------------------------------------------
    def rebuild_trail_nodes(self, targets, preserved_colors=None):
        preserved_colors = preserved_colors or {}
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            offsets = {
                t["target"]: cmds.getAttr(f"{t['locator']}.translate")[0]
                for t in self.trails if cmds.objExists(t["locator"])
            }
            self.delete_trail_geometry(keep_trackers=True)
            grp = cmds.createNode("transform", name=self.TRAIL_GROUP, skipSelect=True)
            self.trails = []
            cmds.createNode("transform", name=self.OFFSET_GROUP, skipSelect=True)
            cmds.setAttr(f"{self.OFFSET_GROUP}.hiddenInOutliner", True)

            for idx, target in enumerate(targets):
                if target.startswith("AR_trail_mesh_tracker_") and cmds.objExists(target):
                    cmds.parent(target, grp)

                trail_xform = cmds.createNode(
                    "transform",
                    name=f"AR_motionTrail_{idx}",
                    parent=grp,
                    skipSelect=True,
                )
                trail_shape = cmds.createNode(
                    "motionTrailShape",
                    name=f"AR_motionTrailShape_{idx}",
                    parent=trail_xform,
                    skipSelect=True,
                )
                cmds.setAttr(f"{trail_shape}.extraTrailColor", 1.0, 1.0, 1.0, type="double3")
                cmds.setAttr(f"{trail_shape}.increment", 1)

                dummy_xform = cmds.createNode(
                    "transform",
                    name=f"AR_trail_dummy_{idx}",
                    parent=trail_xform,
                    skipSelect=True,
                )
                cmds.setAttr(f"{dummy_xform}.hiddenInOutliner", True)
                cmds.connectAttr(f"{dummy_xform}.message", f"{trail_shape}.transformToMove")

                marker = cmds.createNode(
                    "transform",
                    name=f"AR_trail_marker_{idx}",
                    parent=grp,
                    skipSelect=True,
                )
                cmds.setAttr(f"{marker}.displayHandle", True)
                cmds.setAttr(f"{marker}.overrideEnabled", True)
                cmds.setAttr(f"{marker}.overrideDisplayType", 2)

                mm = cmds.createNode("multMatrix", name=f"AR_trail_marker_mm_{idx}", skipSelect=True)
                cmds.connectAttr(f"{target}.worldMatrix[0]", f"{mm}.matrixIn[0]")
                cmds.connectAttr(f"{mm}.matrixSum", f"{marker}.offsetParentMatrix")

                piv = cmds.xform(target, query=True, objectSpace=True, rotatePivot=True)

                offset = offsets.get(target, (0.0, 0.0, 0.0))
                locator = self._create_offset_locator(idx, target, piv, offset)

                self.trails.append({
                    "offset": offset,
                    "locator": locator,
                    "index": idx,
                    "target": target,
                    "xform": trail_xform,
                    "shape": trail_shape,
                    "dummy": dummy_xform,
                    "marker": marker,
                    "mm": mm,
                    "pivot": MPoint(piv[0], piv[1], piv[2], 1.0),
                    "points": [],
                    "custom_color": preserved_colors.get(target),
                })

            # Reference override on the group makes everything under it unselectable
            cmds.setAttr(f"{grp}.overrideEnabled", True)
            cmds.setAttr(f"{grp}.overrideDisplayType", 2)
            for node in [grp] + [t["xform"] for t in self.trails]:
                for attr in ("translate", "rotate", "scale"):
                    cmds.setAttr(f"{node}.{attr}", lock=True)

            self.enable_viewport_trails()
            self.on_offset_toggled()
            self.register_callbacks()
            self.apply_outliner_visibility()
            self.apply_draw_style()
            self.apply_colors()
            self.apply_tick_style()
            self.apply_display_attributes()
            self.on_fade_preset_changed(self.current_fade_mode)
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def enable_viewport_trails(self):
        panel = self._capture_user_context()["panel"]
        if panel:
            cmds.modelEditor(panel, edit=True, motionTrails=True)
            self.trail_panels.add(panel)

    def disable_viewport_trails(self):
        for panel in self.trail_panels:
            if cmds.modelPanel(panel, exists=True):
                cmds.modelEditor(panel, edit=True, motionTrails=False)
        self.trail_panels.clear()

    def apply_draw_style(self):
        mode_val = self.DRAW_STYLES.get(self.current_draw_style, 1)
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for t in self.trails:
                if cmds.objExists(t["shape"]):
                    cmds.setAttr(f"{t['shape']}.trailDrawMode", mode_val)
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def apply_colors(self):
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for t in self.trails:
                if not cmds.objExists(t["shape"]):
                    continue
                c = t.get("custom_color") or self.PALETTE[t["index"] % len(self.PALETTE)]
                cmds.setAttr(f"{t['shape']}.trailColor", c[0], c[1], c[2], type="double3")
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def apply_tick_style(self):
        """Apply 1:1 UI Size directly to motionTrailShape.keyframeSize without multiplying."""
        tc = self.key_tick_color
        sz = max(0.1, min(20.0, float(self.key_tick_size)))

        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for t in self.trails:
                shape = t["shape"]
                if cmds.objExists(shape):
                    cmds.setAttr(f"{shape}.keyframeSize", sz)
                    for col_attr in ("keyframeColor", "extraKeyframeColor", "activeKeyframeColor"):
                        if cmds.attributeQuery(col_attr, node=shape, exists=True):
                            cmds.setAttr(f"{shape}.{col_attr}", tc[0], tc[1], tc[2], type="double3")
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def apply_display_attributes(self):
        """Keep Frame Nums independent of Key Ticks visibility."""
        show_nums = cmds.checkBox(self.cb_frame_nums, query=True, value=True)
        show_ticks = cmds.checkBox(self.cb_key_ticks, query=True, value=True)

        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for t in self.trails:
                shape = t["shape"]
                if cmds.objExists(shape):
                    if cmds.attributeQuery("showFrames", node=shape, exists=True):
                        cmds.setAttr(f"{shape}.showFrames", show_nums)
                    if cmds.attributeQuery("showFrameMarkers", node=shape, exists=True):
                        cmds.setAttr(f"{shape}.showFrameMarkers", False)
                    if cmds.attributeQuery("showKeys", node=shape, exists=True):
                        cmds.setAttr(f"{shape}.showKeys", show_ticks)
                    if cmds.attributeQuery("showExtraKeys", node=shape, exists=True):
                        cmds.setAttr(f"{shape}.showExtraKeys", False)
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def apply_fade_frames(self, frames):
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for t in self.trails:
                if cmds.objExists(t["shape"]):
                    cmds.setAttr(f"{t['shape']}.postFrame", frames)
                    cmds.setAttr(f"{t['shape']}.preFrame", frames)
                    cmds.setAttr(f"{t['shape']}.fadeInoutFrames", frames)
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def _sync_keyframe_ticks(self, trail_entry, in_time, out_time):
        """Populate native keyframeTimes so Key Ticks and Frame Nums work independently."""
        shape = trail_entry["shape"]
        target = trail_entry["target"]

        if not cmds.objExists(shape) or not cmds.objExists(target):
            return

        show_ticks = cmds.checkBox(self.cb_key_ticks, query=True, value=True)
        show_nums = cmds.checkBox(self.cb_frame_nums, query=True, value=True)

        if not show_ticks and not show_nums:
            cmds.setAttr(f"{shape}.keyframeTimes", [], type="doubleArray")
            cmds.setAttr(f"{shape}.keyframeFlags", [], type="Int32Array")
            return

        keys = cmds.keyframe(target, query=True, time=(in_time, out_time), timeChange=True) or []
        sorted_keys = sorted(set(float(int(round(k))) for k in keys if in_time <= k <= out_time))
        flags = [1] * len(sorted_keys)

        cmds.setAttr(f"{shape}.keyframeTimes", sorted_keys, type="doubleArray")
        cmds.setAttr(f"{shape}.keyframeFlags", flags, type="Int32Array")
        if cmds.attributeQuery("extraKeyframeTimes", node=shape, exists=True):
            cmds.setAttr(f"{shape}.extraKeyframeTimes", [], type="doubleArray")

    def reset_trail_space(self):
        identity = [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for t in self.trails:
                if not cmds.objExists(t["xform"]):
                    continue
                opm = f"{t['xform']}.offsetParentMatrix"
                conns = cmds.listConnections(opm, plugs=True)
                if conns:
                    cmds.disconnectAttr(conns[0], opm)
                cmds.setAttr(opm, identity, type="matrix")
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def sync_camera_space(self):
        cam = self.reference_camera
        persp_cams = cmds.listCameras(perspective=True) or []

        for t in self.trails:
            xform = t["xform"]
            if not cmds.objExists(xform):
                continue

            opm = f"{xform}.offsetParentMatrix"
            if cam != "world" and cmds.objExists(cam):
                if not cmds.listConnections(opm, plugs=True):
                    cmds.connectAttr(f"{cam}.worldMatrix[0]", opm)

            for c in persp_cams:
                cmds.perCameraVisibility(xform, camera=c, hide=True, remove=True)

            if cam != "world" and cmds.objExists(cam):
                for c in persp_cams:
                    if c != cam:
                        cmds.perCameraVisibility(xform, camera=c, hide=True)

    # ------------------------------------------------------------------
    # AnimLayer-Safe World Evaluation
    # ------------------------------------------------------------------
    def _eval_world_point(self, trail_entry, frame):
        target = trail_entry["target"]
        plug = f"{target}.worldMatrix[0]"
        if frame == cmds.currentTime(query=True):
            mat = cmds.getAttr(plug)
        else:
            mat = cmds.getAttr(plug, time=frame)
        piv, off = trail_entry["pivot"], trail_entry["offset"]
        local = MPoint(piv.x + off[0], piv.y + off[1], piv.z + off[2], 1.0)
        world_piv = local * MMatrix(mat)
        return [world_piv.x, world_piv.y, world_piv.z]

    def _eval_camera_inverse(self, frame):
        if self.reference_camera != "world" and cmds.objExists(self.reference_camera):
            cam_mat = cmds.getAttr(f"{self.reference_camera}.worldMatrix[0]", time=frame)
            return MMatrix(cam_mat).inverse()
        return None

    # ------------------------------------------------------------------
    # Outward Priority Queue & Zero-Lag Idle Evaluation
    # ------------------------------------------------------------------
    def on_scene_edited(self, *_):
        """Called on DragRelease, graphEditorChanged, Undo, Redo, animLayerRefresh, or playback end."""
        if not cmds.window(self.WINDOW_NAME, exists=True):
            return
        if not cmds.checkBox(self.cb_on_off, query=True, value=True):
            return
        if not cmds.checkBox(self.cb_auto_update, query=True, value=True):
            return
        if self._pending_eval:
            return

        self._pending_eval = True
        cmds.evalDeferred(self._run_deferred_recalc)

    def _run_deferred_recalc(self):
        self._pending_eval = False
        self.recalculate_trails(force=False)

    def recalculate_trails(self, force=False):
        if self._is_recalculating:
            return
        if not cmds.window(self.WINDOW_NAME, exists=True):
            return
        if not cmds.checkBox(self.cb_on_off, query=True, value=True):
            return
        if not force and not cmds.checkBox(self.cb_auto_update, query=True, value=True):
            return
        if not self.trails:
            return

        self._is_recalculating = True
        try:
            valid_trails = [
                t for t in self.trails
                if cmds.objExists(t["target"]) and cmds.objExists(t["shape"])
            ]
            if not valid_trails:
                cmds.warning("Tracked objects no longer exist. Turning trail off.")
                cmds.checkBox(self.cb_on_off, edit=True, value=False)
                self.toggle_trail(False)
                return

            self.trails = valid_trails
            in_time, out_time = self.get_active_range()
            cur_time = cmds.currentTime(query=True)

            frames = list(range(in_time, out_time + 1))
            self.range_to_process = sorted(frames, key=lambda f: abs(cur_time - f))
            self.trail_length = len(self.range_to_process)
            self.first_tracked_frame = in_time

            self.sync_camera_space()
            cam_inv = self._eval_camera_inverse(cur_time)

            cmds.undoInfo(stateWithoutFlush=False)
            try:
                for t in self.trails:
                    if cmds.objExists(t["locator"]):
                        t["offset"] = cmds.getAttr(f"{t['locator']}.translate")[0]
                    piv, off = t["pivot"], t["offset"]
                    cmds.setAttr(
                        f"{t['marker']}.translate",
                        piv.x + off[0], piv.y + off[1], piv.z + off[2],
                    )
                    pt = self._eval_world_point(t, cur_time)
                    if cam_inv is not None:
                        p = MPoint(pt[0], pt[1], pt[2], 1.0) * cam_inv
                        pt = [p.x, p.y, p.z]

                    if len(t["points"]) != self.trail_length:
                        t["points"] = [list(pt) for _ in range(self.trail_length)]
                    else:
                        cur_idx = int(round(cur_time)) - self.first_tracked_frame
                        if 0 <= cur_idx < self.trail_length:
                            t["points"][cur_idx] = pt

                    cmds.setAttr(f"{t['shape']}.startTime", self.first_tracked_frame)
                    cmds.setAttr(
                        f"{t['shape']}.points",
                        self.trail_length,
                        *t["points"],
                        type="pointArray",
                    )
                    self._sync_keyframe_ticks(t, in_time, out_time)
            finally:
                cmds.undoInfo(stateWithoutFlush=True)
        finally:
            self._is_recalculating = False

        self._eval_started = time.time()
        self._timer.start()

    def step_idle_calculation(self):
        """Evaluate frames for a few ms, then write each trail's points once."""
        if not self.range_to_process or not self.trails:
            self._timer.stop()
            return
        if self._is_recalculating or cmds.play(query=True, state=True):
            return

        trails = [
            t for t in self.trails
            if cmds.objExists(t["shape"]) and cmds.objExists(t["target"])
            and len(t["points"]) == self.trail_length
        ]
        deadline = time.time() + self.BATCH_SECONDS

        cmds.undoInfo(stateWithoutFlush=False)
        try:
            while self.range_to_process:
                frame = self.range_to_process.pop(0)
                idx = frame - self.first_tracked_frame
                if 0 <= idx < self.trail_length:
                    cam_inv = self._eval_camera_inverse(frame)
                    for t in trails:
                        pt = self._eval_world_point(t, frame)
                        if cam_inv is not None:
                            p = MPoint(pt[0], pt[1], pt[2], 1.0) * cam_inv
                            pt = [p.x, p.y, p.z]
                        t["points"][idx] = pt
                if time.time() >= deadline:
                    break

            for t in trails:
                cmds.setAttr(
                    f"{t['shape']}.points",
                    self.trail_length,
                    *t["points"],
                    type="pointArray",
                )
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

        if not self.range_to_process:
            self._timer.stop()
            print(
                f"[AR_MotionTrail] {self.trail_length} frames x {len(trails)} object(s) "
                f"in {time.time() - self._eval_started:.2f}s"
            )

    # ------------------------------------------------------------------
    # Persistent ScriptJobs (Parented to Window)
    # ------------------------------------------------------------------
    def register_persistent_script_jobs(self):
        self.kill_script_jobs()

        all_events = set(cmds.scriptJob(listEvents=True) or [])
        for event in (
            "DragRelease",
            "graphEditorChanged",
            "Undo",
            "Redo",
            "animLayerRefresh",
        ):
            if event in all_events:
                self.script_jobs.append(
                    cmds.scriptJob(
                        event=[event, _on_scene_edited_cb],
                        parent=self.window,
                        compressUndo=True,
                        killWithScene=True,
                    )
                )

        self.script_jobs.append(
            cmds.scriptJob(
                ct=["playingBack", _on_scene_edited_cb],
                parent=self.window,
                compressUndo=True,
                killWithScene=True,
            )
        )

    def kill_script_jobs(self):
        jobs_to_kill = list(self.script_jobs)
        self.script_jobs = []
        for job_id in jobs_to_kill:
            if cmds.scriptJob(exists=job_id):
                try:
                    cmds.scriptJob(kill=job_id, force=True)
                except RuntimeError:
                    cmds.evalDeferred(
                        lambda jid=job_id: cmds.scriptJob(kill=jid, force=True)
                        if cmds.scriptJob(exists=jid)
                        else None
                    )


    def delete_trail_geometry(self, keep_trackers=False):
        self.remove_callbacks()
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            for t in self.trails:
                if cmds.objExists(t["mm"]):
                    cmds.delete(t["mm"])
            for group in (self.TRAIL_GROUP, self.OFFSET_GROUP):
                if cmds.objExists(group):
                    cmds.delete(group)
            if not keep_trackers:
                for node in cmds.ls("AR_trail_mesh_tracker_*") or []:
                    if cmds.objExists(node):
                        cmds.delete(node)
        finally:
            cmds.undoInfo(stateWithoutFlush=True)

    def cleanup_scene(self):
        self._timer.stop()
        self.kill_script_jobs()
        self.delete_trail_geometry(keep_trackers=False)
        self.trails = []
        self.range_to_process = []


def launch():
    global _ACTIVE_TRAIL_UI
    if _ACTIVE_TRAIL_UI:
        _ACTIVE_TRAIL_UI.cleanup_scene()
    _ACTIVE_TRAIL_UI = ARMotionTrail()


if __name__ == "__main__":
    launch()
