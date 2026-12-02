import atexit
import os
import sys
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from PIL import Image, ImageOps, ImageTk

from transimage.detection import detect_objects_async
from transimage.description import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    generate_and_show_description,
)
from transimage.export import (
    DEFAULT_EXPORT_FORMAT,
    DEFAULT_VIDEO_EXPORT_FORMAT,
    EXPORT_FORMATS,
    VIDEO_EXPORT_FORMATS,
    build_export_path,
    export_dir,
    resolve_export_target,
    save_image,
    save_video,
)
from transimage.fit import fit_image
from transimage.modify import modify_image_async
from transimage.platform_ui import choose_font_family, open_with_system_player
from transimage.video import (
    DEFAULT_DURATION,
    MAX_DURATION,
    MIN_DURATION,
    VideoMode,
    clamp_duration,
    generate_video_async,
    validate_video_inputs,
)
from transimage.video_player import VideoPlayback
from transimage.voice import VoiceRecorder

_HEADER_BG = "#1b2029"
_VIEWPORT_BG = "#111318"
_SURFACE_BG = "#23272f"
_SURFACE_HOVER_BG = "#343b47"
_TEXT_PRIMARY = "#f3f4f6"
_TEXT_SECONDARY = "#aeb8c6"
_BORDER_COLOR = "#39414d"
_ACCENT_BG = "#3478e5"
_ACCENT_ACTIVE_BG = "#2867cc"
_MASTER_LIMIT = 4096
_FILETYPES = (
    ("Image files", "*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff"),
    ("PNG", "*.png"),
    ("JPEG", "*.jpg *.jpeg"),
    ("GIF", "*.gif"),
    ("BMP", "*.bmp"),
    ("WEBP", "*.webp"),
    ("TIFF", "*.tif *.tiff"),
    ("All files", "*.*"),
)
_EXPORT_FILETYPES = (
    ("PNG", "*.png"),
    ("JPG", "*.jpg"),
    ("JPEG", "*.jpeg"),
)
_EXPORT_VIDEO_FILETYPES = (("MP4", "*.mp4"),)
_AUDIO_FILETYPES = (
    ("Voice files", "*.wav *.mp3 *.webm"),
    ("All files", "*.*"),
)
_VIDEO_STATUS_LABELS = {
    "submitting": "Submitting to OpenRouter",
    "pending": "Queued",
    "in_progress": "Rendering",
}


def _delete_temp_video(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        # Still locked (e.g. by a system player on Windows): retry on exit.
        atexit.register(lambda: path.unlink(missing_ok=True))


def _format_status(status: str, elapsed: float) -> str:
    if status == "downloading":
        return "Downloading…"
    label = _VIDEO_STATUS_LABELS.get(status, status.replace("_", " ").capitalize())
    minutes, seconds = divmod(int(elapsed), 60)
    return f"{label}… {minutes}:{seconds:02d}"


def load_image(path: Path) -> Image.Image:
    with Image.open(path) as opened:
        oriented = ImageOps.exif_transpose(opened) or opened
        try:
            oriented.seek(0)
        except (EOFError, ValueError):
            pass
        frame = oriented.copy()
        frame.load()
    return frame


def make_display_master(image: Image.Image) -> Image.Image:
    width, height = image.size
    long_side = max(width, height)
    if long_side <= _MASTER_LIMIT:
        return image.copy()
    scale = _MASTER_LIMIT / long_side
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.source_path: Path | None = None
        self.source_image: Image.Image | None = None
        self.display_master: Image.Image | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._mapped = False
        self._after_id: str | None = None
        self._seen_size: tuple[int, int] | None = None
        self.last_description: str | None = None
        self._detection_normalized: (
            list[tuple[float, float, float, float, str]] | None
        ) = None
        self._video_in_flight = False
        self._build()

    def _build(self) -> None:
        self.root.title("TransImage")
        self.root.minsize(640, 480)
        self.root.geometry("1280x720")
        self.root.configure(bg=_VIEWPORT_BG)

        family = choose_font_family(tkfont.families(self.root))
        if family is None:
            family = tkfont.nametofont("TkDefaultFont").actual("family")
        self.wordmark_font = (family, 17, "bold")
        self.menu_font = (family, 12)
        self.open_shortcut = (
            "Cmd+O" if sys.platform == "darwin" else "Ctrl+O"
        )

        header = tk.Frame(self.root, bg=_HEADER_BG)
        header.pack(side=tk.TOP, fill=tk.X)

        topbar = tk.Frame(header, bg=_HEADER_BG)
        topbar.pack(side=tk.TOP, fill=tk.X, padx=16, pady=(8, 4))

        wordmark = tk.Label(
            topbar,
            text="TransImage",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.wordmark_font,
        )
        wordmark.pack(side=tk.LEFT)

        open_button = self._toolbar_button(
            topbar,
            f"Open image  {self.open_shortcut}",
            self.open_image,
            primary=True,
        )
        open_button.pack(side=tk.RIGHT)

        toolbar = tk.Frame(header, bg=_HEADER_BG)
        toolbar.pack(side=tk.TOP, fill=tk.X, padx=12, pady=(0, 8))

        action_row = tk.Frame(toolbar, bg=_HEADER_BG)
        action_row.pack(side=tk.TOP, fill=tk.X)

        export_row = tk.Frame(toolbar, bg=_HEADER_BG)
        export_row.pack(side=tk.TOP, fill=tk.X, pady=(2, 0))

        self.generate_btn = self._toolbar_button(
            action_row,
            "Generate description",
            self._on_generate_description,
            state=tk.DISABLED,
        )
        self.generate_btn.pack(side=tk.LEFT, padx=(0, 2))

        self.language_var = tk.StringVar(value=DEFAULT_LANGUAGE)
        language_btn = tk.Menubutton(
            action_row,
            textvariable=self.language_var,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            activebackground=_SURFACE_HOVER_BG,
            activeforeground=_TEXT_PRIMARY,
            disabledforeground=_TEXT_SECONDARY,
            font=self.menu_font,
            relief=tk.FLAT, borderwidth=0,
            highlightthickness=1,
            highlightbackground=_HEADER_BG,
            highlightcolor=_ACCENT_BG,
            padx=10, pady=5,
            indicatoron=True,
            cursor="hand2",
        )
        language_menu = tk.Menu(
            language_btn,
            tearoff=False,
            font=self.menu_font,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            activebackground=_ACCENT_BG,
            activeforeground=_TEXT_PRIMARY,
        )
        for code, (_english, native) in LANGUAGES.items():
            language_menu.add_radiobutton(
                label=f"{code} — {native}",
                value=code,
                variable=self.language_var,
            )
        language_btn.configure(menu=language_menu)
        language_btn.pack(side=tk.LEFT, padx=(2, 8))

        self.detect_btn = self._toolbar_button(
            action_row,
            "Object detection",
            self._on_object_detection,
            state=tk.DISABLED,
        )
        self.detect_btn.pack(side=tk.LEFT, padx=2)

        self.modify_btn = self._toolbar_button(
            action_row,
            "Modify images",
            self._on_modify_image,
            state=tk.DISABLED,
        )
        self.modify_btn.pack(side=tk.LEFT, padx=2)

        self.export_btn = self._toolbar_button(
            export_row,
            "Export image",
            self._on_export_image,
            state=tk.DISABLED,
        )
        self.export_btn.pack(side=tk.LEFT, padx=(0, 2))
        self.export_type_var = tk.StringVar(value=DEFAULT_EXPORT_FORMAT)
        self.video_export_type_var = tk.StringVar(value=DEFAULT_VIDEO_EXPORT_FORMAT)

        self.video_btn = self._toolbar_button(
            export_row,
            "Generate video",
            self._on_generate_video,
        )
        self.video_btn.pack(side=tk.LEFT, padx=2)

        tk.Label(
            export_row,
            text="Duration",
            bg=_HEADER_BG,
            fg=_TEXT_SECONDARY,
            font=self.menu_font,
        ).pack(side=tk.LEFT, padx=(10, 6))
        self.video_duration_var = tk.StringVar(value=str(DEFAULT_DURATION))
        tk.Spinbox(
            export_row,
            from_=MIN_DURATION,
            to=MAX_DURATION,
            width=3,
            textvariable=self.video_duration_var,
            state="readonly",
            readonlybackground=_SURFACE_BG,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            buttonbackground=_SURFACE_BG,
            font=self.menu_font,
            relief=tk.FLAT, borderwidth=0,
            highlightthickness=1,
            highlightbackground=_HEADER_BG,
            highlightcolor=_ACCENT_BG,
            buttoncursor="hand2",
        ).pack(side=tk.LEFT)

        self.viewport = tk.Canvas(
            self.root,
            bg=_VIEWPORT_BG,
            highlightthickness=0,
            bd=0,
        )
        self.viewport.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.viewport.bind("<Configure>", self._on_configure)
        self.viewport.bind("<Map>", self._on_map)
        self.root.bind("<Control-o>", self._on_open_shortcut)
        self.root.bind("<Command-o>", self._on_open_shortcut)
        self.root.bind("<Destroy>", self._on_destroy, add="+")

    def open_image(self) -> None:
        kwargs: dict[str, str] = {}
        if self.source_path is not None:
            kwargs["initialdir"] = str(self.source_path.parent)
        selected = filedialog.askopenfilename(
            parent=self.root,
            title="Open Image",
            filetypes=_FILETYPES,
            **kwargs,
        )
        if not selected:
            return
        self.open_path(Path(selected))

    def open_path(self, path: Path) -> None:
        try:
            source = load_image(path)
            master = make_display_master(source)
        except Exception as exc:
            messagebox.showerror(
                "TransImage",
                f"{path.name}\n{exc}",
                parent=self.root,
            )
            return
        self.source_path = path
        self.source_image = source
        self.display_master = master
        self.generate_btn.configure(state=tk.NORMAL)
        self.modify_btn.configure(state=tk.NORMAL)
        self.export_btn.configure(state=tk.NORMAL)
        self.video_btn.configure(state=tk.NORMAL)
        self.last_description = None
        self._detection_normalized = None
        self._update_detect_btn_state()
        if self._mapped:
            self._paint()

    def _on_open_shortcut(self, _event: tk.Event) -> str:
        self.open_image()
        return "break"

    def _on_generate_description(self) -> None:
        master = self.display_master
        generate_and_show_description(
            self.root,
            self.generate_btn,
            master,
            os.environ.get("OPENROUTER_API_KEY"),
            after_success=lambda result: self._on_description_done(master, result),
            language=self.language_var.get(),
        )

    def _on_description_done(self, master: Image.Image | None, result: str) -> None:
        if self.display_master is not master:
            return
        self.last_description = result
        self._detection_normalized = None
        self._update_detect_btn_state()

    def _update_detect_btn_state(self) -> None:
        has_image = self.source_path is not None
        has_desc = self.last_description is not None
        self.detect_btn.configure(
            state=tk.NORMAL if (has_image and has_desc) else tk.DISABLED
        )

    def _toolbar_button(
        self,
        parent: tk.Misc,
        text: str,
        command,
        state: str = tk.NORMAL,
        primary: bool = False,
    ) -> tk.Button:
        background = _ACCENT_BG if primary else _SURFACE_BG
        active_background = (
            _ACCENT_ACTIVE_BG if primary else _SURFACE_HOVER_BG
        )
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=background,
            fg=_TEXT_PRIMARY,
            activebackground=active_background,
            activeforeground=_TEXT_PRIMARY,
            disabledforeground=_TEXT_SECONDARY,
            font=self.menu_font,
            relief=tk.FLAT,
            borderwidth=0,
            highlightthickness=1,
            highlightbackground=_HEADER_BG,
            highlightcolor=_ACCENT_BG,
            padx=14 if primary else 10,
            pady=6,
            cursor="hand2",
            state=state,
        )

    def _accent_button(self, parent: tk.Misc, text: str) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            bg=_ACCENT_BG,
            fg=_TEXT_PRIMARY,
            activebackground=_ACCENT_ACTIVE_BG,
            activeforeground=_TEXT_PRIMARY,
            disabledforeground="#d2def2",
            font=(self.menu_font[0], self.menu_font[1], "bold"),
            relief=tk.FLAT, borderwidth=0,
            highlightthickness=1,
            highlightbackground=_ACCENT_BG,
            highlightcolor=_TEXT_PRIMARY,
            padx=22, pady=7,
            cursor="hand2",
        )

    def _finalize_dialog(self, panel: tk.Toplevel, width: int, height: int) -> None:
        # Never let the window be smaller than its content (keeps buttons visible).
        panel.update_idletasks()
        min_w, min_h = panel.winfo_reqwidth(), panel.winfo_reqheight()
        panel.minsize(min_w, min_h)
        new_w, new_h = max(width, min_w), max(height, min_h)
        if (new_w, new_h) != (width, height):
            panel.geometry(f"{new_w}x{new_h}")

    def _on_object_detection(self) -> None:
        if self.display_master is None:
            return
        description = self.last_description or ""

        panel = tk.Toplevel(self.root)
        panel.title("Object detection")
        panel.configure(bg=_HEADER_BG)
        panel.transient(self.root)

        width, height = 640, 480
        parent_x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - width) // 2
        )
        parent_y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - height) // 2
        )
        panel.geometry(f"{width}x{height}+{parent_x}+{parent_y}")

        area = tk.Frame(panel, bg=_HEADER_BG)
        area.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(1, weight=1)

        tk.Label(
            area,
            text="Image description",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.menu_font,
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))

        desc_view = scrolledtext.ScrolledText(
            area,
            height=6,
            width=40,
            wrap=tk.WORD,
            font=self.menu_font,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=_BORDER_COLOR,
            highlightcolor=_ACCENT_BG,
            state=tk.DISABLED,
        )
        desc_view.grid(row=1, column=0, sticky="nsew")
        desc_view.configure(state=tk.NORMAL)
        desc_view.insert("1.0", description)
        desc_view.configure(state=tk.DISABLED)

        tk.Frame(area, bg=_BORDER_COLOR, height=1).grid(
            row=2, column=0, sticky="ew", pady=14
        )

        tk.Label(
            area,
            text="What should I look for?",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.menu_font,
        ).grid(row=3, column=0, sticky="w", pady=(0, 6))

        question_view = tk.Text(
            area,
            height=3,
            width=40,
            wrap=tk.WORD,
            font=self.menu_font,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            insertbackground=_TEXT_PRIMARY,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=_BORDER_COLOR,
            highlightcolor=_ACCENT_BG,
        )
        question_view.grid(row=4, column=0, sticky="ew")

        button_bar = tk.Frame(area, bg=_HEADER_BG)
        button_bar.grid(row=5, column=0, sticky="ew", pady=(16, 0))
        detect_btn = self._accent_button(button_bar, "Find object")
        detect_btn.pack(side=tk.RIGHT)
        self._finalize_dialog(panel, width, height)
        question_view.focus_set()

        def panel_alive() -> bool:
            try:
                return bool(panel.winfo_exists())
            except tk.TclError:
                return False

        def on_detect_click() -> None:
            api_key = os.environ.get("OPENROUTER_API_KEY")
            if not api_key:
                messagebox.showerror(
                    "TransImage",
                    "No API key configured.\n"
                    "Set OPENROUTER_API_KEY in .env",
                    parent=panel,
                )
                return
            question = question_view.get("1.0", "end-1c").strip()
            if not question:
                messagebox.showerror(
                    "Object detection",
                    "Please enter a question.",
                    parent=panel,
                )
                return
            detect_btn.configure(text="Finding...", state=tk.DISABLED)

            def on_done(result: list[dict]) -> None:
                if not panel_alive():
                    return
                detect_btn.configure(text="Find object", state=tk.NORMAL)
                boxes = []
                for item in result:
                    n_x, n_y, n_w, n_h = item["bbox"]
                    label = str(item["label"])
                    if len(label) > 80:
                        label = label[:77] + "..."
                    boxes.append(
                        (float(n_x), float(n_y), float(n_w), float(n_h), label)
                    )
                self._detection_normalized = boxes
                self._paint()

            def on_error(error_msg: str) -> None:
                if not panel_alive():
                    return
                detect_btn.configure(text="Find object", state=tk.NORMAL)
                messagebox.showerror("Error", error_msg, parent=panel)

            detect_objects_async(
                self.root,
                self.display_master,
                api_key,
                self.last_description or "",
                question,
                on_done,
                on_error,
            )

        detect_btn.configure(command=on_detect_click)

    def _on_modify_image(self) -> None:
        initial_image = self.display_master
        if initial_image is None:
            return
        description = self.last_description or ""
        reference_images = [initial_image.copy()]
        reference_names = [
            self.source_path.name if self.source_path is not None else "Current image"
        ]
        thumbnail_photos: list[ImageTk.PhotoImage] = []
        in_flight = [False]

        panel = tk.Toplevel(self.root)
        panel.title("Modify images")
        panel.configure(bg=_HEADER_BG)
        panel.transient(self.root)
        panel.grab_set()

        width, height = 720, 650
        parent_x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - width) // 2
        )
        parent_y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - height) // 2
        )
        panel.geometry(f"{width}x{height}+{parent_x}+{parent_y}")

        area = tk.Frame(panel, bg=_HEADER_BG)
        area.pack(fill=tk.BOTH, expand=True, padx=20, pady=18)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(6, weight=1)

        tk.Label(
            area,
            text="Image description",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.menu_font,
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))

        desc_view = scrolledtext.ScrolledText(
            area,
            height=3,
            width=40,
            wrap=tk.WORD,
            font=self.menu_font,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=_BORDER_COLOR,
            highlightcolor=_ACCENT_BG,
            state=tk.DISABLED,
        )
        desc_view.grid(row=1, column=0, sticky="nsew")
        desc_view.configure(state=tk.NORMAL)
        desc_view.insert("1.0", description or "No description generated.")
        desc_view.configure(state=tk.DISABLED)

        reference_header = tk.Frame(area, bg=_HEADER_BG)
        reference_header.grid(row=2, column=0, sticky="ew", pady=(16, 8))
        tk.Label(
            reference_header,
            text="Reference images",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.menu_font,
        ).pack(side=tk.LEFT)
        tk.Label(
            reference_header,
            text="The current image is included",
            bg=_HEADER_BG,
            fg=_TEXT_SECONDARY,
            font=self.menu_font,
        ).pack(side=tk.RIGHT)

        reference_area = tk.Frame(area, bg=_HEADER_BG)
        reference_area.grid(row=3, column=0, sticky="ew")
        reference_area.columnconfigure(0, weight=1)
        reference_canvas = tk.Canvas(
            reference_area,
            height=174,
            bg=_HEADER_BG,
            highlightthickness=0,
            bd=0,
        )
        reference_canvas.grid(row=0, column=0, sticky="ew")
        reference_scrollbar = ttk.Scrollbar(
            reference_area,
            orient=tk.HORIZONTAL,
            command=reference_canvas.xview,
        )
        reference_scrollbar.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        reference_canvas.configure(xscrollcommand=reference_scrollbar.set)
        reference_row = tk.Frame(reference_canvas, bg=_HEADER_BG)
        reference_canvas.create_window((0, 0), window=reference_row, anchor="nw")

        def update_reference_scroll(_event: tk.Event | None = None) -> None:
            reference_canvas.configure(
                scrollregion=reference_canvas.bbox("all")
            )
            has_overflow = (
                reference_row.winfo_reqwidth() > reference_canvas.winfo_width()
            )
            if has_overflow:
                reference_scrollbar.grid()
            else:
                reference_scrollbar.grid_remove()

        reference_row.bind("<Configure>", update_reference_scroll)
        reference_canvas.bind("<Configure>", update_reference_scroll)

        def add_reference_images() -> None:
            if in_flight[0]:
                return
            selected = filedialog.askopenfilenames(
                parent=panel,
                title="Add reference images",
                filetypes=_FILETYPES,
            )
            for value in selected:
                path = Path(value)
                try:
                    image = make_display_master(load_image(path))
                except Exception as exc:
                    messagebox.showerror(
                        "Add image",
                        f"Could not open {path.name}.\n{exc}",
                        parent=panel,
                    )
                    continue
                reference_images.append(image)
                reference_names.append(path.name)
            refresh_reference_images()

        def remove_reference(index: int) -> None:
            if in_flight[0] or index == 0:
                return
            reference_images.pop(index)
            reference_names.pop(index)
            refresh_reference_images()

        def refresh_reference_images() -> None:
            for child in reference_row.winfo_children():
                child.destroy()
            thumbnail_photos.clear()

            for index, (image, name) in enumerate(
                zip(reference_images, reference_names)
            ):
                tile = tk.Frame(
                    reference_row,
                    bg=_SURFACE_BG,
                    width=150,
                    height=220,
                    highlightthickness=1,
                    highlightbackground=_BORDER_COLOR,
                )
                tile.pack(side=tk.LEFT, padx=(0, 8))
                tile.pack_propagate(False)

                if index > 0:
                    remove_btn = self._toolbar_button(
                        tile,
                        "X Remove",
                        lambda index=index: remove_reference(index),
                        state=tk.DISABLED if in_flight[0] else tk.NORMAL,
                    )
                    remove_btn.configure(
                        bg="#8f3434",
                        activebackground="#aa3b3b",
                        highlightbackground="#8f3434",
                    )
                    remove_btn.pack(
                        side=tk.TOP, fill=tk.X, padx=8, pady=(6, 4)
                    )

                thumbnail = image.copy()
                thumbnail.thumbnail((126, 92), Image.Resampling.LANCZOS)
                photo = ImageTk.PhotoImage(thumbnail.convert("RGBA"))
                thumbnail_photos.append(photo)
                tk.Label(
                    tile,
                    image=photo,
                    bg=_VIEWPORT_BG,
                    width=126,
                    height=92,
                ).pack(
                    padx=10,
                    pady=(4, 4) if index > 0 else (8, 4),
                )

                tk.Label(
                    tile,
                    text=name if len(name) <= 24 else f"{name[:21]}...",
                    bg=_SURFACE_BG,
                    fg=_TEXT_PRIMARY,
                    font=self.menu_font,
                    wraplength=130,
                    height=2,
                ).pack(fill=tk.X, padx=6)

                if index == 0:
                    tk.Label(
                        tile,
                        text="Current image",
                        bg=_SURFACE_BG,
                        fg=_TEXT_SECONDARY,
                        font=self.menu_font,
                    ).pack(side=tk.BOTTOM, pady=(0, 6))

            add_tile = tk.Frame(
                reference_row,
                bg=_SURFACE_BG,
                width=150,
                height=220,
                highlightthickness=1,
                highlightbackground=_BORDER_COLOR,
            )
            add_tile.pack(side=tk.LEFT, padx=(0, 8))
            add_tile.pack_propagate(False)
            self._toolbar_button(
                add_tile,
                "Add image",
                add_reference_images,
                state=tk.DISABLED if in_flight[0] else tk.NORMAL,
            ).pack(fill=tk.X, padx=10, pady=(78, 8))
            tk.Label(
                add_tile,
                text="PNG, JPG, and more",
                bg=_SURFACE_BG,
                fg=_TEXT_SECONDARY,
                font=self.menu_font,
            ).pack()
            panel.update_idletasks()
            reference_canvas.configure(
                scrollregion=reference_canvas.bbox("all")
            )
            update_reference_scroll()

        tk.Frame(
            area,
            bg=_BORDER_COLOR,
            height=1,
        ).grid(row=4, column=0, sticky="ew", pady=(16, 14))

        tk.Label(
            area,
            text="What would you like to change?",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.menu_font,
        ).grid(row=5, column=0, sticky="w", pady=(0, 6))

        request_view = tk.Text(
            area,
            height=4,
            width=40,
            wrap=tk.WORD,
            font=self.menu_font,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            insertbackground=_TEXT_PRIMARY,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=_BORDER_COLOR,
            highlightcolor=_ACCENT_BG,
        )
        request_view.grid(row=6, column=0, sticky="nsew")
        button_bar = tk.Frame(area, bg=_HEADER_BG)
        button_bar.grid(row=8, column=0, sticky="ew", pady=(14, 0))
        apply_btn = self._accent_button(button_bar, "Apply changes")
        apply_btn.pack(side=tk.RIGHT)
        self._finalize_dialog(panel, width, height)
        refresh_reference_images()
        request_view.focus_set()

        def panel_alive() -> bool:
            try:
                return bool(panel.winfo_exists())
            except tk.TclError:
                return False

        def on_apply_click() -> None:
            if in_flight[0]:
                return
            api_key = os.environ.get("OPENROUTER_API_KEY")
            if not api_key:
                messagebox.showerror(
                    "TransImage",
                    "No API key configured.\n"
                    "Set OPENROUTER_API_KEY in .env",
                    parent=panel,
                )
                return
            request = request_view.get("1.0", "end-1c").strip()
            if not request:
                messagebox.showerror(
                    "Modify images",
                    "Please enter a modification request.",
                    parent=panel,
                )
                return
            image = self.display_master
            if image is None:
                return
            request_images = tuple(reference_images)
            snapshot_desc = self.last_description or ""
            in_flight[0] = True
            apply_btn.configure(text="Working...", state=tk.DISABLED)
            refresh_reference_images()

            def on_done(result) -> None:
                in_flight[0] = False
                updated_current_image = self.display_master is image
                if updated_current_image:
                    self.source_image = result
                    self.display_master = make_display_master(result)
                    reference_images[0] = self.display_master.copy()
                    reference_names[0] = (
                        self.source_path.name
                        if self.source_path is not None
                        else "Current image"
                    )
                    self._detection_normalized = None
                    self._paint()
                if panel_alive():
                    if updated_current_image:
                        request_view.delete("1.0", "end")
                        refresh_reference_images()
                    apply_btn.configure(
                        text="Apply changes", state=tk.NORMAL
                    )

            def on_error(error_msg: str) -> None:
                in_flight[0] = False
                if panel_alive():
                    refresh_reference_images()
                    apply_btn.configure(
                        text="Apply changes", state=tk.NORMAL
                    )
                    messagebox.showerror("Error", error_msg, parent=panel)

            modify_image_async(
                self.root,
                request_images,
                api_key,
                request,
                snapshot_desc,
                on_done,
                on_error,
            )

        apply_btn.configure(command=on_apply_click)

    def _ask_export_target(
        self,
        parent: tk.Misc,
        title: str,
        filetypes: tuple[tuple[str, str], ...],
        type_var: tk.StringVar,
        formats: tuple[str, ...],
        default_fmt: str,
        stem: str,
    ) -> tuple[Path, str] | None:
        folder = export_dir()
        kwargs: dict[str, str] = {}
        try:
            folder.mkdir(parents=True, exist_ok=True)
            kwargs["initialdir"] = str(folder)
        except OSError:
            pass
        fmt = type_var.get()
        if fmt not in formats:
            fmt = default_fmt
        suggested = build_export_path(folder, stem, fmt, datetime.now())
        selected = filedialog.asksaveasfilename(
            parent=parent,
            title=title,
            filetypes=filetypes,
            defaultextension=f".{fmt.lower()}",
            initialfile=suggested.name,
            typevariable=type_var,
            **kwargs,
        )
        if not selected:
            return None
        saved, fmt = resolve_export_target(
            selected, type_var.get(), formats, default_fmt
        )
        if str(saved) != str(Path(selected)) and saved.exists():
            if not messagebox.askyesno(
                title,
                f"{saved.name} already exists.\nDo you want to replace it?",
                parent=parent,
            ):
                return None
        return saved, fmt

    def _on_export_image(self) -> None:
        image = self.source_image
        if image is None:
            return
        stem = self.source_path.stem if self.source_path is not None else "image"
        target = self._ask_export_target(
            self.root,
            "Export image",
            _EXPORT_FILETYPES,
            self.export_type_var,
            EXPORT_FORMATS,
            DEFAULT_EXPORT_FORMAT,
            stem,
        )
        if target is None:
            return
        saved, fmt = target
        try:
            save_image(image, saved, fmt)
        except Exception as exc:
            messagebox.showerror(
                "Export image",
                f"Could not export the image.\n{exc}",
                parent=self.root,
            )
            return
        messagebox.showinfo(
            "Export image",
            f"Saved to:\n{saved}",
            parent=self.root,
        )

    def _on_generate_video(self) -> None:
        panel = tk.Toplevel(self.root)
        panel.title("Generate video")
        panel.configure(bg=_HEADER_BG)
        panel.transient(self.root)

        width, height = 720, 620
        parent_x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - width) // 2
        )
        parent_y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - height) // 2
        )
        panel.geometry(f"{width}x{height}+{parent_x}+{parent_y}")

        area = tk.Frame(panel, bg=_HEADER_BG)
        area.pack(fill=tk.BOTH, expand=True, padx=18, pady=16)
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)

        notebook = ttk.Notebook(area)
        notebook.grid(row=0, column=0, sticky="nsew")
        notebook.enable_traversal()

        text_tab = tk.Frame(notebook, bg=_HEADER_BG)
        image_tab = tk.Frame(notebook, bg=_HEADER_BG)
        video_tab = tk.Frame(notebook, bg=_HEADER_BG)
        notebook.add(text_tab, text="Text to video")
        notebook.add(image_tab, text="Image to video")
        notebook.add(video_tab, text="Video to video")

        def make_request_view(parent: tk.Misc, label: str) -> tk.Text:
            tk.Label(
                parent,
                text=label,
                bg=_HEADER_BG,
                fg=_TEXT_PRIMARY,
                font=self.menu_font,
            ).pack(anchor="w", pady=(0, 6))
            view = tk.Text(
                parent,
                height=7,
                width=48,
                wrap=tk.WORD,
                font=self.menu_font,
                bg=_SURFACE_BG,
                fg=_TEXT_PRIMARY,
                insertbackground=_TEXT_PRIMARY,
                relief=tk.FLAT,
                highlightthickness=1,
                highlightbackground=_BORDER_COLOR,
                highlightcolor=_ACCENT_BG,
            )
            view.pack(fill=tk.BOTH, expand=True)
            return view

        text_content = tk.Frame(text_tab, bg=_HEADER_BG)
        text_content.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)
        text_prompt = make_request_view(
            text_content, "Describe the video you want to generate"
        )

        image_content = tk.Frame(image_tab, bg=_HEADER_BG)
        image_content.pack(fill=tk.BOTH, expand=True, padx=12, pady=10)
        image_content.columnconfigure(0, weight=1)
        image_content.rowconfigure(2, weight=1)
        tk.Label(
            image_content,
            text="Image description (optional)",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.menu_font,
        ).grid(row=0, column=0, sticky="w", pady=(0, 6))
        desc_view = scrolledtext.ScrolledText(
            image_content,
            height=4,
            width=48,
            wrap=tk.WORD,
            font=self.menu_font,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=_BORDER_COLOR,
            highlightcolor=_ACCENT_BG,
            state=tk.DISABLED,
        )
        desc_view.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        desc_view.configure(state=tk.NORMAL)
        desc_view.insert(
            "1.0",
            self.last_description
            or (
                "Open an image to generate a video from it."
                if self.display_master is None
                else "No description generated (optional)."
            ),
        )
        desc_view.configure(state=tk.DISABLED)
        image_request_area = tk.Frame(image_content, bg=_HEADER_BG)
        image_request_area.grid(row=2, column=0, sticky="nsew")
        image_prompt = make_request_view(
            image_request_area, "Describe how to animate the current image"
        )

        video_content = tk.Frame(video_tab, bg=_HEADER_BG)
        video_content.pack(fill=tk.BOTH, expand=True, padx=12, pady=10)
        video_content.columnconfigure(0, weight=1)
        video_content.rowconfigure(2, weight=1)
        video_url_var = tk.StringVar()
        video_row = tk.Frame(video_content, bg=_HEADER_BG)
        video_row.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        video_row.columnconfigure(0, weight=1)
        tk.Label(
            video_row,
            text="Public video link (HTTPS)",
            bg=_HEADER_BG,
            fg=_TEXT_PRIMARY,
            font=self.menu_font,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))
        video_url_entry = tk.Entry(
            video_row,
            textvariable=video_url_var,
            font=self.menu_font,
            bg=_SURFACE_BG,
            fg=_TEXT_PRIMARY,
            insertbackground=_TEXT_PRIMARY,
            relief=tk.FLAT,
            highlightthickness=1,
            highlightbackground=_BORDER_COLOR,
            highlightcolor=_ACCENT_BG,
        )
        video_url_entry.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        video_remove_button = self._toolbar_button(
            video_row, "Remove video", lambda: video_url_var.set("")
        )
        video_remove_button.grid(row=1, column=1, sticky="e", padx=(8, 0))
        tk.Label(
            video_content,
            text="Use a link the video model can access; local file paths are not reachable.",
            bg=_HEADER_BG,
            fg=_TEXT_SECONDARY,
            font=self.menu_font,
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", pady=(0, 8))
        video_request_area = tk.Frame(video_content, bg=_HEADER_BG)
        video_request_area.grid(row=2, column=0, sticky="nsew")
        video_prompt = make_request_view(
            video_request_area, "Describe how to transform the referenced video"
        )

        audio_paths: dict[str, Path | None] = {"image": None, "video": None}
        audio_status = {
            "image": tk.StringVar(value="No voice audio selected (optional)"),
            "video": tk.StringVar(value="No voice audio selected (optional)"),
        }
        recorders: dict[str, VoiceRecorder | None] = {"image": None, "video": None}
        record_buttons: dict[str, tk.Button] = {}
        play_buttons: dict[str, tk.Button] = {}
        recorded_files: set[Path] = set()
        media_action_buttons = [video_remove_button]

        def choose_audio(mode: str) -> None:
            if recorders[mode] is not None:
                messagebox.showinfo(
                    "Voice recording",
                    "Stop the current recording before choosing a voice file.",
                    parent=panel,
                )
                return
            selected = filedialog.askopenfilename(
                parent=panel,
                title="Choose voice audio",
                filetypes=_AUDIO_FILETYPES,
            )
            if selected:
                audio_paths[mode] = Path(selected)
                audio_status[mode].set(f"Selected: {Path(selected).name}")
                play_buttons[mode].configure(state=tk.NORMAL)

        def play_audio(mode: str) -> None:
            path = audio_paths[mode]
            if path is None:
                return
            try:
                open_with_system_player(path)
            except Exception as exc:
                messagebox.showerror(
                    "Voice recording",
                    f"Could not play the selected voice audio.\n{exc}",
                    parent=panel,
                )

        def remove_audio(mode: str) -> None:
            if recorders[mode] is not None:
                messagebox.showinfo(
                    "Voice recording",
                    "Stop the current recording before removing voice audio.",
                    parent=panel,
                )
                return
            path = audio_paths[mode]
            if path is not None and path in recorded_files:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    messagebox.showerror(
                        "Voice recording",
                        f"Could not remove the recorded voice audio.\n{exc}",
                        parent=panel,
                    )
                    return
                recorded_files.discard(path)
            audio_paths[mode] = None
            audio_status[mode].set("No voice audio selected (optional)")
            play_buttons[mode].configure(state=tk.DISABLED)

        def toggle_recording(mode: str) -> None:
            recorder = recorders[mode]
            button = record_buttons[mode]
            if recorder is None:
                if any(active is not None for active in recorders.values()):
                    messagebox.showinfo(
                        "Voice recording",
                        "Stop the other voice recording before starting a new one.",
                        parent=panel,
                    )
                    return
                recorder = VoiceRecorder()
                try:
                    recorder.start()
                except Exception as exc:
                    messagebox.showerror(
                        "Voice recording",
                        f"Could not start microphone recording.\n{exc}",
                        parent=panel,
                    )
                    return
                recorders[mode] = recorder
                audio_paths[mode] = None
                play_buttons[mode].configure(state=tk.DISABLED)
                button.configure(text="Stop recording")
                audio_status[mode].set("Recording voice…")
                return
            try:
                path = recorder.stop()
            except Exception as exc:
                recorders[mode] = None
                button.configure(text="Record voice")
                audio_status[mode].set("No voice audio selected (optional)")
                play_buttons[mode].configure(state=tk.DISABLED)
                messagebox.showerror(
                    "Voice recording",
                    f"Could not finish microphone recording.\n{exc}",
                    parent=panel,
                )
                return
            recorders[mode] = None
            recorded_files.add(path)
            audio_paths[mode] = path
            button.configure(text="Record voice")
            audio_status[mode].set(f"Recorded: {path.name}")
            play_buttons[mode].configure(state=tk.NORMAL)

        def add_audio_controls(parent: tk.Misc, mode: str) -> None:
            row = tk.Frame(parent, bg=_HEADER_BG)
            row.grid(sticky="ew", pady=(12, 0))
            tk.Label(
                row,
                textvariable=audio_status[mode],
                bg=_HEADER_BG,
                fg=_TEXT_SECONDARY,
                font=self.menu_font,
                anchor="w",
            ).pack(anchor="w", fill=tk.X, pady=(0, 6))
            actions = tk.Frame(row, bg=_HEADER_BG)
            actions.pack(anchor="w", fill=tk.X)
            choose_button = self._toolbar_button(
                actions, "Choose voice file", lambda: choose_audio(mode)
            )
            choose_button.pack(side=tk.LEFT, padx=(0, 6))
            media_action_buttons.append(choose_button)
            button = self._toolbar_button(
                actions, "Record voice", lambda: toggle_recording(mode)
            )
            button.pack(side=tk.LEFT, padx=(0, 6))
            record_buttons[mode] = button
            media_action_buttons.append(button)
            play_button = self._toolbar_button(
                actions, "Play voice", lambda: play_audio(mode), state=tk.DISABLED
            )
            play_button.pack(side=tk.LEFT, padx=(0, 6))
            play_buttons[mode] = play_button
            media_action_buttons.append(play_button)
            remove_button = self._toolbar_button(
                actions, "Remove voice", lambda: remove_audio(mode)
            )
            remove_button.pack(side=tk.LEFT)
            media_action_buttons.append(remove_button)

        image_audio_tab = tk.Frame(image_content, bg=_HEADER_BG)
        image_audio_tab.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        add_audio_controls(image_audio_tab, "image")

        video_audio_tab = tk.Frame(video_content, bg=_HEADER_BG)
        video_audio_tab.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        add_audio_controls(video_audio_tab, "video")

        def cleanup_recordings() -> list[str]:
            errors = []
            for mode, recorder in tuple(recorders.items()):
                if recorder is not None:
                    try:
                        recorded_files.add(recorder.stop())
                    except Exception as exc:
                        errors.append(str(exc))
                    recorders[mode] = None
            for path in tuple(recorded_files):
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    errors.append(f"Could not remove temporary voice file {path}: {exc}")
            recorded_files.clear()
            return errors

        button_bar = tk.Frame(area, bg=_HEADER_BG)
        button_bar.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        status_label = tk.Label(
            button_bar,
            text="",
            bg=_HEADER_BG,
            fg=_TEXT_SECONDARY,
            font=self.menu_font,
        )
        status_label.pack(side=tk.LEFT)
        generate_btn = self._accent_button(button_bar, "Generate")
        generate_btn.pack(side=tk.RIGHT)
        self._finalize_dialog(panel, width, height)
        text_prompt.focus_set()
        submission_active = False

        def panel_alive() -> bool:
            try:
                return bool(panel.winfo_exists())
            except tk.TclError:
                return False

        def set_media_controls_enabled(enabled: bool) -> None:
            for button in media_action_buttons:
                button.configure(state=tk.NORMAL if enabled else tk.DISABLED)
            video_url_entry.configure(
                state=tk.NORMAL if enabled else tk.DISABLED
            )
            for mode, button in play_buttons.items():
                button.configure(
                    state=(
                        tk.NORMAL
                        if enabled and audio_paths[mode] is not None
                        else tk.DISABLED
                    )
                )

        def set_video_tabs_enabled(enabled: bool) -> None:
            state = "normal" if enabled else "disabled"
            for tab in (text_tab, image_tab, video_tab):
                notebook.tab(tab, state=state)

        def on_generate_click() -> None:
            nonlocal submission_active
            api_key = os.environ.get("OPENROUTER_API_KEY")
            if not api_key:
                messagebox.showerror(
                    "TransImage",
                    "No API key configured.\n"
                    "Set OPENROUTER_API_KEY in .env",
                    parent=panel,
                )
                return
            modes: tuple[VideoMode, ...] = ("text", "image", "video")
            mode = modes[notebook.index("current")]
            prompt_views = {
                "text": text_prompt,
                "image": image_prompt,
                "video": video_prompt,
            }
            request = prompt_views[mode].get("1.0", "end-1c").strip()
            if not request:
                messagebox.showerror(
                    "Generate video",
                    "Please enter a video request.",
                    parent=panel,
                )
                return
            image = self.display_master if mode == "image" else None
            selected_video_url = (
                video_url_var.get().strip() if mode == "video" else None
            )
            try:
                validate_video_inputs(mode, image, selected_video_url)
            except ValueError as exc:
                messagebox.showerror("Generate video", str(exc), parent=panel)
                return
            if any(recorder is not None for recorder in recorders.values()):
                messagebox.showerror(
                    "Generate video",
                    "Stop the voice recording before generating the video.",
                    parent=panel,
                )
                return
            if self._video_in_flight:
                messagebox.showinfo(
                    "Generation in progress",
                    "A video generation request is still running. "
                    "Wait for it to finish; no generated video is available yet.",
                    parent=panel,
                )
                return
            snapshot_desc = (
                (self.last_description or "") if mode == "image" else ""
            )
            duration = clamp_duration(self.video_duration_var.get())
            audio_path = audio_paths[mode] if mode in audio_paths else None
            stem = "video"
            if mode == "image" and self.source_path is not None:
                stem = self.source_path.stem
            self._video_in_flight = True
            submission_active = True
            set_video_tabs_enabled(False)
            set_media_controls_enabled(False)
            generate_btn.configure(text="Starting…", state=tk.DISABLED)
            status_label.configure(text="Starting…")

            def on_status(status: str, elapsed: float) -> None:
                if panel_alive():
                    formatted_status = _format_status(status, elapsed)
                    generate_btn.configure(text=formatted_status)
                    status_label.configure(text=formatted_status)

            def on_done(path: Path) -> None:
                nonlocal submission_active
                submission_active = False
                self._video_in_flight = False
                if panel_alive():
                    set_video_tabs_enabled(True)
                    set_media_controls_enabled(True)
                    generate_btn.configure(text="Generate", state=tk.NORMAL)
                    status_label.configure(text="")
                    cleanup_errors = []
                else:
                    cleanup_errors = cleanup_recordings()
                if cleanup_errors:
                    messagebox.showerror(
                        "Voice recording",
                        "\n".join(cleanup_errors),
                        parent=panel if panel_alive() else self.root,
                    )
                self._open_video_player(path, stem)

            def on_error(error_msg: str) -> None:
                nonlocal submission_active
                submission_active = False
                self._video_in_flight = False
                parent: tk.Misc = self.root
                if panel_alive():
                    set_video_tabs_enabled(True)
                    set_media_controls_enabled(True)
                    generate_btn.configure(text="Generate", state=tk.NORMAL)
                    status_label.configure(text="")
                    parent = panel
                    cleanup_errors = []
                else:
                    cleanup_errors = cleanup_recordings()
                if cleanup_errors:
                    error_msg += "\n\n" + "\n".join(cleanup_errors)
                messagebox.showerror("Error", error_msg, parent=parent)

            generate_video_async(
                self.root,
                image,
                api_key,
                request,
                duration,
                snapshot_desc,
                on_status,
                on_done,
                on_error,
                mode=mode,
                video_url=selected_video_url,
                audio_path=audio_path,
            )

        generate_btn.configure(command=on_generate_click)

        def close_panel() -> None:
            if not submission_active:
                cleanup_errors = cleanup_recordings()
                if cleanup_errors:
                    messagebox.showerror(
                        "Voice recording",
                        "\n".join(cleanup_errors),
                        parent=panel,
                    )
            panel.destroy()

        panel.protocol("WM_DELETE_WINDOW", close_panel)
        panel.bind("<Escape>", lambda _event: close_panel())

    def _open_video_player(self, path: Path, stem: str) -> None:
        player = tk.Toplevel(self.root)
        player.title("Video preview")
        player.configure(bg=_VIEWPORT_BG)
        player.transient(self.root)

        width, height = 800, 560
        parent_x = self.root.winfo_rootx() + max(
            0, (self.root.winfo_width() - width) // 2
        )
        parent_y = self.root.winfo_rooty() + max(
            0, (self.root.winfo_height() - height) // 2
        )
        player.geometry(f"{width}x{height}+{parent_x}+{parent_y}")
        player.minsize(480, 360)

        controls = tk.Frame(player, bg=_HEADER_BG)
        controls.pack(side=tk.BOTTOM, fill=tk.X)
        canvas = tk.Canvas(
            player, bg=_VIEWPORT_BG, highlightthickness=0, bd=0
        )
        canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        play_btn = self._toolbar_button(controls, "Pause", lambda: None)
        play_btn.configure(width=7)
        play_btn.pack(side=tk.LEFT, padx=(10, 6), pady=8)
        system_btn = self._toolbar_button(
            controls,
            "Open in system player",
            lambda: None,
        )
        system_btn.pack(side=tk.LEFT, pady=8)
        export_btn = self._accent_button(controls, "Export video")
        export_btn.pack(side=tk.RIGHT, padx=10, pady=8)
        player.update_idletasks()

        state_labels = {"playing": "Pause", "paused": "Play", "ended": "Replay"}

        def on_state(state: str) -> None:
            play_btn.configure(text=state_labels.get(state, "Play"))

        playback = VideoPlayback(player, canvas, path, on_state)
        cleaned = [False]

        def cleanup() -> None:
            if cleaned[0]:
                return
            cleaned[0] = True
            playback.close()
            _delete_temp_video(path)

        def on_close() -> None:
            cleanup()
            try:
                player.destroy()
            except tk.TclError:
                pass

        def on_destroy(event: tk.Event) -> None:
            if event.widget is player:
                cleanup()

        def on_system_player() -> None:
            try:
                open_with_system_player(path)
            except OSError as exc:
                messagebox.showerror(
                    "Video preview",
                    f"Could not open the system player.\n{exc}",
                    parent=player,
                )

        play_btn.configure(command=playback.toggle)
        system_btn.configure(command=on_system_player)
        export_btn.configure(
            command=lambda: self._on_export_video(player, path, stem)
        )
        player.protocol("WM_DELETE_WINDOW", on_close)
        player.bind("<Destroy>", on_destroy, add="+")

    def _on_export_video(self, panel: tk.Misc, path: Path, stem: str) -> None:
        target = self._ask_export_target(
            panel,
            "Export video",
            _EXPORT_VIDEO_FILETYPES,
            self.video_export_type_var,
            VIDEO_EXPORT_FORMATS,
            DEFAULT_VIDEO_EXPORT_FORMAT,
            stem,
        )
        if target is None:
            return
        saved, _fmt = target
        try:
            save_video(path, saved)
        except Exception as exc:
            messagebox.showerror(
                "Export video",
                f"Could not export the video.\n{exc}",
                parent=panel,
            )
            return
        messagebox.showinfo(
            "Export video",
            f"Saved to:\n{saved}",
            parent=panel,
        )

    def _on_map(self, _event: tk.Event) -> None:
        self._mapped = True
        self._schedule_paint()

    def _on_configure(self, event: tk.Event) -> None:
        if event.widget is not self.viewport or not self._mapped:
            return
        size = (int(event.width), int(event.height))
        if size == self._seen_size:
            return
        self._seen_size = size
        self._schedule_paint()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self.root or self._after_id is None:
            return
        try:
            self.root.after_cancel(self._after_id)
        except tk.TclError:
            pass
        self._after_id = None

    def _schedule_paint(self) -> None:
        if not self._mapped:
            return
        if self._after_id is not None:
            self.root.after_cancel(self._after_id)
        self._after_id = self.root.after(80, self._paint)

    def _paint(self) -> None:
        self._after_id = None
        if not self._mapped:
            return
        width = self.viewport.winfo_width()
        height = self.viewport.winfo_height()
        if width <= 1 or height <= 1:
            return
        if self.display_master is None:
            self._draw_hint(width, height)
            return
        self._draw_image(width, height)

    def _draw_hint(self, width: int, height: int) -> None:
        self.viewport.delete("all")
        self._photo = None
        center_x = width / 2
        center_y = height / 2
        self.viewport.create_rectangle(
            center_x - 28,
            center_y - 54,
            center_x + 28,
            center_y - 10,
            outline=_BORDER_COLOR,
            width=2,
        )
        self.viewport.create_oval(
            center_x + 7,
            center_y - 44,
            center_x + 17,
            center_y - 34,
            outline=_TEXT_SECONDARY,
            width=2,
        )
        self.viewport.create_line(
            center_x - 20,
            center_y - 18,
            center_x - 4,
            center_y - 34,
            center_x + 8,
            center_y - 22,
            center_x + 17,
            center_y - 29,
            center_x + 22,
            center_y - 24,
            fill=_TEXT_SECONDARY,
            width=2,
        )
        self.viewport.create_text(
            center_x,
            center_y + 18,
            text="Open an image to get started",
            fill=_TEXT_PRIMARY,
            font=(self.wordmark_font[0], 16, "bold"),
            anchor=tk.CENTER,
        )
        self.viewport.create_text(
            center_x,
            center_y + 46,
            text=f"Choose Open image or press {self.open_shortcut}",
            fill=_TEXT_SECONDARY,
            font=self.menu_font,
            anchor=tk.CENTER,
        )

    def _draw_image(self, width: int, height: int) -> None:
        master = self.display_master
        if master is None:
            return
        image_w, image_h = master.size
        display_w, display_h, offset_x, offset_y = fit_image(
            image_w, image_h, width, height
        )
        if display_w <= 0 or display_h <= 0:
            return
        if (display_w, display_h) == master.size:
            resized = master
        else:
            resized = master.resize(
                (display_w, display_h), Image.Resampling.LANCZOS
            )
        photo = ImageTk.PhotoImage(resized.convert("RGBA"))
        self._photo = photo
        self.viewport.delete("all")
        self.viewport.create_image(
            offset_x,
            offset_y,
            image=self._photo,
            anchor=tk.NW,
            tags="image",
        )
        if self._detection_normalized is not None:
            label_family = self.wordmark_font[0]
            for n_x, n_y, n_w, n_h, label in self._detection_normalized:
                box_x = offset_x + n_x * display_w
                box_y = offset_y + n_y * display_h
                box_w = n_w * display_w
                box_h = n_h * display_h
                self.viewport.create_rectangle(
                    box_x,
                    box_y,
                    box_x + box_w,
                    box_y + box_h,
                    outline="#00ff00",
                    width=2,
                    tags="detection",
                )
                self.viewport.create_text(
                    box_x,
                    box_y - 4,
                    text=label,
                    fill="#00ff00",
                    anchor=tk.SW,
                    font=(label_family, 10),
                    tags="detection",
                )


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()
