# SPDX-License-Identifier: GPL-3.0-or-later
"""English string catalog for Scan Studio for Epson."""
from __future__ import annotations

STRINGS: dict[str, str] = {
    # Common
    "common.idle": "Ready",
    "common.close": "Close",
    "common.cancel": "Cancel",
    "common.none": "None",
    "common.error_prefix": "Error: {err}",
    "common.log_mirror_title": "Status / Log",
    "common.ir_badge_focus": "{lens} · Focus {focus_mm:.1f}mm",

    # Toolbar
    "toolbar.status_disconnected": "● Disconnected",
    "toolbar.status_simulation": "● Simulation",
    "toolbar.status_connected": "● {status}",
    "toolbar.no_scanner": "No Epson scanner detected",
    "toolbar.refresh": "Refresh",
    "toolbar.simulation": "Simulation",
    "toolbar.tab1_short": "1. Flatbed TPU",
    "toolbar.tab2_short": "2. Develop",
    "toolbar.tab1_full": "1. Flatbed TPU Preview && Framing",
    "toolbar.tab2_full": "2. Develop && IR Dust Check",
    "toolbar.zen": "Zen (Tab)",
    "toolbar.zen_tip": "Collapse left/right panels to show only the canvas (Tab)",
    "toolbar.connect": "Connect / Diag",
    "toolbar.about": "About",
    "toolbar.help_tip": "Show keyboard shortcuts and tips",
    "toolbar.lang_tip": "Switch UI language (Korean / English)",

    # Tab 1 Action Bar
    "action.overview": "Overview",
    "action.overview_tip": "Scan a full flatbed overview preview at the selected DPI.",
    "action.ov_dpi_150": "150 DPI (Fast)",
    "action.ov_dpi_300": "300 DPI (Fine)",
    "action.ov_dpi_600": "600 DPI (Ultra)",
    "action.ov_dpi_tip": "Overview scan resolution (150: Fast · 300: Fine · 600: Ultra)",
    "action.focus_cal": "Focus Cal",
    "action.focus_cal_tip_tpu1": "Measure optimal holder focus height for the TPU1 6400 DPI lens.",
    "action.focus_cal_tip_unsupported": "Holder-height focus calibration is only supported on TPU1 Film Holder mode (6400 DPI lens).",
    "action.auto_fit": "Auto Fit",
    "action.auto_fit_tip": (
        "Detect dark holder/film borders in the overview and snap frame edges automatically.\n"
        "Default: all frames (or multi-selected) · Shift+Click: selected frames only"
    ),
    "action.inset_label": "Inset:",
    "action.inset_tip": "Safety inset margin (mm) inward from detected edges",
    "action.landscape": "Landscape",
    "action.portrait": "Portrait",
    "action.rot_ccw_tip": "Rotate view 90° CCW (keeps frame numbers)",
    "action.rot_cw_tip": "Rotate view 90° CW (keeps frame numbers)",
    "action.flip_h": "⇄ Flip H",
    "action.flip_h_tip": "Mirror preview, develop, and saved output horizontally for emulsion-up ANR glass scans. (Saved per source)",
    "action.flip_v": "⇅ Flip V",
    "action.flip_v_tip": "Flip view vertically (normalized to 180° + horizontal flip, keeps frame numbers)",
    "action.rot_ccw_tip_cur": "Rotate 90° CCW · Current: {summary}",
    "action.rot_cw_tip_cur": "Rotate 90° CW · Current: {summary}",
    "action.flip_h_tip_cur": "Flip horizontal (per source) · Current: {summary}",
    "action.flip_v_tip_cur": "Flip vertical (180° + Flip H) · Current: {summary}",
    "action.overview_dev": "Invert",
    "action.zoom_out_tip": "Zoom out (Ctrl+Wheel)",
    "action.zoom_reset_tip": "Reset zoom to 100%",
    "action.zoom_in_tip": "Zoom in (Ctrl+Wheel)",
    "action.preset_label": "Presets:",
    "action.preset_tip_holder": "Load {label} holder frame layout",
    "action.preset_tip_wide": "Load {label} wide 2-column frame layout",
    "action.custom_grid": "Custom Grid...",
    "action.custom_grid_tip": "Generate a custom frame grid by film format and cols×rows count.",
    "action.auto_fit_after_overview": "Auto-Fit Preview",
    "action.auto_fit_after_overview_tip": "Automatically fit current frame boundaries right after an overview scan finishes.",

    # Holder presets
    "preset.narrow.v700_35mm_12": "35mm ×12",
    "preset.narrow.v700_120_6x45": "120 6×4.5",
    "preset.narrow.v700_120_6x6": "120 6×6",
    "preset.narrow.v700_120_6x7": "120 6×7",
    "preset.narrow.v700_120_6x9": "120 6×9",
    "preset.narrow.v700_120_6x10": "120 6×10",
    "preset.narrow.v700_4x5_2": "4×5 ×2",
    "preset.narrow.v700_slide_12": "Slide ×12",
    "preset.wide.v700_35mm_12": "35mm ×24",
    "preset.wide.v700_120_6x45": "6×4.5 ×8",
    "preset.wide.v700_120_6x6": "6×6 ×6",
    "preset.wide.v700_120_6x7": "6×7 ×6",
    "preset.wide.v700_120_6x9": "6×9 ×4",
    "preset.wide.v700_120_6x10": "6×10 ×4",
    "preset.wide.v700_4x5_2": "4×5 ×2",
    "preset.wide.v700_slide_12": "Slide ×12",

    # View orientation summary
    "view.landscape_270": "270° (Landscape)",
    "view.portrait_0": "0° (Portrait)",
    "view.flip_h_suffix": "{base} · Flipped H",

    # Tab 1 Left Rail: Scan Controls
    "scan.group_title": "Scan Settings",
    "scan.source_label": "Source:",
    "scan.source_tpu": "TPU1 Film Holder (6400 DPI · Focus ~3.0mm)",
    "scan.source_tpu2": "TPU2 8×10 Glass (4800 DPI · Focus 0.0mm)",
    "scan.source_flatbed": "Flatbed Reflective (4800 DPI · Focus 0.0mm)",
    "scan.film_label": "Film Type:",
    "scan.film_color_neg": "Color Negative (C-41)",
    "scan.film_bw_neg": "B&W Negative",
    "scan.film_positive": "Positive Slide (E-6)",
    "scan.dpi_label": "Resolution:",
    "scan.dpi_max_optical": "{dpi} DPI (Max Optical)",
    "scan.chk_ir": "Scan IR (dust && scratch)",
    "scan.ir_tip_supported": "Use the TPU1 hardware infrared (IR) pass to detect and remove dust/scratches (disabled for silver B&W).",
    "scan.ir_tip_unsupported": "Hardware IR dust & scratch removal is only supported on TPU1 Film Holder mode (6400 DPI lens).",
    "scan.wf_immediate": "Auto Save",
    "scan.wf_develop_first": "Develop First",
    "scan.wf_tip": (
        "Auto Save: export directly to the output folder right after each scan\n"
        "Develop First: stage raw scans in a temp disk queue, then develop and batch export in Tab 2"
    ),
    "scan.btn_single": "Scan Selected Frames",
    "scan.btn_batch": "Scan Checked Frames",
    "scan.btn_cancel": "Cancel",

    # Export Settings Group
    "export.group_title": "Export Settings",
    "export.fmt_label": "Format:",
    "export.fmt_tif": "16-bit TIFF (Developed)",
    "export.fmt_jpg": "8-bit JPEG (Developed)",
    "export.fmt_both": "16-bit TIFF + JPEG",
    "export.fmt_linear_tif": "16-bit Linear Raw TIFF",
    "export.fmt_linear_both": "16-bit Linear Raw + Developed TIFF",
    "export.jpg_quality_label": "JPEG Quality:",
    "export.jpg_quality_tip": "JPEG compression quality (1-100%, default 100%)",
    "export.prefix_label": "File Prefix:",
    "export.start_label": "Start #:",
    "export.start_tip": "Sequential numbering starts here and auto-increments after each batch.",
    "export.dir_label": "Output Folder:",
    "export.btn_dir": "Browse",
    "export.btn_dir_tip": "Choose output folder for exported scans",
    "export.btn_open_dir": "Open",
    "export.btn_open_dir_tip": "Open the current output folder in Explorer/Finder",
    "export.dir_placeholder": "Output folder path",
    "export.chk_overwrite": "Avoid overwrite (_2, _3)",
    "export.chk_dump_raw_ir": "Also dump raw RGB+IR TIFFs",
    "export.chk_dump_raw_ir_tip": "Save unmodified 16-bit RGB/IR TIFFs and diagnostics JSON under ir_raw_dumps/.",
    "export.dlg_choose_dir": "Select Output Folder",
    "export.dlg_open_fail_title": "Failed to Open Output Folder",
    "export.dlg_open_fail_body": "Could not create or open output folder:\n{target}\n\n{exc}",
    "export.counter_log": "[Counter] Next start number auto-incremented: {start} → {next_num} ({count} frame(s))",

    # Tab 1 Frame List
    "frame_list.group_title": "Frames",
    "frame_list.tooltip": "Ctrl+Click multi-select · Drag empty area to add · Right-click enable/disable · Del remove · Keys 1-9 CMY·D",
    "frame_list.btn_add": "+ Add",
    "frame_list.btn_add_tip": "Manually add a new scan frame.",
    "frame_list.btn_remove": "− Del",
    "frame_list.btn_remove_tip": "Remove selected frame(s) (Delete).",
    "frame_list.btn_unscanned": "Unscanned",
    "frame_list.btn_unscanned_tip": "Uncheck already-scanned frames and check only unscanned frames.",
    "frame_list.btn_renumber": "Renumber",
    "frame_list.btn_renumber_tip": "Renumber frames left-to-right, top-to-bottom in the current view.",
    "frame_list.selected_count": "Sel: {count}",
    "frame_list.selected_count_multi": "Sel: {count} (Batch)",
    "frame_list.status_scanned": "Scanned",
    "frame_list.status_unscanned": "Unscanned",

    # Noritsu Pad & Grade Bar
    "noritsu.group_title": "Noritsu CMY · D",
    "noritsu.hint": "Keys 1-9 · Shift: ±5 steps",
    "noritsu.hint_bar": "Keys 1-9 grade · Shift: ±5 steps",
    "noritsu.tip_c_neg": "Decrease Cyan / Increase Red (-C · Key 7 · Shift: 5 steps)",
    "noritsu.tip_m_neg": "Decrease Magenta / Increase Green (-M · Key 8 · Shift: 5 steps)",
    "noritsu.tip_y_neg": "Decrease Yellow / Increase Blue (-Y · Key 9 · Shift: 5 steps)",
    "noritsu.tip_c_pos": "Increase Cyan (+C · Key 4 · Shift: 5 steps)",
    "noritsu.tip_m_pos": "Increase Magenta (+M · Key 5 · Shift: 5 steps)",
    "noritsu.tip_y_pos": "Increase Yellow (+Y · Key 6 · Shift: 5 steps)",
    "noritsu.tip_d_neg": "Decrease Density / Brighter (-D · Key 1 · Shift: 5 steps)",
    "noritsu.tip_reset": "Reset Noritsu CMY · D (N · Key 2)",
    "noritsu.tip_d_pos": "Increase Density / Darker (+D · Key 3 · Shift: 5 steps)",
    "noritsu.lock_on": "● Color/Exp Lock ON",
    "noritsu.lock_off": "○ Color/Exp Lock",
    "noritsu.lock_tip_slide": "Lock base exposure/levels across the entire slide holder.",
    "noritsu.lock_tip_neg": "Lock film base, density, and white balance across the entire holder preview.",
    "noritsu.unselected": "None",
    "noritsu.rot_ccw_tip": "Rotate selected frame 90° CCW (-90°)",
    "noritsu.rot_cw_tip": "Rotate selected frame 90° CW (+90°)",
    "noritsu.rot_180_tip": "Rotate selected frame 180°",
    "noritsu.sld_none": "No slider adjustments",
    "noritsu.sld_none_default": "No slider adjustments (default)",
    "noritsu.sld_applied": "Slider adjustments: {items}",
    "noritsu.sld_exp": "Exp {val:+.2f} EV",
    "noritsu.sld_con": "Con {val:.2f}",
    "noritsu.sld_temp": "Temp {val:+.1f}",
    "noritsu.sld_tint": "Tint {val:+.1f}",
    "noritsu.sld_black": "Black {val:.1f}%",
    "noritsu.sld_white": "White {val:.1f}%",
    "noritsu.sld_sat": "Sat {val:.2f}",
    "noritsu.sld_sharp": "Sharp {val:.2f}",
    "noritsu.sld_flip": "Flip H",

    # Tab 2 Develop Controls & Panel
    "dev.slider_reset_tip": "Double-click: reset to default",
    "dev.orient_group": "Rotate && Flip",
    "dev.flip_h": "Flip Horizontal",
    "dev.border_label": "Border:",
    "dev.border_black_fill": "Fill Black",
    "dev.border_auto_crop": "Auto Crop",
    "dev.group_title": "Develop && IR",
    "dev.exp": "Exp EV",
    "dev.con": "Contrast",
    "dev.temp": "Temp",
    "dev.tint": "Tint",
    "dev.sat": "Sat",
    "dev.sharp": "Sharp",
    "dev.chk_ir": "IR v4 dust && scratch removal",
    "dev.ir_sens": "IR Sens",
    "dev.btn_reset": "Reset Adjustments",
    "dev.placeholder": "Scan frames in Tab 1 to preview developed results here.",
    "dev.meta_idle": "Waiting for scan",
    "dev.view_result": "AFTER (Develop + IR)",
    "dev.view_before": "BEFORE (Base)",
    "dev.view_negative": "Raw Negative",
    "dev.view_ir_mask": "IR Dust Mask",
    "dev.split_tip": "Drag the vertical divider to compare BEFORE / AFTER",
    "dev.clipping": "Clip J",
    "dev.clipping_tip": "Toggle shadow (blue) / highlight (red) clipping overlay (Key J)",
    "dev.straighten": "Straighten",
    "dev.straighten_tip": "Drag a horizontal or vertical guide line on the preview to level the image.",
    "dev.color_lock_tip": "Lock film base, density, and white balance across all frames in the holder.",
    "dev.save_current": "Save Current Frame",
    "dev.save_all": "Save All Frames",
    "dev.apply_all": "Apply to All",
    "dev.apply_all_tip": "Copy current develop, CMY·D, and IR settings to all queued frames (excludes rotation/flip).",
    "dev.clear_queue": "Clear Queue",
    "dev.clear_queue_tip": "Clear the Tab 2 queue and temporary disk cache files.",
    "dev.lock_tag": " · Color Lock",
    "dev.queue_tag": " · Queued",
    "dev.preview_error": "Preview error: {err}",

    # Preview Zoom Bar & Canvas
    "preview.fit": "Fit",
    "preview.fit_tip": "Fit to view (double-click)",
    "preview.zoom_out_tip": "Zoom out (mouse wheel)",
    "preview.zoom_in_tip": "Zoom in (mouse wheel)",
    "preview.one_to_one_tip": "View at 1:1 native pixels",
    "preview.hold_before": "BEFORE (Holding Space)",
    "preview.straighten_hint": "Drag a horizontal/vertical guide (Esc to cancel)",

    # Histogram
    "hist.no_data": "No histogram data",

    # Flatbed Canvas
    "canvas.default_area_label": "Epson TPU Flatbed Area",
    "canvas.empty_hint": (
        "{area_label} ({w_mm:.1f} × {h_mm:.1f} mm)\n"
        "Run 'Overview' or choose a holder preset.\n"
        "(Drag on an empty area to add a frame manually.)"
    ),
    "canvas.menu_renumber": "Renumber frames by current view (L→R, T→B)",
    "canvas.rot_badge_multi": "{rot:+.1f}° ({cnt} frames)",

    # Custom Grid Dialog
    "custom_grid.preset.custom": "Custom",
    "grid.title": "Generate Custom Grid",
    "grid.context": "Unit: {unit} ({w:.1f}×{h:.1f} mm) · View: {orient}",
    "grid.grp_fmt": "1. Film Format (in current view)",
    "grid.lbl_film_type": "Film Type:",
    "grid.lbl_frame_size": "Frame Size:",
    "grid.btn_swap": "↔ Swap",
    "grid.btn_swap_tip": "Swap frame width and height",
    "grid.lbl_gap_x": "Col:",
    "grid.lbl_gap_y": "Row:",
    "grid.lbl_gap": "Gap:",
    "grid.grp_count": "2. Grid Count",
    "grid.lbl_cols": "Cols:",
    "grid.lbl_rows": "×  Rows:",
    "grid.total_cuts": "Total: {count}",
    "grid.grp_opt": "3. Options",
    "grid.chk_order_by_view": "Number frames L→R, T→B in current view",
    "grid.overflow_auto_fit": "Auto-fit gaps & size inside bounds",
    "grid.overflow_clip": "Drop frames outside bounds",
    "grid.lbl_overflow": "If overflow:",
    "grid.btn_generate": "Generate Grid",
    "grid.fit_ok": "Required: {rw:.1f}×{rh:.1f} mm / Available: {aw:.1f}×{ah:.1f} mm (OK)",
    "grid.fit_auto": (
        "⚠ Exceeds available area ({aw:.1f}×{ah:.1f} mm) — auto-fit: {cols}×{rows} "
        "({fw:.1f}×{fh:.1f} mm, gap {gx:.1f}/{gy:.1f} mm)"
    ),
    "grid.fit_clip": "⚠ Exceeds available area ({aw:.1f}×{ah:.1f} mm) — dropped {dropped} outside ({kept} created)",

    # Shortcuts Help Dialog
    "shortcuts.title": "Shortcuts & Tips",
    "shortcuts.intro": "Shortcuts are paused while a text or numeric input box (prefix, start #, inset, etc.) has focus.",
    "shortcuts.sec_common": "1. Global Shortcuts (Tab 1 · Tab 2)",
    "shortcuts.common_tab": "Toggle Zen mode — collapse side panels to maximize the canvas (outside text inputs)",
    "shortcuts.common_1_9": "Noritsu CMY·D color & density grading (numpad and top-row digits)",
    "shortcuts.common_shift_1_9": "Noritsu CMY·D fast <b>±5 step</b> adjustment (also works with Shift+Click)",
    "shortcuts.common_2": "Reset Noritsu CMY·D for the active frame (<b>N</b>)",
    "shortcuts.sec_tab1": "2. Tab 1 — Flatbed TPU Preview & Framing",
    "shortcuts.tab1_wheel_key": "Wheel",
    "shortcuts.tab1_wheel": "Zoom anchored at mouse pointer (top-left if cursor is outside)",
    "shortcuts.tab1_drag_key": "Drag empty area",
    "shortcuts.tab1_drag": "Draw and add a new scan frame box",
    "shortcuts.tab1_rclick_frame_key": "Right-click frame",
    "shortcuts.tab1_rclick_frame": "Toggle include / exclude for scanning",
    "shortcuts.tab1_rclick_empty_key": "Right-click empty area",
    "shortcuts.tab1_rclick_empty": "Renumber frames L→R, T→B in the current view",
    "shortcuts.tab1_ctrl_click_key": "Click",
    "shortcuts.tab1_ctrl_click": "Multi-select frames for batch move and rotation",
    "shortcuts.tab1_del": "Delete selected frame(s) (Backspace works when canvas/list has focus)",
    "shortcuts.tab1_rot_key": "Drag rotate knob",
    "shortcuts.tab1_rot": "Free-rotate frame · {shift}+Drag: <b>15° snap</b> · Double-click: <b>reset 0°</b>",
    "shortcuts.tab1_autofit_key": "+ Auto Fit",
    "shortcuts.tab1_autofit": "Fit only selected frames during <b>Auto Fit</b> (default: all)",
    "shortcuts.sec_tab2": "3. Tab 2 — Develop & IR Dust Check",
    "shortcuts.tab2_space_key": "(Hold)",
    "shortcuts.tab2_space": "Instant <b>BEFORE</b> comparison — release to return to AFTER",
    "shortcuts.tab2_j": "Toggle shadow (blue) / highlight (red) clipping overlay",
    "shortcuts.tab2_wheel_key": "Wheel",
    "shortcuts.tab2_wheel": "Zoom preview with mouse wheel or Ctrl+Wheel (left-drag to pan when zoomed in)",
    "shortcuts.tab2_dclick_key": "Double-click preview",
    "shortcuts.tab2_dclick": "Reset immediately to <b>Zoom Fit</b>",
    "shortcuts.tab2_sld_key": "Double-click slider",
    "shortcuts.tab2_sld": "Reset individual develop, IR, or fine-rotation slider to default",
    "shortcuts.tab2_split": "Drag the vertical split curtain to compare BEFORE / AFTER",
    "shortcuts.tab2_straighten_key": "<b>Straighten</b> + {esc}",
    "shortcuts.tab2_straighten": "Drag a horizontal/vertical guide to level ({esc} to cancel)",
    "shortcuts.tab2_hud_key": "Hover HUD",
    "shortcuts.tab2_hud": "Live X/Y coordinates · RGB · L (luma) readout at pointer",
    "shortcuts.sec_tips": "4. Workflow Tips",
    "shortcuts.tip_wf_key": "Export workflow",
    "shortcuts.tip_wf": "<b>Auto Save</b> (direct export) vs <b>Develop First</b> (stage to Tab 2 disk queue, then batch export)",
    "shortcuts.tip_apply_all_key": "<b>Apply to All</b>",
    "shortcuts.tip_apply_all": "Copy current develop, CMY·D, and IR settings to all queued frames (keeps per-frame rotation/flip)",
    "shortcuts.tip_flip_key": "<b>⇄ Flip H</b> (ANR glass)",
    "shortcuts.tip_flip": "Horizontal mirror for emulsion-up 8×10 glass scans across preview, develop, and export (per source)",
    "shortcuts.tip_lock_key": "<b>Color/Exp Lock</b>",
    "shortcuts.tip_lock": "Pin holder-wide film base, density, and white balance across all frames",
    "shortcuts.tip_focus_key": "Focus Calibration",
    "shortcuts.tip_focus": "Click a table row or use {up} / {down} arrows to compare 100% crops",
    "shortcuts.tip_save_dir_key": "Default save folder",
    "shortcuts.tip_save_dir": "Windows & macOS: <code>~/Pictures/ScanStudioForEpson</code> (auto-created if missing)",

    # Focus Tutorial
    "focus_tut.dup_warning": (
        "Note: {height:.2f} mm has already been measured. "
        "If you adjusted the holder height, update 'Holder Height (mm)' to match."
    ),
    "focus_tut.s1_badge": "Step 1 / 3 · Measured 0 / 3-5",
    "focus_tut.s1_title": "Step 1: Setup & Baseline Measurement",
    "focus_tut.s1_body": (
        "1) On the main window, confirm a frame with sharp detail (text, grain, edges) is selected "
        "(or Center X/Y lies on the film). Center X/Y and DPI lock after the first scan.\n"
        "2) Set your baseline holder height (e.g. 2.50 mm) and click 'Scan 100% Crop & Measure' below."
    ),
    "focus_tut.s2_badge_same": "Step 2 / 3 · Measured {distinct} / 3-5",
    "focus_tut.s2_badge_dup": "Step 2 / 3 · {distinct} unique / min 3 ({count} total)",
    "focus_tut.s2_title": "Step 2: Change Holder Height & Repeat",
    "focus_tut.s2_body": (
        "Adjust the physical film holder height by one step "
        "(e.g. +0.50 mm / -0.50 mm, typically 2.0-4.0 mm on V700/V850).\n"
        "Be sure to update 'Holder Height (mm)' at the top before scanning again "
        "({remaining} more distinct height(s) needed to compare)."
    ),
    "focus_tut.s3_badge": "Step 3 / 3 · Measured {distinct} / 3-5 (Ready)",
    "focus_tut.s3_badge_many": "Step 3 / 3 · {distinct} heights (Ready)",
    "focus_tut.s3_title": "Step 3: Compare Results & Lock Best Height",
    "focus_tut.s3_body": (
        "Compare sharpness on the chart and table (click rows or use ↑/↓ keys to inspect 100% crops).\n"
        "Optionally take 1-2 fine scans around the peak (±0.25 mm)."
    ),
    "focus_tut.best_callout": (
        "★ Recommended height: {height:.2f} mm (Sharpness {score:.2f}) — "
        "set your film holder adjusters to {height:.2f} mm and start scanning."
    ),
    "focus_tut.prompt_title": "Focus Calibration — Tutorial",
    "focus_tut.prompt_heading": "Start in guided tutorial mode?",
    "focus_tut.prompt_desc": (
        "Follow step-by-step prompts across 3-5 holder heights "
        "to easily find the sharpest focus setting."
    ),
    "focus_tut.btn_yes": "Start Tutorial",
    "focus_tut.btn_no": "Standard Mode",
    "focus_tut.chk_skip": "Don't ask again (open in Standard Mode)",
    "focus_tut.btn_complete": "Finish Tutorial",
    "focus_tut.btn_exit": "Standard Mode",

    # Focus Calibration Dialog
    "focus_cal.unsupported_title": "Focus Calibration",
    "focus_cal.unsupported_body": (
        "Holder-height focus calibration is only available in 'TPU1 Film Holder (6400 DPI lens)' mode.\n"
        "TPU2 8x10 glass and Flatbed reflective modes use a fixed 0.0 mm glass focus plane."
    ),
    "focus_cal.title": "Epson Focus Calibration Helper (Holder Height)",
    "focus_cal.info": (
        "Epson V700/V800/V850 use fixed-focus lenses. Adjust the film holder feet (or shims) and compare "
        "Laplacian variance sharpness scores on 100% center crops to find the optimal height."
    ),
    "focus_cal.chart_empty": "Run 100% crop scans at different holder heights\nto plot the sharpness curve here.",
    "focus_cal.chart_best": "Best {height:.2f}mm",
    "focus_cal.chart_xaxis": "Holder Height (mm)",
    "focus_cal.lbl_height": "Holder Height (mm):",
    "focus_cal.lbl_cx": "Center X (mm):",
    "focus_cal.lbl_cy": "Center Y (mm):",
    "focus_cal.btn_scan": "Scan 100% Crop && Measure",
    "focus_cal.btn_scanning": "Scanning...",
    "focus_cal.btn_cancel": "Stop",
    "focus_cal.grp_crop": "100% Crop Preview",
    "focus_cal.crop_waiting": "Waiting for scan",
    "focus_cal.grp_chart": "Sharpness vs. Holder Height (Laplacian Variance)",
    "focus_cal.col_height": "Height (mm)",
    "focus_cal.col_lap": "Laplacian Score",
    "focus_cal.col_ten": "Tenengrad",
    "focus_cal.col_note": "Note",
    "focus_cal.best_none": "Best height: no measurements yet",
    "focus_cal.best_fmt": "Best holder height: {height:.2f} mm (Sharpness {score:.2f})",
    "focus_cal.btn_tutorial_start": "Start Tutorial",
    "focus_cal.btn_tutorial_stop": "Exit Tutorial",
    "focus_cal.btn_clear": "Clear Results",
    "focus_cal.lock_tip": "Locked after the first scan so measurements share the same target and DPI. Click 'Clear Results' to change.",
    "focus_cal.status_start": "Starting focus calibration crop scan...",
    "focus_cal.status_cancel_req": "Requesting scan cancel...",
    "focus_cal.status_preview": "Preview: {height:.2f}mm (Sharpness {score:.1f})",
    "focus_cal.status_tut_done": "Tutorial complete — set your holder height to {height:.2f} mm and start scanning.",
    "focus_cal.status_done": "Measured ({height:.2f}mm, Sharpness {score:.1f})",
    "focus_cal.status_cancelled": "Measurement cancelled",
    "focus_cal.err_title": "Focus Calibration Error",
    "focus_cal.err_body": "Crop scan failed:\n{err}",
    "focus_cal.note_best": "★ Best Sharpness",

    # About dialog
    "about.title": "About — {app_name}",
    "about.html": (
        "<p><b>{app_name} v{version}</b></p>"
        "<p>Open-source scanning &amp; developing studio for Epson Perfection V700 / V750 / V800 / V850 "
        "(GT-X900 / GT-X970 / GT-X980) flatbed film scanners.<br>"
        "License: <code>GPL-3.0-or-later</code></p>"
        "<p>"
        '• <b>GitHub:</b> <a href="https://github.com/presstheshutter/scan-studio-for-epson" '
        'style="color:#93c5fd;">github.com/presstheshutter/scan-studio-for-epson</a><br>'
        '• <b>Bug Reports (Issues):</b> <a href="https://github.com/presstheshutter/scan-studio-for-epson/issues" '
        'style="color:#93c5fd;">github.com/presstheshutter/scan-studio-for-epson/issues</a><br>'
        '• <b>Support (Ko-fi):</b> <a href="https://ko-fi.com/presstheshutter" '
        'style="color:#93c5fd;">ko-fi.com/presstheshutter</a>'
        "</p>"
        '<p style="color:#9a9a9a;">'
        "Note: This is an independent open-source project maintained in my spare time (provided AS-IS). "
        "Manufacturer names (Epson, etc.) are used solely to identify hardware compatibility."
        "</p>"
    ),

    # Main Window dialogs / logs / status
    "mw.export_ok": "[Saved] F{idx} → {path}",
    "mw.export_fail": "[Save Failed] F{idx}: {err}",
    "mw.apply_all_log": "[Apply All] Copied F{src} develop settings to {cnt} other frame(s).",
    "mw.unsaved_title": "Unsaved Queue",
    "mw.unsaved_body": "{unsaved} unsaved frame(s) remain in the Tab 2 queue.\nHow would you like to proceed?",
    "mw.unsaved_append": "Append to Existing Queue",
    "mw.unsaved_clear": "Clear Queue and Start Fresh",
    "mw.low_space_title": "Low Temp Disk Space",
    "mw.low_space_body": (
        "Estimated Tab 2 disk queue size ({req_gb:.2f} GB) exceeds available "
        "temp space ({free_gb:.2f} GB).\nContinue anyway?"
    ),
    "mw.ir_small_area": "[IR Info] F{idx} ({w}×{h}px) is smaller than 128px; IR alignment will fall back to default offset.",
    "mw.mode_sim": "[Mode] Epson V700 simulator enabled",
    "mw.mode_usb": "[Mode] Real USB scanner mode",
    "mw.dir_replaced": "[Output Dir] Replaced unwritable path ('{old}') with default ('{new}').",
    "mw.select_frame_title": "No Selection",
    "mw.select_frame_body": "Select one or more frames to scan.",
    "mw.no_checked_title": "No Frames Checked",
    "mw.no_checked_body": "There are no checked frames to scan.",
    "mw.diag_log": "[Diag] {model} ({path}) | Optical {dpi} DPI | {lens} (Focus {focus_mm:.1f}mm) | {status}",
    "mw.ir_bw_auto_off": "[IR Info] Traditional silver B&W film blocks IR, so IR was disabled automatically (re-enable manually for C-41 B&W like XP2).",
    "mw.renumber_done": "[Renumber] Renumbered {count} frame(s) L→R, T→B in current view.",
    "mw.color_lock_ov_updated": "[Color Lock] Updated from new overview ({count} frame(s))",
    "mw.color_lock_ov_cleared": "[Color Lock] Released lock: no valid film found in new overview.",
    "mw.export_no_data": "[Save Info] No scan data for F{idx}.",
    "mw.export_all_no_data": "[Save Info] No scanned frames to save.",
    "mw.queue_staged": "[Queued] F{idx} ({w}×{h}px, {dpi} DPI)",
    "mw.queue_stage_fail": "[Queue Error] F{idx}: {err}",
    "mw.clear_queue_title": "Clear Queue",
    "mw.clear_queue_body": "Delete temporary files for {unsaved} unsaved frame(s).\nContinue?",
    "mw.clear_queue_done": "[Queue] Cleared queue and temporary cache files.",
    "mw.queue_ready_tab2": "[Tab 2 Queue] Scan finished — develop and export in Tab 2.",
    "mw.grid_note_auto": " (auto-fit applied)",
    "mw.grid_note_clip": " ({dropped} outside dropped)",
    "mw.grid_done": "[Custom Grid] Created {cols}×{rows} ({count} frames, {fw:.1f}×{fh:.1f}mm){note}",
    "mw.autofit_need_preview": "[Auto Fit] Run a full overview scan first.",
    "mw.autofit_no_frames": "[Auto Fit] No frames to adjust.",
    "mw.color_lock_autofit_updated": "[Color Lock] Updated after Auto Fit ({count} frame(s))",
    "mw.autofit_done": "[Auto Fit] Adjusted {changed} of {target} frame(s) (inset {inset:.1f}mm)",
    "mw.check_unscanned_done": "[Unscanned] Checked {unscanned} unscanned of {total} frame(s)",
    "mw.color_lock_off_status": "Holder Color/Exp Lock OFF (per-frame auto)",
    "mw.color_lock_off_log": "[Color Lock] Released",
    "mw.color_lock_need_scan_status": "Color Lock: run an overview or frame scan first.",
    "mw.color_lock_need_scan_log": "[Color Lock] Run an overview or frame scan first.",
    "mw.color_lock_on_status": "Holder Color/Exp Lock ON ({count} frame(s))",
    "mw.color_lock_on_log": "[Color Lock] Applied lock from {count} frame(s)",
    "mw.safe_close_status": "Closing safely: stopping active USB transfer...",
    "lang.name_ko": "Korean",
    "lang.name_en": "English",
    "mw.lang_switched": "[Language] Switched UI language to {lang}.",

    # IR Preview Labels
    "ir.mask_bw": "IR Mask: B&W negative unsupported",
    "ir.mask_dark_leader_dn": "IR Mask: skipped dark leader/blank area (IR base {ir_base:.0f} DN)",
    "ir.mask_dark_leader": "IR Mask: skipped dark leader/blank area",
    "ir.mask_skip_gt22": "IR Mask (safety skip: >22%)",
    "ir.mask_zero": "IR Mask (detected px: 0)",
    "ir.mask_count": "IR Mask (detected px: {count:,})",
    "ir.mask_no_data": "IR Mask: no IR data",
    "ir.mask_disabled": "IR Mask: IR removal off",

    # Workers
    "worker.cancelled": "Scan cancelled by user.",
    "worker.lens_hint": "[{lens} · Focus {focus_mm:.1f}mm]",
    "worker.diag_connecting": "Connecting to Epson flatbed and checking TPU status...",
    "worker.diag_done": "Diagnostics complete",
    "worker.diag_connected": "Connected: {model}",
    "worker.overview_done": "Overview complete {lens_hint}",
    "worker.overview_done_detail": "Overview complete {lens_hint} ({w}x{h}, {elapsed:.2f}s)",
    "worker.interlock_prefix": "[Bounds Safety] {err}",
    "worker.strip_label": "One-shot strip F{start}-F{end} ({count} frames)",
    "worker.wait_export_settle": "[{label}] Waiting for prior save & USB settle...",
    "worker.chunk_tag": "Batch {idx}/{total} · ",
    "worker.phase1_rgb": "[{tag}Pass 1 RGB {idx}/{total} · {label}] {lens_hint} {msg}",
    "worker.phase2_ir": "[{tag}Pass 2 IR {idx}/{total} · {label}] {lens_hint} {msg}",
    "worker.scan_done": "Scan complete {lens_hint}",
    "worker.scan_done_detail": "Scanned {total} frame(s) {lens_hint}",
    "worker.mem_skip_ir": " (IR skipped: low memory)",
    "worker.prog_overview": "{lens_hint} {msg}",
    "worker.prog_group": "[{label} ({idx}/{total})] {lens_hint} {msg}",
    "worker.prog_chunk_group": "[{tag}{label}] {lens_hint} {msg}",

    # Scanner
    "scanner.cancelled": "Epson scan cancelled by user.",
    "scanner.warmup_cancelled": "Epson lamp warm-up cancelled by user.",
    "scanner.fw_unresponsive": "Scanner USB firmware is not responding. Power-cycle the scanner and click 'Connect / Diag'.{err_tag}",
    "scanner.bad_reply": "Abnormal ESC/I-2 {op} reply (len={length}, hex={hex_str}) — power-cycle the scanner and click 'Connect / Diag'.",
    "scanner.warmup_progress": "Warming up Epson lamp... ({sec}s)",
    "scanner.warmup_poll_fail": "Epson warm-up status poll failed ({reason}, {sec:.0f}s)",
    "scanner.warmup_hw_err": "Epson hardware error during warm-up (FS F={hex_str})",
    "scanner.warmup_timeout": "Epson lamp warm-up timed out ({timeout:.0f}s)",
    "scanner.driver_guide": (
        "[Epson V-Series Driver Guide]\n"
        "• Windows: Verify the official Epson Perfection V700/V850 USB driver (usbscan.sys) is installed and the scanner is powered on.\n"
        "• macOS: Verify Homebrew libusb (brew install libusb), pyusb, and the USB connection."
    ),
    "scanner.st_hw_err": "Scanner hardware error",
    "scanner.st_cover_open": "TPU cover open",
    "scanner.st_tpu_ready": "TPU Ready",
    "scanner.st_flatbed_mode": "Flatbed reflective mode",
    "scanner.ir_no_reply": "No reply to ESC/I-2 IR enable (ESC #)",
    "scanner.ir_payload_no_reply": "No reply to ESC/I-2 IR enable payload",
    "scanner.usb_retry": "{label} (Retrying after USB recovery...)",
    "scanner.usb_unrecovered": (
        "{exc}\n"
        "Failed to recover scanner USB communication. Please power-cycle the scanner and click 'Connect / Diag'. "
        "(Windows: plug directly into a rear motherboard port and disable 'USB selective suspend'.)"
    ),
    "scanner.retry_failed": "ESC/I-2 scan retry failed: {label}",
    "scanner.ir_cooldown": "Settling scanner after previous IR pass...",
    "scanner.fsw_rejected": "ESC/I-2 FS W rejected (reply={reply}): {label}",
    "scanner.params_rejected": "ESC/I-2 scan parameters rejected (reply={reply}): {label}",
    "scanner.fsg_no_reply": "No reply to ESC/I-2 FS G: {label}",
    "scanner.fsg_nak": "ESC/I-2 FS G rejected (NAK): {label}",
    "scanner.resync_retry": "{label} (Retrying response resync...)",
    "scanner.fsg_short_reply_fail": "ESC/I-2 FS G short-reply resync failed (len={length}, hex={hex_str}): {label}",
    "scanner.fsg_bad_header": "ESC/I-2 FS G invalid block header (STX=0x{stx:02x}, hex={hex_str}): {label}",
    "scanner.warmup_retry_exceeded": "Epson warm-up retry limit exceeded (status=0x{status:02x}): {label}",
    "scanner.wait_ready": "{label} (Waiting for scanner ready...)",
    "scanner.start_err": "ESC/I-2 scan start error (FS G status=0x{status:02x}, FS F={fsf}): {label}",
    "scanner.hw_err_during_scan": "ESC/I-2 hardware error during scan (status=0x{status:02x}, hex={hex_str}): {label}",
    "scanner.hdr_resync_retry": "{label} (Retrying header resync...)",
    "scanner.fsg_abnormal_hdr": "ESC/I-2 FS G abnormal header (total={total} < expected={expected}, hex={hex_str}): {label}",
    "scanner.aborting_block": "Cancelling scan (finishing current block)...",
    "scanner.block_truncated": "ESC/I-2 block transfer interrupted (remaining={remaining} bytes): {label}",
    "scanner.block_err": "ESC/I-2 block {bi} error code (0x{err:02x}): {label}",
    "scanner.label_overview": "Receiving Epson overview ({dpi} DPI)",
    "scanner.label_gray": "Epson 16-bit linear B&W (1ch) scan ({dpi} DPI)",
    "scanner.label_rgb": "Epson 16-bit linear RGB scan ({dpi} DPI)",
    "scanner.label_ir": "Epson infrared (IR) dust scan ({dpi} DPI)",
    "scanner.ir_unsupported": "The selected scan source does not support infrared (IR) scanning.",

    # Simulator
    "sim.model_badge": "{name} [Simulation]",
    "sim.status_ready": "TPU simulator ready",
    "sim.overview_prog": "Scanning Epson overview ({unit} simulation)...",
    "sim.overview_done": "Epson overview complete",
    "sim.scan_prog": "Running Epson simulation scan ({dpi} DPI)...",
    "sim.scan_done": "Epson simulation scan complete",
    "sim.ir_prog": "Running Epson simulation IR scan ({dpi} DPI)...",
    "sim.ir_done": "Epson simulation IR scan complete",

    # Transport
    "transport.win_only": "EpsonUsbScanTransport(usbscan.sys) is Windows-only. Use EpsonLibUsbTransport on macOS/Linux.",
    "transport.win_path_missing": "Specified Epson USB path was not found: {path}",
    "transport.win_not_found": (
        "No Epson Perfection V700/V750/V800/V850 USB scanner found. "
        "Check power, USB cable, and the Windows Epson scanner driver (usbscan.sys)."
    ),
    "transport.win_open_fail": "Failed to open Epson USB device ({path}, WinError={err})",
    "transport.win_timeout_fail": "Failed to configure Epson USB timeouts (WinError={err})",
    "transport.win_not_open": "Epson USB device is not open.",
    "transport.win_write_fail": "Epson USB write failed (WinError={err})",
    "transport.win_read_fail": "Epson USB read failed (WinError={err})",
    "transport.libusb_missing": "pyusb / libusb is not installed. On macOS, run 'brew install libusb' and 'pip install pyusb'.",
    "transport.libusb_not_found": "No Epson Perfection V700/V750/V800/V850 USB device found.",
    "transport.libusb_op_set_cfg": "set_configuration",
    "transport.libusb_op_claim": "claim_interface",
    "transport.libusb_op_write": "write",
    "transport.libusb_op_read": "read",
    "transport.libusb_no_ep": "Could not find Epson USB Bulk IN/OUT endpoints.",
    "transport.libusb_busy": (
        "Epson libusb {op} failed: {exc}\n"
        "Another application is using the scanner. Quit Image Capture, Preview, Epson Scan, "
        "and Epson Scanner Monitor completely, then try again."
    ),
    "transport.libusb_fail": "Epson libusb {op} failed: {exc}",
    "transport.libusb_not_open": "Epson libusb device is not open.",

    # Frame geometry interlock errors
    "geom.nan_coords": "Invalid coordinates (NaN/Inf): unit={unit}, req=({x}, {y}, {w}, {h}), bounds=({aw}, {ah})",
    "geom.out_of_range": "Scan bounds out of range: unit={unit}, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm (require x>=0, y>=0, w>0, h>0, bounds={aw:.2f}×{ah:.2f} mm)",
    "geom.exceeds_bounds": "Scan area exceeds {unit} physical bounds: req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) -> end=({x1:.2f}, {y1:.2f}) > bounds=({aw:.2f}, {ah:.2f}) mm",
    "geom.too_small_area": "Effective scan area too small: unit={unit}, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm, clamp=({cx:.2f}, {cy:.2f}, {cw:.2f}, {ch:.2f}) mm",
    "geom.bad_box": "F{idx} invalid frame size/position: x={x}, y={y}, w={w}, h={h}, rot={rot}",
    "geom.below_min_mm": "F{idx} below minimum frame size: {w:.2f}×{h:.2f} mm < min {min_mm:.1f}×{min_mm:.1f} mm",
    "geom.below_min_px": "F{idx} scan pixel dimensions too small ({w_px}×{h_px}px < min {min_px}×{min_px}px, dpi={dpi})",
    "geom.rot_out_of_bounds": "F{idx} rotated frame (∠{rot:+.1f}°) exceeds {unit} bounds: corners={corners}, bounds={aw:.2f}×{ah:.2f} mm",
    "geom.rot_aabb_clamped": "F{idx} rotated AABB clipping detected (∠{rot:+.1f}°): AABB={aw:.2f}×{ah:.2f} mm < required={tw:.2f}×{th:.2f} mm, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm",
    "geom.rot_aabb_oversized": "F{idx} rotated AABB oversized (∠{rot:+.1f}°): orig={w:.2f}×{h:.2f} mm, AABB={aw:.2f}×{ah:.2f} mm (area ratio={ratio:.2f}x > limit {limit:.2f}x)",

    # Processing errors
    "proc.tiff_gt_4gb": "TIFF file size exceeds 4 GB.",
    "proc.tiff_encode_fail": "TIFF encoding failed: {path}",
    "proc.ir_tiff_encode_fail": "IR TIFF encoding failed: {path}",
    "proc.ir_mask_png_encode_fail": "IR mask PNG encoding failed: {path}",
}
