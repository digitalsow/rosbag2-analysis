"""Optional Tk editor for bag selection, sensor settings and pipeline operations."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, font as tkfont

import yaml
from src.core.workflow_contract import GPS_PLOTS, enabled, set_enabled
from src.core.gnss_options import POSITION_PLOTS, gnss_options
from src.core.camera_context import camera_options, validate_camera_selection
from src.core.pipeline_result import OperationError
from src.core.sensor_controls import SENSOR_NUMERIC_OPTIONS, lidar_transport_options, source_rate
from src.user_interface.time_fields import display_utc, config_window, duration_text
from src.core.metadata_cache import read_snapshot

GNSS_MODES = {
    'auto': 'Automatisch nach Diagrammauswahl',
    'positions': 'Reduziert: nur GNSS-Positionen',
    'full': 'Vollständig: GNSS, IMU und Lage',
}

# ----------------------------
# Tooltip (ttk-friendly)
# ----------------------------
class Tooltip:
    def __init__(self, widget: tk.Widget, text: str):
        self.widget = widget
        self.text = text or ""
        self._tip: tk.Toplevel | None = None
        self._after_id: str | None = None

        widget.bind("<Enter>", self._schedule)
        widget.bind("<Leave>", self._hide)
        widget.bind("<ButtonPress>", self._hide)

    def set_text(self, text: str) -> None:
        self.text = text or ""

    def _schedule(self, _event=None):
        if not self.text.strip():
            return
        self._after_id = self.widget.after(400, self._show)

    def _show(self):
        if self._tip is not None or not self.text.strip():
            return

        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 8

        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        self._tip.wm_geometry(f"+{x}+{y}")

        label = ttk.Label(self._tip, text=self.text, padding=8, relief="solid")
        label.pack()

    def _hide(self, _event=None):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                # The widget may already be gone during window teardown.
                pass
            self._after_id = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


# ----------------------------
# YAML read/write
# ----------------------------
def load_yaml(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError("config.yaml root must be a mapping/dict")
    return data


def save_yaml(path: Path, data: Dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(
            data,
            f,
            sort_keys=False,
            default_flow_style=False,
            allow_unicode=True,
        )


# ----------------------------
# Cache readers
# ----------------------------
def load_time_ranges(time_ranges_path: Path) -> Dict[str, Tuple[str, str]]:
    if not time_ranges_path.exists():
        return {}
    with time_ranges_path.open("r", encoding="utf-8") as f:
        obj = json.load(f)

    out: Dict[str, Tuple[str, str]] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v):
                out[k] = (v[0], v[1])
    return out


def load_metadata(metadata_path: Path) -> Dict[str, Any]:
    if not metadata_path.exists():
        return {}
    with metadata_path.open("r", encoding="utf-8") as f:
        obj = json.load(f)
    return obj if isinstance(obj, dict) else {}


def extract_topics_for_bag(metadata: Dict[str, Any], rosbag_dir: str) -> List[str]:
    bag = metadata.get(rosbag_dir)
    if not isinstance(bag, dict):
        return []
    twmc = bag.get("topics_with_message_count")
    if not isinstance(twmc, list):
        return []
    topics: List[str] = []
    for item in twmc:
        if not isinstance(item, dict):
            continue
        tm = item.get("topic_metadata")
        if not isinstance(tm, dict):
            continue
        name = tm.get("name")
        if isinstance(name, str):
            topics.append(name)
    return sorted(set(topics))


def default_topics_for_bag(metadata, rosbag_dir):
    """Conservative camera defaults; every ROS image remains manually selectable.

    ROS Image also covers radar/LiDAR diagnostics. Prefer conventional camera
    image names, exclude derived sensor namespaces and unsupported transports.
    The topic suffix is a default-selection convention, not a codec guarantee.
    """
    bag = metadata.get(rosbag_dir)
    items = bag.get("topics_with_message_count", []) if isinstance(bag, dict) else []
    types = {}
    for item in items if isinstance(items, list) else []:
        topic = item.get("topic_metadata") if isinstance(item, dict) else None
        if (isinstance(topic, dict) and isinstance(topic.get("name"), str)
                and topic["name"].startswith("/")):
            types[topic["name"]] = topic.get("type")
    candidates = {}
    for name, ros_type in types.items():
        parts = name.lower().strip("/").split("/")
        if any(part.startswith(("lidar", "sonar", "radar", "halo")) for part in parts):
            continue
        base = parts[-2] if parts[-1] == "compressed" and len(parts) > 1 else parts[-1]
        if base != "image" and not base.startswith("image_"):
            continue
        if (ros_type == "sensor_msgs/msg/Image" or
                ros_type == "sensor_msgs/msg/CompressedImage" and parts[-1] == "compressed"):
            candidates[name] = ros_type
    compressed = {name for name, ros_type in candidates.items() if ros_type == "sensor_msgs/msg/CompressedImage"}
    camera = sorted(name for name, ros_type in candidates.items()
                    if name in compressed or name + "/compressed" not in compressed)
    # PointCloud2 also includes sonar/maps; retain the existing LiDAR convention.
    lidar = sorted(name for name, ros_type in types.items()
                   if ros_type == "sensor_msgs/msg/PointCloud2" and "lidar" in name.lower())
    return {"camera": camera, "lidar": lidar}


def bagfolder_name_from_rosbag_dir(rosbag_dir: str) -> str:
    return Path(rosbag_dir.rstrip("/")).name


# ----------------------------
# Preconditions loader + evaluator (static file)
# ----------------------------
def load_preconditions(preconditions_dir: Path) -> Dict[str, Dict[str, Any]]:
    pre_file = preconditions_dir / "preconditions.yaml"
    if not pre_file.exists():
        return {"plots": {}, "jobs": {}}

    with pre_file.open("r", encoding="utf-8") as f:
        root = yaml.safe_load(f) or {}
    if not isinstance(root, dict):
        return {"plots": {}, "jobs": {}}

    def _extract(section: str) -> Dict[str, Any]:
        sec = root.get(section, {}) or {}
        if not isinstance(sec, dict):
            return {}
        if "_preconditions" in sec and isinstance(sec["_preconditions"], dict):
            return sec["_preconditions"]
        return sec

    return {"plots": _extract("plots"), "jobs": _extract("jobs")}


def block_to_tooltip(block: Any) -> str:
    if not isinstance(block, dict):
        return ""
    if "all" in block and isinstance(block["all"], list):
        parts = []
        for r in block["all"]:
            if isinstance(r, dict):
                parts.append(f"- requires {r.get('type')}.{r.get('key')}")
        return "Preconditions (ALL):\n" + "\n".join(parts) if parts else ""
    if "any" in block and isinstance(block["any"], list):
        parts = []
        for r in block["any"]:
            if isinstance(r, dict):
                parts.append(f"- allows {r.get('type')}.{r.get('key')}")
        return "Preconditions (ANY):\n" + "\n".join(parts) if parts else ""
    return ""


def eval_rule(rule: Dict[str, Any], state: Dict[str, Dict[str, bool]]) -> bool:
    rtype = rule.get("type")
    key = rule.get("key")
    if not isinstance(rtype, str) or not isinstance(key, str):
        return False
    sec = state.get(rtype, {})
    return sec.get(key, False) is True


def eval_block(block: Any, state: Dict[str, Dict[str, bool]]) -> bool:
    if not isinstance(block, dict):
        return False
    if "all" in block:
        rules = block.get("all") or []
        if not isinstance(rules, list):
            return False
        return all(isinstance(r, dict) and eval_rule(r, state) for r in rules)
    if "any" in block:
        rules = block.get("any") or []
        if not isinstance(rules, list) or not rules:
            return False
        return any(isinstance(r, dict) and eval_rule(r, state) for r in rules)
    return False


# ----------------------------
# UI
# ----------------------------
class ConfigEditor(tk.Tk):
    def __init__(self, config_path: Path, cache_dir: Path, preconditions_dir: Path):
        super().__init__()
        self._configure_window()
        self.config_path = config_path
        # Closing the window is cancellation unless Save & Close succeeds.
        self.accepted = False
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.cache_dir = cache_dir
        self.preconditions_dir = preconditions_dir

        self.cfg: Dict[str, Any] = load_yaml(config_path)

        # Cache artifacts
        snapshot = read_snapshot(cache_dir, self.cfg.get('backend', {}).get('base_url'))
        self.time_ranges = load_time_ranges(snapshot.path('time_ranges.json'))
        self.post_time_ranges = load_time_ranges(snapshot.path('post_process_time_ranges.json'))
        self.metadata = load_metadata(snapshot.path('metadata.json'))

        # Preconditions
        self.pre = load_preconditions(preconditions_dir)
        self.plot_pre = self.pre.get("plots", {}) or {}
        self.job_pre = self.pre.get("jobs", {}) or {}
        self._initialize_variables()
        self._build()
        for var in (self._var_start, self._var_stop, self._var_post_start, self._var_post_stop):
            var.trace_add("write", lambda *_: self._refresh_durations())
        self._refresh_durations()
        self._var_camera_mode.trace_add("write", lambda *_: self._refresh_enabled_states())
        self._var_gnss_mode.trace_add("write", lambda *_: self._refresh_enabled_states())
        self.bind("<Escape>", lambda _event: self._cancel())
        self.bind("<Control-Return>", lambda _event: self._save_and_close())
        self._try_select_initial_bag()
        self._try_select_initial_post_bag()
        self._refresh_enabled_states()

    def _configure_window(self):
        self.title("Post Processing Config Helper")
        self.minsize(1180, 800)
        default_font = tkfont.nametofont("TkDefaultFont")
        default_font.configure(size=max(11, int(default_font.cget("size"))))
        self._topic_font = tkfont.nametofont("TkFixedFont").copy()
        self._topic_font.configure(size=12)
        style = ttk.Style(self)
        style.configure("Action.TButton", font=(default_font.cget("family"), 12, "bold"), padding=(20, 12))
        style.configure("TCheckbutton", padding=(2, 3))

        # Start maximized / full screen (best effort across platforms)
        try:
            self.state("zoomed")  # Windows
        except tk.TclError:
            try:
                self.attributes("-zoomed", True)  # some Linux WMs
            except tk.TclError:
                self.geometry("1280x900")

    def _initialize_variables(self):
        """Create all Tk variables before binding traces or selecting a bag."""
        self._var_rosbag_dir = tk.StringVar(value=str(self._get_cfg(["paths", "rosbag_dir"], "")))
        self._var_recording_profile = tk.StringVar(value=self.cfg.get('recording_profile', 'auto'))
        self._profile_message = tk.StringVar()
        self._profile_choices = dict(self.cfg.get('profile_assignments', {}))
        if self.cfg.get('recording_profile', 'auto') != 'auto':
            self._profile_choices[self._var_rosbag_dir.get()] = self.cfg['recording_profile']
        self._var_recording_profile.set(self._profile_choices.get(self._var_rosbag_dir.get(), 'auto'))
        self._var_bagfolder = tk.StringVar(value=str(self._get_cfg(["time_window", "bagfolder_name"], "")))
        self._var_start = tk.StringVar(value=display_utc(self._get_cfg(["time_window", "start_utc"], "")))
        self._var_stop = tk.StringVar(value=display_utc(self._get_cfg(["time_window", "stop_utc"], "")))

        # Post-processed selection (optional)
        self._var_post_rosbag_dir = tk.StringVar(value="")
        self._var_post_bagfolder = tk.StringVar(value=str(self._get_cfg(["time_window", "post_bagfolder_name"], "")))
        self._var_post_start = tk.StringVar(value=display_utc(self._get_cfg(["time_window", "post_start_utc"], "")))
        self._var_post_stop = tk.StringVar(value=display_utc(self._get_cfg(["time_window", "post_stop_utc"], "")))
        self._var_duration = tk.StringVar()
        self._var_post_duration = tk.StringVar()
        self._var_lidar_topics = tk.StringVar(value=", ".join(self._get_cfg(["lidar", "point_topics"], [])))
        self._var_lidar_target = tk.StringVar(value=self._get_cfg(["lidar", "target_frame"], "") or "")
        self._var_lidar_urdf = tk.StringVar(value=self._get_cfg(["lidar", "urdf_file"], "") or "")
        self._var_camera_topics = tk.StringVar(value=", ".join(self._get_cfg(["camera", "topics"], [])))
        self._var_camera_mode = tk.StringVar(value={"first_frame": "Erster Frame", "stream": "Stream"}.get(
            self._get_cfg(["camera", "mode"], "first_frame"), "Erster Frame"))
        self._var_camera_fps = tk.StringVar(value=str(self._get_cfg(["camera", "max_fps"], 10)))
        self._var_camera_overlay = tk.BooleanVar(value=self._get_cfg(["camera", "lidar_overlay"], False))
        self._var_camera_matches_only = tk.BooleanVar(value=self._get_cfg(["camera", "overlay_matches_only"], False))
        self._var_camera_detection = tk.BooleanVar(value=self._get_cfg(['camera','detection','enabled'], False))
        from src.core.camera_detection import DEFAULT_MODEL
        self._var_detection_model = tk.StringVar(value=self._get_cfg(['camera','detection','model'], DEFAULT_MODEL))
        gnss = gnss_options(self.cfg)
        self._var_gnss_mode = tk.StringVar(value=GNSS_MODES[gnss['mode']])
        self._var_gnss_every = tk.StringVar(value=str(gnss['sample_every']))
        self._sensor_numbers = {(section, key): tk.StringVar(value=str(self._get_cfg([section, key], default)))
                                for section, key, default, _ in SENSOR_NUMERIC_OPTIONS}
        self._sensor_number_widgets = {}
        self._source_rates = {}
        self._source_rate_widgets = {}
        self._source_rate_bars = {}
        for section in ('camera', 'lidar'):
            rate = source_rate(self._get_cfg([section, 'source_rate'], None))
            self._source_rates[section] = (tk.StringVar(value=str(rate['count']) if rate else ''),
                                           tk.StringVar(value=rate['unit'] if rate else 's'))
        self._sensor_bag = None
        self._bag_sensor_settings = {}

        self.job_vars: Dict[str, tk.BooleanVar] = {}
        self.aq_vars: Dict[str, tk.BooleanVar] = {}
        self.plot_vars: Dict[str, tk.BooleanVar] = {}

        self.job_widgets: Dict[str, ttk.Checkbutton] = {}
        self.aq_widgets: Dict[str, ttk.Checkbutton] = {}
        self.plot_widgets: Dict[str, ttk.Checkbutton] = {}

        self.tooltips: Dict[str, Tooltip] = {}  # key: "section:key"

    # ---- config access ----
    def _get_cfg(self, keys: List[str], default: Any) -> Any:
        section: Any = self.cfg
        for key in keys:
            if not isinstance(section, dict) or key not in section:
                return default
            section = section[key]
        return section

    def _set_cfg(self, keys: List[str], value: Any) -> None:
        section: Any = self.cfg
        for key in keys[:-1]:
            if key not in section or not isinstance(section[key], dict):
                section[key] = {}
            section = section[key]
        section[keys[-1]] = value

    # ---- build UI ----
    @staticmethod
    def _entry_row(parent, position, label, variable, width=34):
        ttk.Label(parent, text=label).grid(row=position, column=0, sticky="w", padx=(0, 8), pady=2)
        entry = ttk.Entry(parent, textvariable=variable, width=width)
        entry.grid(row=position, column=1, sticky="we", pady=2)
        return entry

    def _sensor_number(self, parent, position, section, key, label, hint):
        variable = self._sensor_numbers[(section, key)]
        entry = self._entry_row(parent, position, label, variable, width=18)
        caption = parent.grid_slaves(row=position, column=0)[0]
        self._sensor_number_widgets[(section, key)] = (caption, entry)
        Tooltip(entry, hint)

    def _build(self) -> None:
        # Keep the decision buttons visible even on smaller screens.
        actions = ttk.Frame(self, padding=(12, 10))
        actions.pack(side="bottom", fill="x")
        ttk.Button(actions, text="Save & Close", command=self._save_and_close,
                   style="Action.TButton", width=18).pack(side="right")
        ttk.Button(actions, text="Cancel", command=self._cancel,
                   style="Action.TButton", width=12).pack(side="right", padx=(0, 12))
        ttk.Label(actions, text="Strg+Enter: speichern und schließen\nEsc: abbrechen").pack(side="left")

        # Only lists scroll. Extra screen height belongs to the bag/topic lists
        # and operations, rather than to a movable canvas around the whole form.
        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=3, minsize=360)
        root.rowconfigure(2, weight=2, minsize=150)
        top = ttk.Panedwindow(root, orient="horizontal")
        top.grid(row=0, column=0, sticky="nsew")
        self._build_bag_lists(top)
        time_windows = self._build_time_windows(top)
        self._build_topic_list(top)

        sensors = ttk.Frame(root)
        sensors.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        sensors.columnconfigure((0, 1), weight=1, uniform="sensor")
        self._build_lidar_controls(sensors)
        self._build_camera_controls(sensors)
        note = self._build_operations(root)

        # Keep the stacked time forms visible at the smallest supported size.
        self.update_idletasks()
        root.rowconfigure(0, minsize=time_windows.winfo_reqheight())
        # Account for the actual font/DPI metrics: a smaller root would clip
        # controls even though the operation lists themselves can scroll.
        minimum_height = (time_windows.winfo_reqheight() + sensors.winfo_reqheight() + 150
                          + actions.winfo_reqheight() + note.winfo_reqheight() + 42)
        self.minsize(1180, minimum_height)

    def _build_bag_lists(self, top):
        bags = ttk.Notebook(top)
        top.add(bags, weight=1)

        # 1) Original bag selection
        bag_frame = ttk.Frame(bags, padding=10)
        bags.add(bag_frame, text="1) Original-Bag")

        self.bag_list = tk.Listbox(bag_frame, height=18, exportselection=False, width=28, font="TkDefaultFont")
        self._pack_scrolled_list(bag_frame, self.bag_list)

        self._bag_items = sorted(self.time_ranges.keys())
        for item in self._bag_items:
            self.bag_list.insert(tk.END, item)
        self.bag_list.bind("<<ListboxSelect>>", self._on_bag_selected)

        # 1b) Post-processed bag selection (optional)
        post_frame = ttk.Frame(bags, padding=10)
        bags.add(post_frame, text="Post-processed (optional)")
        gnss_frame = ttk.Frame(bags, padding=10)
        bags.add(gnss_frame, text="GNSS-Datenumfang")
        self._build_gnss_controls(gnss_frame)

        self.post_list = tk.Listbox(post_frame, height=18, exportselection=False, width=28, font="TkDefaultFont")
        self._pack_scrolled_list(post_frame, self.post_list)

        # Include 'none' option at top
        self._post_items = ["none"] + sorted(self.post_time_ranges.keys())
        for item in self._post_items:
            self.post_list.insert(tk.END, item)
        self.post_list.bind("<<ListboxSelect>>", self._on_post_selected)

    def _build_time_windows(self, top):
        time_windows = ttk.Frame(top)
        top.add(time_windows, weight=2)

        time_box = ttk.LabelFrame(time_windows, text="2) Original: Zeitfenster (UTC)", padding=10)
        time_box.pack(fill="x")

        grid = ttk.Frame(time_box)
        grid.pack(fill="x")

        grid.columnconfigure(1, weight=1)
        self._entry_row(grid, 0, "Bag-Pfad", self._var_rosbag_dir)
        self._entry_row(grid, 1, "Bag-Ordner", self._var_bagfolder)
        self._entry_row(grid, 2, "Start (UTC)", self._var_start)
        self._entry_row(grid, 3, "Ende (UTC)", self._var_stop)
        ttk.Label(grid, text="Gesamtdauer").grid(row=4, column=0, sticky="w", pady=2)
        ttk.Label(grid, textvariable=self._var_duration).grid(row=4, column=1, sticky="w", pady=2)
        from src.core.recording_profiles import load_profiles
        ttk.Label(grid, text='Aufnahmeprofil').grid(row=5, column=0, sticky='w')
        profile_select = ttk.Combobox(grid, state='readonly', textvariable=self._var_recording_profile,
            values=['auto', *load_profiles()])
        profile_select.grid(row=5, column=1, sticky='ew')
        profile_select.bind('<<ComboboxSelected>>', lambda _event: self._update_recording_profile())
        ttk.Label(grid, textvariable=self._profile_message, wraplength=320).grid(row=6, column=0, columnspan=2, sticky='w')

        btn_row = ttk.Frame(time_box)
        btn_row.pack(fill="x", pady=(8, 0))
        ttk.Button(btn_row, text="Gesamten Zeitraum verwenden", command=self._reset_time_from_cache).pack(side="left")

        post_time_box = ttk.LabelFrame(time_windows, text="Post-processed: Zeitfenster (UTC, optional)", padding=10)
        post_time_box.pack(fill="x", pady=(10, 0))

        pgrid = ttk.Frame(post_time_box)
        pgrid.pack(fill="x")
        pgrid.columnconfigure(1, weight=1)

        self._entry_row(pgrid, 0, "Bag-Ordner", self._var_post_bagfolder)
        self._entry_row(pgrid, 1, "Start (UTC)", self._var_post_start)
        self._entry_row(pgrid, 2, "Ende (UTC)", self._var_post_stop)
        ttk.Label(pgrid, text="Gesamtdauer").grid(row=3, column=0, sticky="w", pady=2)
        ttk.Label(pgrid, textvariable=self._var_post_duration).grid(row=3, column=1, sticky="w", pady=2)

        pbtn_row = ttk.Frame(post_time_box)
        pbtn_row.pack(fill="x", pady=(8, 0))
        ttk.Button(pbtn_row, text="Gesamten Zeitraum verwenden", command=self._reset_post_time_from_cache).pack(side="left")
        ttk.Button(pbtn_row, text="Keine Auswahl", command=self._set_post_none).pack(side="left", padx=8)
        return time_windows

    def _build_topic_list(self, top):
        topics_box = ttk.LabelFrame(top, text="3) Topics im Original-Bag (Mehrfachauswahl)", padding=10)
        top.add(topics_box, weight=2)

        ttk.Label(topics_box, text="Mehrere Topics: Strg / Shift + Klick").pack(anchor="w", pady=(0, 6))
        topic_list_frame = ttk.Frame(topics_box)
        topic_list_frame.pack(fill="both", expand=True)
        self.topics_list = tk.Listbox(topic_list_frame, height=12, width=36, font=self._topic_font,
                                     exportselection=False, selectmode="extended", activestyle="dotbox")
        self._pack_scrolled_list(topic_list_frame, self.topics_list)

    def _build_lidar_controls(self, sensors):
        lidar_box = ttk.LabelFrame(sensors, text="LiDAR-Viewer", padding=8)
        self.lidar_box = lidar_box
        lidar_box.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self._build_source_rate(lidar_box, 'lidar', 'Punktwolken je')
        lidar_tabs = ttk.Notebook(lidar_box)
        lidar_tabs.pack(fill='both', expand=True)
        lidar_box = ttk.Frame(lidar_tabs, padding=6)
        lidar_transport = ttk.Frame(lidar_tabs, padding=6)
        lidar_tabs.add(lidar_box, text='Auswahl / Wiedergabe')
        lidar_tabs.add(lidar_transport, text='Transport / Puffer')
        lidar_box.columnconfigure(1, weight=1)
        self._entry_row(lidar_box, 0, "Topics (CSV)", self._var_lidar_topics, width=18)
        self._entry_row(lidar_box, 1, "Zielframe (optional)", self._var_lidar_target, width=18)
        self._entry_row(lidar_box, 2, "URDF-Datei (optional)", self._var_lidar_urdf, width=18)
        ttk.Button(lidar_box, text="URDF auswählen", command=self._choose_lidar_urdf).grid(row=2, column=2, padx=6)
        ttk.Button(lidar_box, text="Markierte Topics übernehmen",
                   command=self._use_selected_lidar_topics).grid(row=0, column=2, padx=6)
        lidar_defaults = ttk.Button(lidar_box, text="Standardtopics verwenden",
                                    command=lambda: self._reset_sensor_topics("lidar"))
        lidar_defaults.grid(row=1, column=2, padx=6)
        Tooltip(lidar_defaults, "Ersetzt die Topic-Auswahl durch die LiDAR-PointCloud2-Topics dieses Bags.")
        ttk.Label(lidar_box, text="Ohne Zielframe/URDF gilt die Aufzeichnung.").grid(row=3, column=0, columnspan=3, sticky="w")
        lidar_transport.columnconfigure(1, weight=1)
        self._sensor_number(lidar_transport, 0, 'lidar', 'batch_max_frames', 'Frames je Batch',
                            '1–32, Standard 8. Mehr Frames amortisieren den HTTP-/Leseaufwand.')
        self._sensor_number(lidar_transport, 1, 'lidar', 'batch_max_bytes', 'Batchlimit (Byte)',
                            '4096–67108864; Standard 33554432 = 32 MiB, einschließlich ZIP und Manifest.')
        self._sensor_number(lidar_transport, 2, 'lidar', 'prefetch_batches', 'Vorlade-Batches',
                            '1–4, Standard 2. Mehr Vorlade-Batches benötigen mehr RAM. Keine zeitliche Drosselung der Anzeige.')

    def _build_camera_controls(self, sensors):
        camera_box = ttk.LabelFrame(sensors, text="Kamera-Viewer", padding=8)
        self.camera_box = camera_box
        camera_box.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self._build_source_rate(camera_box, 'camera', 'Bilder je')
        camera_tabs = ttk.Notebook(camera_box)
        camera_tabs.pack(fill='both', expand=True)
        camera_box = ttk.Frame(camera_tabs, padding=6)
        camera_transport = ttk.Frame(camera_tabs, padding=6)
        camera_tabs.add(camera_box, text='Auswahl / Wiedergabe')
        camera_tabs.add(camera_transport, text='Transport / Puffer')
        camera_box.columnconfigure(1, weight=1)
        self._entry_row(camera_box, 0, "Bildtopics (CSV)", self._var_camera_topics, width=18)
        ttk.Button(camera_box, text="Markierte Topics übernehmen",
                   command=self._use_selected_camera_topics).grid(row=0, column=2, padx=6)
        self.camera_mode_label = ttk.Label(camera_box, text="Modus")
        self.camera_mode_label.grid(row=1, column=0, sticky="w")
        self.camera_mode = ttk.Combobox(camera_box, textvariable=self._var_camera_mode, state="readonly",
                                      values=("Erster Frame", "Stream"))
        self.camera_mode.grid(row=1, column=1, sticky="ew", pady=2)
        camera_defaults = ttk.Button(camera_box, text="Standardtopics verwenden",
                                     command=lambda: self._reset_sensor_topics("camera"))
        camera_defaults.grid(row=1, column=2, padx=6)
        Tooltip(camera_defaults, "Ersetzt die Auswahl durch erkennbare Kamerabildtopics dieses Bags.\n"
                "Bevorzugt /compressed; Zstd und LiDAR-/Radar-Hilfsbilder werden nicht automatisch gewählt.\n"
                "Andere Bildtopics lassen sich weiterhin manuell übernehmen.")
        self.camera_fps = self._entry_row(camera_box, 2, "Max. Neuzeichnungen/s", self._var_camera_fps, width=18)
        self.camera_fps_label = camera_box.grid_slaves(row=2, column=0)[0]
        self.camera_overlay = ttk.Checkbutton(camera_box, text="Plot Lidar over Camera",
            variable=self._var_camera_overlay, command=self._refresh_enabled_states)
        self.camera_overlay.grid(row=3, column=0, columnspan=3, sticky='w')
        Tooltip(self.camera_overlay, 'Benötigt Kamera- und LiDAR-Abruf sowie show_camera_viewer.\n'
                'E14: Heck-LiDAR → Heckkamera; R03: Front-LiDAR → rechte Kamera, original 640×480.\n'
                'Headerzeit-Matching; zeitlich unpassende Zwischenframes entfallen.')
        self.camera_matches_only = ttk.Checkbutton(camera_box, text="Nur Matches plotten",
            variable=self._var_camera_matches_only, command=self._refresh_enabled_states)
        self.camera_matches_only.grid(row=4, column=0, columnspan=3, sticky='w')
        Tooltip(self.camera_matches_only, 'Nur bei aktivem LiDAR-Overlay. Eigene Bild-/LiDAR-Matches je kalibrierter Kamera;\n'
                'weitere Kameras werden ohne LiDAR-Mapping zeitlich zugeordnet.')
        self.camera_detection = ttk.Checkbutton(camera_box, text='Objekterkennung',
            variable=self._var_camera_detection, command=self._refresh_enabled_states)
        self.camera_detection.grid(row=5,column=0,sticky='w')
        from src.core.camera_detection import registered_models
        self._detection_models = tuple(registered_models())
        self.detection_model = ttk.Combobox(camera_box, textvariable=self._var_detection_model,
                                            values=self._detection_models, state='readonly', width=22)
        self.detection_model.grid(row=5,column=1,columnspan=2,sticky='ew')
        Tooltip(self.detection_model, 'Lokal registrierte Modell-ID für die Objekterkennung.')
        if not self._detection_models:
            Tooltip(self.camera_detection, 'Kein lokaler Detektor registriert. Siehe Kamera-Anleitung im Wiki.')
        camera_transport.columnconfigure(1, weight=1)
        self._sensor_number(camera_transport, 0, 'camera', 'prefetch_pages', 'Vorlade-Seiten',
                            '1–4, Standard 2. Begrenzte Queue kodierter ZIP-Seiten; mehr Seiten benötigen mehr RAM.')
        self._sensor_number(camera_transport, 1, 'camera', 'page_max_frames', 'Frames je Seite',
                            '1–512, Standard 128. Gemeinsam mit dem Bytebudget wirksam.')
        self._sensor_number(camera_transport, 2, 'camera', 'page_max_bytes', 'Seitenlimit (Byte)',
                            '4096–67108864; Standard 16777216 = 16 MiB, einschließlich ZIP und Manifest.')
        self._sensor_number(camera_transport, 3, 'camera', 'window_seconds', 'Zeitfenster (s)',
                            'Ganze Sekunden 1–3600, Standard 30. Begrenzte Teilfenster werden lückenlos nacheinander gelesen.')

    def _build_operations(self, root):
        bottom = ttk.Frame(root)
        bottom.grid(row=2, column=0, sticky="nsew", pady=(8, 0))

        jobs_box = ttk.LabelFrame(bottom, text="Jobs", padding=10)
        aq_box = ttk.LabelFrame(bottom, text="Datenabfrage (Acquisition)", padding=10)
        plots_box = ttk.LabelFrame(bottom, text="Plots", padding=10)

        jobs_box.pack(side="left", fill="both", expand=True, padx=(0, 6))
        aq_box.pack(side="left", fill="both", expand=True, padx=6)
        plots_box.pack(side="left", fill="both", expand=True, padx=(6, 0))

        self._build_bool_group(jobs_box, "jobs", self.job_vars, self.job_widgets, scroll=True)
        self._build_bool_group(aq_box, "aquisition", self.aq_vars, self.aq_widgets, scroll=True)
        self._build_bool_group(plots_box, "plots", self.plot_vars, self.plot_widgets, scroll=True)

        note = ttk.Label(
            root,
            text="Hinweis: Dieses Tool überschreibt die übergebene config.yaml (Formatierung/Kommentare gehen verloren).",
            wraplength=1500,
        )
        note.grid(row=3, column=0, sticky="w", pady=(6, 0))
        return note

    def _build_gnss_controls(self, parent):
        self._gnss_widgets = []
        for label, variable, values in (
            ('GNSS-Abruf', self._var_gnss_mode, tuple(GNSS_MODES.values())),
            ('Jeden n-ten Positionspunkt behalten', self._var_gnss_every, ('1', '2', '5', '10')),
        ):
            caption = ttk.Label(parent, text=label)
            caption.pack(anchor='w', pady=(6, 2))
            choice = ttk.Combobox(parent, textvariable=variable, values=values, state='readonly', width=32)
            choice.pack(fill='x')
            self._gnss_widgets.extend((caption, choice))
        ttk.Label(parent, text='1 behält alle Positionen. Reduziert lädt nur Heck-GNSS-Positionen,\n'
                  'ohne Druck, Twist oder IMU. Unvereinbare Diagramme werden abgewählt.\n'
                  'Ausdünnung erfolgt nach dem Abruf, vor Cache und Berechnung;\n'
                  'Endpunkte und ungültige Fixes bleiben erhalten.',
                  wraplength=250, justify='left').pack(anchor='w', pady=(10, 0))

    def _gnss_choice(self):
        mode = next((key for key, label in GNSS_MODES.items() if label == self._var_gnss_mode.get()),
                    self._var_gnss_mode.get())
        try:
            every = int(self._var_gnss_every.get())
        except ValueError as exc:
            raise OperationError('invalid_config', 'GNSS-Ausdünnung muss 1, 2, 5 oder 10 sein.') from exc
        return gnss_options({'gnss': {'mode': mode, 'sample_every': every}})

    def _build_source_rate(self, parent, section, label):
        """Keep acquisition sampling visible even on the transport tab."""
        bar = ttk.Frame(parent, name='source_rate', padding=(6, 2))
        bar.pack(fill='x', pady=(0, 6))
        count_var, unit_var = self._source_rates[section]
        caption = ttk.Label(bar, text=f'Quellrate: {label}')
        caption.grid(row=0, column=0, padx=(0, 8), sticky='w')
        entry = ttk.Entry(bar, name='count', textvariable=count_var, width=10)
        entry.grid(row=0, column=1, sticky='w')
        units = ttk.Combobox(bar, name='unit', textvariable=unit_var, values=('s', 'min', 'h'),
                             state='readonly', width=5)
        units.grid(row=0, column=2, padx=6, sticky='w')
        note = ttk.Label(bar, text='leer = alle')
        note.grid(row=0, column=3, sticky='w')
        hint = ('Anzahl je Topic und Aufnahmezeit. Beispiel: 3 / min wählt drei '
                'Punktwolken bzw. Bilder pro Minute auf der API. Leer lädt alle Frames. '
                'Die Anzeige läuft so schnell wie möglich; keine Wartezeit zwischen Frames.')
        for widget in (caption, entry, units, note):
            Tooltip(widget, hint)
        self._source_rate_bars[section] = bar
        self._source_rate_widgets[section] = (caption, entry, units, note)

    def _refresh_durations(self):
        self._var_duration.set(duration_text(self._var_start.get(), self._var_stop.get()))
        self._var_post_duration.set(duration_text(self._var_post_start.get(), self._var_post_stop.get()))

    @staticmethod
    def _pack_scrolled_list(parent, widget):
        horizontal = ttk.Scrollbar(parent, orient="horizontal", command=widget.xview)
        horizontal.pack(side="bottom", fill="x")
        vertical = ttk.Scrollbar(parent, orient="vertical", command=widget.yview)
        vertical.pack(side="right", fill="y")
        widget.pack(side="left", fill="both", expand=True)
        widget.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)

    def _build_bool_group(
        self,
        parent: ttk.LabelFrame,
        section: str,
        out_vars: Dict[str, tk.BooleanVar],
        out_widgets: Dict[str, ttk.Checkbutton],
        scroll: bool = False,
    ) -> None:
        data = self._get_cfg([section], {})
        if not isinstance(data, dict):
            data = {}

        container = parent
        if scroll:
            canvas = tk.Canvas(parent, highlightthickness=0)
            scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
            frame = ttk.Frame(canvas)
            frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
            content = canvas.create_window((0, 0), window=frame, anchor="nw")
            canvas.bind("<Configure>", lambda event: canvas.itemconfigure(content, width=event.width))
            def scroll_options(event):
                if frame.winfo_height() <= canvas.winfo_height():
                    return "break"
                direction = -1 if getattr(event, "num", None) == 4 else 1
                if getattr(event, "delta", 0):
                    direction = -1 if event.delta > 0 else 1
                canvas.yview_scroll(direction * 3, "units")
                return "break"
            # Wheel events belong to this operation list only.
            canvas.configure(yscrollcommand=scrollbar.set)
            canvas.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")
            container = frame

        btns = ttk.Frame(container)
        btns.pack(fill="x", pady=(0, 8))
        ttk.Button(btns, text="All ON", command=lambda: self._set_all(out_vars, True)).pack(side="left")
        ttk.Button(btns, text="All OFF", command=lambda: self._set_all(out_vars, False)).pack(side="left", padx=6)

        for key in sorted(data.keys()):
            val = data.get(key)
            if not isinstance(val, (bool, dict)):
                continue

            v = tk.BooleanVar(value=enabled(val))
            out_vars[key] = v

            cb = ttk.Checkbutton(
                container,
                text=key,
                variable=v,
                command=self._refresh_enabled_states,
            )
            cb.pack(anchor="w", pady=1)
            out_widgets[key] = cb

            tip_text = ""
            if section == "plots":
                tip_text = block_to_tooltip(self.plot_pre.get(key))
            elif section == "jobs":
                tip_text = block_to_tooltip(self.job_pre.get(key))
            self.tooltips[f"{section}:{key}"] = Tooltip(cb, tip_text)

        if scroll:
            for widget in (canvas, frame, btns, *btns.winfo_children(), *out_widgets.values()):
                for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
                    widget.bind(event, scroll_options)

    def _set_all(self, vars_dict: Dict[str, tk.BooleanVar], value: bool) -> None:
        for v in vars_dict.values():
            v.set(value)
        self._refresh_enabled_states()

    # ---- state + precondition gating ----
    def _current_state(self) -> Dict[str, Dict[str, bool]]:
        return {
            "aquisition": {k: bool(v.get()) for k, v in self.aq_vars.items()},
            "jobs": {k: bool(v.get()) for k, v in self.job_vars.items()},
            "plots": {k: bool(v.get()) for k, v in self.plot_vars.items()},
        }

    def _refresh_enabled_states(self) -> None:
        state = self._current_state()

        for key, cb in self.job_widgets.items():
            block = self.job_pre.get(key)
            allowed = True if block is None else eval_block(block, state)
            if allowed:
                cb.state(["!disabled"])
            else:
                if self.job_vars.get(key) is not None:
                    self.job_vars[key].set(False)
                cb.state(["disabled"])

        state = self._current_state()
        for key, cb in self.plot_widgets.items():
            block = self.plot_pre.get(key)
            allowed = True if block is None else eval_block(block, state)
            if (self._var_gnss_mode.get() == GNSS_MODES['positions']
                    and key in (set(GPS_PLOTS) | {'plot_pose_w_over_anemometer_compass'}) - POSITION_PLOTS):
                allowed = False
            if allowed:
                cb.state(["!disabled"])
            else:
                if self.plot_vars.get(key) is not None:
                    self.plot_vars[key].set(False)
                cb.state(["disabled"])

        # Read again after preconditions have cleared unavailable plots.
        state = self._current_state()
        for widget in self._gnss_widgets:
            widget.state(['!disabled'] if state['aquisition'].get('fetch_gps_data', False) else ['disabled'])
        lidar_active = state["plots"].get("show_lidar_viewer", False)
        camera_active = state["plots"].get("show_camera_viewer", False)
        camera_topics_active = (camera_active or state["aquisition"].get("fetch_camera_timestamps", False)
                                or state['jobs'].get('download_camera_images_zip', False))
        self._set_controls_enabled(self.lidar_box, lidar_active)
        self.lidar_box.configure(text="LiDAR: Punktwolken" + (
            " · Aufzeichnung als Standard" if lidar_active else
            " · Datenauswahl" if state['aquisition'].get('fetch_lidar_timestamps', False) else
            " · Abfrage deaktiviert"))
        self._set_controls_enabled(self.camera_box, camera_topics_active)
        self.camera_box.configure(text="Kamera: Topics und Wiedergabe" + (
            "" if camera_active else " · Viewer deaktiviert"))
        for widget in (self.camera_mode_label, self.camera_mode):
            widget.state(["!disabled"] if camera_active else ["disabled"])
        stream_active = camera_active and self._var_camera_mode.get() == "Stream"
        for widget in (self.camera_fps_label, self.camera_fps):
            widget.state(["!disabled"] if stream_active else ["disabled"])
        for (section, key), widgets in self._sensor_number_widgets.items():
            active = lidar_active if section == 'lidar' else camera_active
            for widget in widgets:
                widget.state(['!disabled'] if active else ['disabled'])
        for section, widgets in self._source_rate_widgets.items():
            active = (camera_topics_active and (not camera_active or stream_active)) if section == 'camera' else state['aquisition'].get('fetch_lidar_timestamps', False)
            for widget in widgets:
                widget.state(['!disabled'] if active else ['disabled'])
        overlay_allowed = (camera_active and state['aquisition'].get('fetch_camera_timestamps', False)
                           and state['aquisition'].get('fetch_lidar_timestamps', False))
        self.camera_overlay.state(['!disabled'] if overlay_allowed else ['disabled'])
        matches_allowed = overlay_allowed and self._var_camera_overlay.get()
        self.camera_matches_only.state(['!disabled'] if matches_allowed else ['disabled'])
        if not matches_allowed:
            self._var_camera_matches_only.set(False)
        # A stale configuration must still allow the user to switch detection off.
        selected = self._var_camera_detection.get()
        can_select = camera_active and bool(self._detection_models)
        self.camera_detection.state(['!disabled'] if can_select or (camera_active and selected) else ['disabled'])
        self.detection_model.state(['!disabled'] if can_select and selected else ['disabled'])
        if not camera_active:
            self._var_camera_detection.set(False)
        if not overlay_allowed:
            self._var_camera_overlay.set(False)

    @staticmethod
    def _set_controls_enabled(parent, active):
        def visit(container):
            for widget in container.winfo_children():
                widget.state(["!disabled"] if active else ["disabled"])
                visit(widget)
        visit(parent)

    # ---- original bag selection ----
    def _try_select_initial_bag(self) -> None:
        cfg_rosbag = self._var_rosbag_dir.get().strip()
        if not cfg_rosbag:
            return
        if cfg_rosbag in self._bag_items:
            idx = self._bag_items.index(cfg_rosbag)
            self.bag_list.selection_clear(0, tk.END)
            self.bag_list.selection_set(idx)
            self.bag_list.see(idx)
            self._apply_bag(cfg_rosbag)

    def _on_bag_selected(self, _event: object) -> None:
        sel = self.bag_list.curselection()
        if not sel:
            return
        rosbag_dir = self._bag_items[sel[0]]
        self._apply_bag(rosbag_dir)

    def _apply_bag(self, rosbag_dir: str) -> None:
        if hasattr(self, '_profile_choices'):
            previous = self._var_rosbag_dir.get()
            if previous != rosbag_dir:
                self._profile_choices[previous] = self._var_recording_profile.get()
                self._var_recording_profile.set(self._profile_choices.get(rosbag_dir, 'auto'))
        self._var_rosbag_dir.set(rosbag_dir)
        self._var_bagfolder.set(bagfolder_name_from_rosbag_dir(rosbag_dir))

        tr = self.time_ranges.get(rosbag_dir)
        if tr:
            self._var_start.set(display_utc(tr[0]))
            self._var_stop.set(display_utc(tr[1]))

        topics = extract_topics_for_bag(self.metadata, rosbag_dir)
        self.topics_list.delete(0, tk.END)
        for t in topics:
            self.topics_list.insert(tk.END, t)
        self._apply_sensor_defaults(rosbag_dir)
        self._update_recording_profile()

    def _update_recording_profile(self):
        from src.core.recording_profiles import resolve_profile
        bag = self._var_rosbag_dir.get()
        self._profile_choices[bag] = self._var_recording_profile.get()
        resolved = resolve_profile(self.metadata.get(bag, {}), self._var_recording_profile.get(),
            bag=bag)
        self._profile_message.set(resolved.get('label', resolved.get('reason', '')))
        return resolved

    def _apply_sensor_defaults(self, rosbag_dir):
        if rosbag_dir == self._sensor_bag:
            return
        variables = {"lidar": self._var_lidar_topics, "camera": self._var_camera_topics,
                     "target": self._var_lidar_target, "urdf": self._var_lidar_urdf}
        if self._sensor_bag is not None:
            self._bag_sensor_settings[self._sensor_bag] = {key: var.get() for key, var in variables.items()}
        saved = self._bag_sensor_settings.get(rosbag_dir)
        if saved is not None:
            for key, var in variables.items():
                var.set(saved[key])
        else:
            defaults = default_topics_for_bag(self.metadata, rosbag_dir)
            self._var_camera_topics.set(", ".join(defaults["camera"]))
            self._var_lidar_topics.set(", ".join(defaults["lidar"]))
            if self._sensor_bag is not None:
                # Do not carry one recording's geometry overrides into another.
                self._var_lidar_target.set("")
                self._var_lidar_urdf.set("")
        self._sensor_bag = rosbag_dir

    def _reset_sensor_topics(self, sensor):
        defaults = default_topics_for_bag(self.metadata, self._var_rosbag_dir.get())
        variable = self._var_camera_topics if sensor == "camera" else self._var_lidar_topics
        variable.set(", ".join(defaults[sensor]))

    def _choose_lidar_urdf(self):
        filename = filedialog.askopenfilename(title="Lokale URDF auswählen", parent=self,
            filetypes=[("URDF / XML", "*.urdf *.xml"), ("Alle Dateien", "*")])
        if filename:
            self._var_lidar_urdf.set(filename)

    def _use_selected_lidar_topics(self):
        """Use explicit user choices; PointCloud2 can also mean sonar or maps."""
        selected = [self.topics_list.get(i) for i in self.topics_list.curselection()]
        bag = self.metadata.get(self._var_rosbag_dir.get(), {})
        candidates = {item.get("topic_metadata", {}).get("name")
                      for item in bag.get("topics_with_message_count", [])
                      if item.get("topic_metadata", {}).get("type") == "sensor_msgs/msg/PointCloud2"}
        if not selected or set(selected) - candidates:
            messagebox.showinfo("LiDAR-Auswahl", "Bitte nur PointCloud2-Topics der gewählten Aufnahme markieren.")
            return
        self._var_lidar_topics.set(", ".join(selected))

    def _reset_time_from_cache(self) -> None:
        rosbag_dir = self._var_rosbag_dir.get().strip()
        if not rosbag_dir:
            messagebox.showinfo("Reset", "Kein Original-Bag ausgewählt.")
            return
        tr = self.time_ranges.get(rosbag_dir)
        if not tr:
            messagebox.showinfo("Reset", "Für dieses Original-Bag gibt es keine time_range im Cache.")
            return
        self._var_start.set(display_utc(tr[0]))
        self._var_stop.set(display_utc(tr[1]))

    def _use_selected_camera_topics(self):
        selected = [self.topics_list.get(i) for i in self.topics_list.curselection()]
        try:
            validate_camera_selection(selected, self.metadata, self._var_rosbag_dir.get())
        except OperationError as exc:
            messagebox.showinfo("Kamera-Auswahl", str(exc))
            return
        self._var_camera_topics.set(", ".join(selected))

    def _validate_camera_choice(self):
        active = (enabled(self.cfg.get("plots", {}).get("show_camera_viewer", False))
                  or enabled(self.cfg.get("aquisition", {}).get("fetch_camera_timestamps", False)))
        options = camera_options(self.cfg, require_topics=active)
        if active:
            validate_camera_selection(options["topics"], self.metadata, self._var_rosbag_dir.get())

    # ---- post bag selection ----
    def _try_select_initial_post_bag(self) -> None:
        want = (self._var_post_bagfolder.get() or "").strip()
        if not want:
            self._select_post_none()
            return

        for i, item in enumerate(self._post_items):
            if item == "none":
                continue
            if bagfolder_name_from_rosbag_dir(item) == want:
                self.post_list.selection_clear(0, tk.END)
                self.post_list.selection_set(i)
                self.post_list.see(i)
                self._apply_post(item)
                return

        self._select_post_none()

    def _on_post_selected(self, _event: object) -> None:
        sel = self.post_list.curselection()
        if not sel:
            return
        choice = self._post_items[sel[0]]
        if choice == "none":
            self._apply_post_none()
        else:
            self._apply_post(choice)

    def _select_post_none(self) -> None:
        self.post_list.selection_clear(0, tk.END)
        self.post_list.selection_set(0)
        self.post_list.see(0)
        self._apply_post_none()

    def _apply_post_none(self) -> None:
        self._var_post_rosbag_dir.set("none")
        self._var_post_bagfolder.set("")
        self._var_post_start.set("")
        self._var_post_stop.set("")

    def _apply_post(self, post_rosbag_dir: str) -> None:
        self._var_post_rosbag_dir.set(post_rosbag_dir)
        self._var_post_bagfolder.set(bagfolder_name_from_rosbag_dir(post_rosbag_dir))

        tr = self.post_time_ranges.get(post_rosbag_dir)
        if tr:
            self._var_post_start.set(display_utc(tr[0]))
            self._var_post_stop.set(display_utc(tr[1]))

    def _reset_post_time_from_cache(self) -> None:
        post_dir = self._var_post_rosbag_dir.get().strip()
        if not post_dir or post_dir == "none":
            messagebox.showinfo("Reset", "Kein Post-processed Bag ausgewählt (oder 'none').")
            return
        tr = self.post_time_ranges.get(post_dir)
        if not tr:
            messagebox.showinfo("Reset", "Für dieses Post-Bag gibt es keine post_process_time_range im Cache.")
            return
        self._var_post_start.set(display_utc(tr[0]))
        self._var_post_stop.set(display_utc(tr[1]))

    def _set_post_none(self) -> None:
        self._select_post_none()

    # ---- save ----
    def _apply_vars_to_cfg(self) -> None:
        if hasattr(self, '_var_recording_profile'):
            profile = self._update_recording_profile()
            if profile['status'] != 'resolved':
                raise OperationError('invalid_config', profile['reason'])
            self.cfg['recording_profile'] = 'auto'
            self.cfg['profile_assignments'] = {key: value for key, value in self._profile_choices.items() if value != 'auto'}
        gnss = self._gnss_choice()
        start, stop = config_window(self._var_start.get(), self._var_stop.get())
        post_start, post_stop = config_window(self._var_post_start.get(), self._var_post_stop.get(), optional=True)
        numeric = {'camera': dict(self.cfg.get('camera', {})), 'lidar': dict(self.cfg.get('lidar', {}))}
        for section, (count_var, unit_var) in self._source_rates.items():
            count = count_var.get().strip()
            try:
                numeric[section]['source_rate'] = source_rate({'count': int(count), 'unit': unit_var.get()} if count else None)
            except ValueError as exc:
                raise OperationError('invalid_config', f'{section}: Quellrate benötigt eine positive ganze Anzahl.') from exc
        try:
            numeric['camera']['max_fps'] = float(self._var_camera_fps.get())
        except ValueError as exc:
            raise OperationError('invalid_config', 'Kamera-Neuzeichnungsrate muss eine Zahl sein.') from exc
        for section, key, default, cast in SENSOR_NUMERIC_OPTIONS:
            try:
                numeric[section][key] = cast(self._sensor_numbers[(section, key)].get())
            except ValueError as exc:
                kind = 'ganze Zahl' if cast is int else 'Zahl'
                raise OperationError('invalid_config', f'{section}.{key}: {kind} erforderlich.') from exc
        numeric['camera'].update(lidar_overlay=self._var_camera_overlay.get(),
                                 overlay_matches_only=self._var_camera_matches_only.get(),
                                 detection=dict(enabled=self._var_camera_detection.get(),
                                                model=self._var_detection_model.get(),
                                                confidence=self._get_cfg(['camera','detection','confidence'],.25)))
        camera = camera_options(numeric)
        lidar_transport_options(numeric)
        self._set_cfg(['gnss'], gnss)
        for section, key, _, _ in SENSOR_NUMERIC_OPTIONS:
            self._set_cfg([section, key], numeric[section][key])
        for section in ('camera','lidar'):
            self._set_cfg([section,'source_rate'], numeric[section].get('source_rate'))
            for legacy in ('playback_rate','adaptive_playback'):
                self.cfg.get(section, {}).pop(legacy, None)
        self._set_cfg(["camera", "topics"], list(dict.fromkeys(
            t.strip() for t in self._var_camera_topics.get().split(",") if t.strip())))
        self._set_cfg(["camera", "mode"], {"Erster Frame": "first_frame", "Stream": "stream"}.get(
            self._var_camera_mode.get(), self._var_camera_mode.get()))
        self._set_cfg(['camera', 'lidar_overlay'], self._var_camera_overlay.get())
        self._set_cfg(['camera', 'overlay_matches_only'], camera['overlay_matches_only'])
        self._set_cfg(['camera','detection'], camera['detection'])
        self._set_cfg(["camera", "max_fps"], numeric['camera']['max_fps'])
        self._set_cfg(["lidar", "point_topics"], list(dict.fromkeys(
            t.strip() for t in self._var_lidar_topics.get().split(",") if t.strip())))
        self._set_cfg(["lidar", "target_frame"], self._var_lidar_target.get().strip() or None)
        self._set_cfg(["lidar", "urdf_file"], self._var_lidar_urdf.get().strip() or None)
        self._set_cfg(["paths", "rosbag_dir"], self._var_rosbag_dir.get().strip())
        self._set_cfg(["time_window", "bagfolder_name"], self._var_bagfolder.get().strip())
        self._set_cfg(["time_window", "start_utc"], start)
        self._set_cfg(["time_window", "stop_utc"], stop)

        self._set_cfg(["time_window", "post_bagfolder_name"], self._var_post_bagfolder.get().strip())
        self._set_cfg(["time_window", "post_start_utc"], post_start)
        self._set_cfg(["time_window", "post_stop_utc"], post_stop)

        for key, var in self.job_vars.items():
            self._set_cfg(["jobs", key], set_enabled(self._get_cfg(["jobs", key], False), var.get()))
        for key, var in self.aq_vars.items():
            self._set_cfg(["aquisition", key], set_enabled(self._get_cfg(["aquisition", key], False), var.get()))
        for key, var in self.plot_vars.items():
            self._set_cfg(["plots", key], set_enabled(self._get_cfg(["plots", key], False), var.get()))

    def _save_and_close(self) -> None:
        try:
            self._apply_vars_to_cfg()
            self._validate_camera_choice()
        except OperationError as exc:
            messagebox.showerror("Konfiguration prüfen", str(exc))
            return
        try:
            save_yaml(self.config_path, self.cfg)
        except OSError as exc:
            messagebox.showerror("Speichern fehlgeschlagen", f"Die Konfiguration konnte nicht gespeichert werden:\n{exc}")
            return
        self.accepted = True
        self.destroy()

    def _cancel(self) -> None:
        self.accepted = False
        self.destroy()


def open_config_helper(config_path: str | Path, cache_dir: str | Path, preconditions_dir: str | Path) -> bool:
    config_path = Path(config_path).resolve()
    cache_dir = Path(cache_dir).resolve()
    preconditions_dir = Path(preconditions_dir).resolve()
    app = ConfigEditor(config_path=config_path, cache_dir=cache_dir, preconditions_dir=preconditions_dir)
    app.mainloop()
    return app.accepted
