import tkinter as tk
from collections import Counter, deque
from itertools import groupby
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
from tkinter import filedialog, ttk

import cv2
from cv2_enumerate_cameras import CameraInfo, enumerate_cameras, supported_backends
from PIL import Image, ImageOps, ImageTk

from detect import IMAGE_SUFFIXES, MODELS_DIR, VIDEO_SUFFIXES, load_model


BACKGROUND = "#111723"
PANEL = "#1b2434"
PREVIEW = "#0a101a"
TEXT = "#f4f7fc"
MUTED = "#aebcd1"
ACCENT = "#9ce5c8"
TASK_SUFFIXES = {
    "Object detection": "",
    "Instance segmentation": "-seg",
    "Semantic segmentation": "-sem",
    "Depth estimation": "-depth",
    "Image classification": "-cls",
    "Pose estimation": "-pose",
    "Oriented boxes": "-obb",
    "Text recognition (OCR)": "-ocr",
}
MODEL_SIZES = {"n": "Nano", "s": "Small", "m": "Medium", "l": "Large", "x": "Extra Large"}
TRACKING = "Object tracking"
DETECTION = "Object detection"
TRACKING_SUFFIXES = {"": "Detection", "-seg": "Masks", "-pose": "Pose", "-obb": "Oriented"}

def installed_models(function: str) -> dict[str, Path]:
    suffixes = TRACKING_SUFFIXES if function == TRACKING else (TASK_SUFFIXES[function],)
    models = {}
    for family in ("yolo26", "yolo11"):
        for suffix in suffixes:
            for code, size in MODEL_SIZES.items():
                weights = MODELS_DIR / family / f"{family}{code}{suffix}.pt"
                if weights.is_file():
                    label = f"{family.upper()} {size}"
                    if function == TRACKING:
                        label += f" · {TRACKING_SUFFIXES[suffix]}"
                    models[label] = weights
    return models


def summarize_result(result) -> str:
    if result.texts is not None:
        lines = [" ".join(word["text"] for word in group)
                 for _, group in groupby(result.texts, key=lambda word: word["line"])]
        return "\n".join(lines) or "No text recognized."
    if result.probs is not None:
        return "\n".join(f"{result.names[index]}  {float(result.probs.data[index]):.1%}"
                         for index in result.probs.top5)
    if result.depth is not None:
        depth = result.depth.data
        height, width = depth.shape
        return f"Estimated distance at center: {float(depth[height // 2, width // 2]):.2f} m"
    if result.semantic_mask is not None:
        class_ids = result.semantic_mask.data.unique().tolist()
        return "Pixel classes: " + ", ".join(result.names[index] for index in class_ids if index in result.names)

    boxes = result.obb if result.obb is not None else result.boxes
    labels = Counter(result.names[int(label)] for label in boxes.cls.tolist()) if boxes is not None else Counter()
    return "   ·   ".join(f"{count} × {label}" for label, count in labels.most_common()) or "No objects detected."


class DetectorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.mode = tk.StringVar(value="Image")
        self.file_path = tk.StringVar()
        self.status = tk.StringVar(value="Choose an image to begin.")
        self.summary = tk.StringVar()
        self.result_title = tk.StringVar(value="Results")
        self.stop_requested = Event()
        self.messages = SimpleQueue()
        self.camera_results = SimpleQueue()
        self.cameras: list[CameraInfo] = []
        self.searching_cameras = False
        self.frames = deque(maxlen=1)
        self.available_models: dict[str, Path] = {}
        self.class_filters = {}
        self.class_catalogs = {}
        self.model = None
        self.loaded_weights = None
        self.preview_image = None
        self.preview_photo = None

        root.title("YOLO Object Detector")
        root.geometry("1000x660")
        root.minsize(720, 560)
        root.configure(background=BACKGROUND)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TButton", padding=(12, 8))
        style.configure("Start.TButton", background=ACCENT, foreground=PREVIEW, font=("Segoe UI", 10, "bold"))
        style.map("Start.TButton", background=[("disabled", "#81948e"), ("active", "#c1f6e1")])
        style.configure("Source.TRadiobutton", background=PANEL, foreground=TEXT, padding=(4, 6))
        style.map("Source.TRadiobutton", background=[("active", "#263447")], foreground=[("disabled", MUTED)])

        header = tk.Frame(root, background=BACKGROUND)
        header.pack(fill="x", padx=24, pady=(20, 16))
        tk.Label(header, text="YOLO Object Detector", font=("Segoe UI", 23, "bold"),
                 background=BACKGROUND, foreground=TEXT).pack(anchor="w")

        body = tk.Frame(root, background=BACKGROUND)
        body.pack(fill="both", expand=True, padx=24, pady=(0, 20))
        sidebar = tk.Frame(body, background=PANEL, padx=16, pady=14)
        sidebar.pack(side="left", fill="y", padx=(0, 14))
        tk.Label(sidebar, text="Source", background=PANEL, foreground=TEXT,
                 font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 8))
        selector = tk.Frame(sidebar, background=PANEL)
        selector.pack(fill="x", pady=(0, 12))
        self.source_buttons = []
        for mode in ("Image", "Video", "Camera"):
            button = ttk.Radiobutton(selector, text=mode, value=mode, variable=self.mode,
                                     command=self.change_mode, style="Source.TRadiobutton")
            button.pack(side="left")
            self.source_buttons.append(button)

        self.file_label = tk.Label(sidebar, text="Image file", background=PANEL, foreground=MUTED)
        self.file_label.pack(anchor="w")
        self.file_entry = ttk.Entry(sidebar, textvariable=self.file_path, width=28, state="readonly")
        self.file_entry.pack(fill="x", pady=(4, 6))
        self.browse_button = ttk.Button(sidebar, text="Browse…", command=self.browse)
        self.browse_button.pack(fill="x")

        self.camera_label = tk.Label(sidebar, text="Camera device", background=PANEL, foreground=MUTED)
        self.camera_menu = ttk.Combobox(sidebar, state="readonly", width=26)
        self.refresh_button = ttk.Button(sidebar, text="Refresh cameras", command=self.refresh_cameras)

        self.function_label = tk.Label(sidebar, text="Function", background=PANEL, foreground=TEXT,
                                       font=("Segoe UI", 12, "bold"))
        self.function_label.pack(anchor="w", pady=(16, 4))
        self.function_menu = ttk.Combobox(sidebar, state="readonly", values=[*TASK_SUFFIXES, TRACKING], width=26)
        self.function_menu.pack(fill="x")
        self.function_menu.current(0)
        self.function_menu.bind("<<ComboboxSelected>>", self.change_function)

        self.model_label = tk.Label(sidebar, text="Model", background=PANEL, foreground=TEXT,
                                    font=("Segoe UI", 12, "bold"))
        self.model_label.pack(anchor="w", pady=(16, 4))
        self.model_menu = ttk.Combobox(sidebar, state="readonly", width=26)
        self.model_menu.pack(fill="x")
        self.model_menu.bind("<<ComboboxSelected>>", self.update_filter_button)
        self.filter_button = ttk.Button(sidebar, command=self.choose_classes)

        actions = tk.Frame(sidebar, background=PANEL)
        actions.pack(fill="x", pady=(16, 0))
        self.start_button = ttk.Button(actions, text="Start", command=self.start, style="Start.TButton")
        self.start_button.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.stop_button = ttk.Button(actions, text="Stop", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", fill="x", expand=True)

        result = tk.Frame(body, background=PANEL, padx=14, pady=12)
        result.pack(side="left", fill="both", expand=True)
        tk.Label(result, textvariable=self.result_title, background=PANEL, foreground=TEXT,
                 font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 8))
        self.canvas = tk.Canvas(result, background=PREVIEW, highlightthickness=0, width=1, height=1)
        self.canvas.pack(fill="both", expand=True)
        self.canvas_image = self.canvas.create_image(0, 0)
        self.placeholder = self.canvas.create_text(
            0, 0, text="No results yet", fill=MUTED, font=("Segoe UI", 12)
        )
        self.canvas.bind("<Configure>", self.draw_preview)
        details = tk.Frame(result, background=PANEL)
        details.pack(fill="x", pady=(8, 0))
        self.result_details = tk.Text(details, height=3, width=1, wrap="word", state="disabled", relief="flat",
                                      background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        scrollbar = ttk.Scrollbar(details, command=self.result_details.yview)
        self.result_details.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.result_details.pack(side="left", fill="both", expand=True)

        tk.Label(root, textvariable=self.status, background=BACKGROUND, foreground=MUTED,
                 justify="left", anchor="w", wraplength=660).pack(fill="x", padx=24, pady=(0, 14))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.change_function()
        root.after(30, self.poll)

    def change_function(self, _event=None) -> None:
        function = self.function_menu.get()
        tracking = function == TRACKING
        previous = self.available_models.get(self.model_menu.get())
        self.available_models = installed_models(function)
        self.model_menu.configure(values=list(self.available_models))
        if self.available_models:
            choices = list(self.available_models.values())
            self.model_menu.current(choices.index(previous) if previous in choices else 0)
        else:
            self.model_menu.set("No local models")
            self.status.set("Install compatible model weights using README.md.")
        self.update_filter_button()
        if tracking and self.mode.get() == "Image":
            self.mode.set("Video")
            self.change_mode()
        self.set_running(False)

    def update_filter_button(self, _event=None) -> None:
        weights = self.available_models.get(self.model_menu.get())
        if self.function_menu.get() not in (DETECTION, TRACKING) or weights is None:
            self.filter_button.pack_forget()
            return
        classes = self.class_filters.get(weights, {})
        label = next(iter(classes.values())) if len(classes) == 1 else f"{len(classes)} selected"
        self.filter_button.configure(text=f"Objects · {label if classes else 'All'}")
        self.filter_button.pack(fill="x", pady=(8, 0), before=self.start_button.master)

    def choose_classes(self) -> None:
        weights = self.available_models[self.model_menu.get()]
        dialog = tk.Toplevel(self.root)
        dialog.title("Choose objects")
        dialog.transient(self.root)
        dialog.grab_set()
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill="both", expand=True)
        prompt = ttk.Label(panel, text="Reading class names from the model…")
        prompt.pack(anchor="w", pady=(0, 6))
        area = ttk.Frame(panel)
        area.pack(fill="both", expand=True)
        items = tk.Listbox(area, height=14, width=34, selectmode="multiple", exportselection=False)
        scroll = ttk.Scrollbar(area, command=items.yview)
        items.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        items.pack(fill="both", expand=True)
        actions = ttk.Frame(panel)
        actions.pack(fill="x", pady=(8, 0))
        entries = []

        def apply_selection(all_objects=False):
            picked = {} if all_objects else dict(entries[i] for i in items.curselection())
            if not all_objects and not picked:
                prompt.configure(text="Select a class or click All objects.")
                return
            self.class_filters[weights] = picked
            self.update_filter_button()
            dialog.destroy()

        ttk.Button(actions, text="All objects", command=lambda: apply_selection(True)).pack(side="left")
        apply = ttk.Button(actions, text="Apply", command=apply_selection, state="disabled")
        apply.pack(side="right")
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

        def populate(names):
            entries.extend(sorted(names.items(), key=lambda entry: entry[1]))
            selected = self.class_filters.get(weights, {})
            for row, (index, label) in enumerate(entries):
                items.insert("end", label)
                if index in selected:
                    items.selection_set(row)
            prompt.configure(text="Select one or more object classes.")
            apply.configure(state="normal")
            items.focus_set()

        if weights in self.class_catalogs:
            populate(self.class_catalogs[weights])
            return
        response = SimpleQueue()
        cached_model = self.model if weights == self.loaded_weights else None

        def read_names():
            try:
                model = cached_model if cached_model is not None else load_model(weights)
                response.put(dict(model.names))
            except Exception as error:
                response.put(str(error))

        def finish():
            if not dialog.winfo_exists():
                return
            try:
                names = response.get_nowait()
            except Empty:
                self.root.after(50, finish)
                return
            if isinstance(names, str):
                prompt.configure(text=f"Could not read classes. {names}", wraplength=320)
                return
            self.class_catalogs[weights] = names
            populate(names)

        Thread(target=read_names, daemon=True).start()
        self.root.after(50, finish)

    def change_mode(self) -> None:
        mode = self.mode.get()
        self.file_path.set("")
        if mode == "Camera":
            for widget in (self.file_label, self.file_entry, self.browse_button):
                widget.pack_forget()
            self.camera_label.pack(anchor="w", before=self.function_label)
            self.camera_menu.pack(fill="x", pady=(4, 6), before=self.function_label)
            self.refresh_button.pack(fill="x", before=self.function_label)
            self.refresh_cameras()
        else:
            for widget in (self.camera_label, self.camera_menu, self.refresh_button):
                widget.pack_forget()
            self.file_label.configure(text=f"{mode} file")
            self.file_label.pack(anchor="w", before=self.function_label)
            self.file_entry.pack(fill="x", pady=(4, 6), before=self.function_label)
            self.browse_button.pack(fill="x", before=self.function_label)
            self.status.set(f"Choose a {mode.lower()} file.")
            self.set_running(False)

    def refresh_cameras(self) -> None:
        self.status.set("Looking for cameras…")
        if not self.searching_cameras:
            self.searching_cameras = True
            Thread(target=self.find_cameras, daemon=True).start()
        self.set_running(False)

    def find_cameras(self) -> None:
        cameras = []
        error = None
        # Use a single backend to avoid listing the same camera twice.
        backends = (cv2.CAP_MSMF, cv2.CAP_DSHOW, cv2.CAP_AVFOUNDATION, cv2.CAP_V4L2, cv2.CAP_GSTREAMER)
        for backend in backends:
            if backend not in supported_backends or not cv2.videoio_registry.hasBackend(backend):
                continue
            try:
                cameras = enumerate_cameras(backend)
            except Exception as exc:
                error = str(exc)
                continue
            if cameras:
                break
        self.camera_results.put((cameras, error))

    def update_cameras(self, cameras: list[CameraInfo], error: str | None) -> None:
        selected = self.camera_menu.current()
        previous = self.cameras[selected] if selected >= 0 else None
        self.cameras = cameras
        self.searching_cameras = False
        self.camera_menu.configure(values=[f"{camera.name} ({camera.index})" for camera in cameras])
        self.camera_menu.set("")
        if cameras:
            selected = 0
            if previous is not None:
                previous_key = (previous.backend, previous.path or (previous.name, previous.index))
                for index, camera in enumerate(cameras):
                    camera_key = (camera.backend, camera.path or (camera.name, camera.index))
                    if camera_key == previous_key:
                        selected = index
                        break
            self.camera_menu.current(selected)
        if self.mode.get() == "Camera":
            if cameras:
                self.status.set("Select a camera and click Start.")
            elif error:
                self.status.set(f"Could not list cameras. {error}")
            else:
                self.status.set("No cameras found. Connect a camera and click Refresh cameras.")
            self.set_running(False)

    def browse(self) -> None:
        mode = self.mode.get()
        suffixes = IMAGE_SUFFIXES if mode == "Image" else VIDEO_SUFFIXES
        patterns = " ".join(f"*{suffix}" for suffix in sorted(suffixes))
        path = filedialog.askopenfilename(parent=self.root, title=f"Choose a {mode.lower()} file",
                                         filetypes=[(f"{mode} files", patterns)])
        if path:
            self.file_path.set(path)
            self.file_entry.xview_moveto(1)
            self.status.set("Ready. Click Start to detect objects.")

    def set_running(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        for button in (*self.source_buttons, self.browse_button, self.filter_button):
            button.configure(state=state)
        if self.function_menu.get() == TRACKING:
            self.source_buttons[0].configure(state="disabled")
        self.function_menu.configure(state="disabled" if running else "readonly")
        camera_ready = not self.searching_cameras and bool(self.cameras)
        self.camera_menu.configure(state="readonly" if camera_ready and not running else "disabled")
        self.refresh_button.configure(state="disabled" if running or self.searching_cameras else "normal")
        model_ready = bool(self.available_models) and not running
        self.model_menu.configure(state="readonly" if model_ready else "disabled")
        can_start = model_ready and (self.mode.get() != "Camera" or camera_ready)
        self.start_button.configure(state="normal" if can_start else "disabled")
        self.stop_button.configure(state="normal" if running else "disabled")

    def start(self) -> None:
        function = self.function_menu.get()
        tracking = function == TRACKING
        model_name = self.model_menu.get()
        weights = self.available_models.get(model_name)
        if weights is None:
            self.status.set("Select an installed model first.")
            return
        mode = self.mode.get()
        if mode == "Camera":
            selected = self.camera_menu.current()
            if self.searching_cameras or selected < 0:
                self.status.set("Select an available camera first.")
                return
            source = self.cameras[selected]
        else:
            source = Path(self.file_path.get())
            suffixes = IMAGE_SUFFIXES if mode == "Image" else VIDEO_SUFFIXES
            if not source.is_file() or source.suffix.lower() not in suffixes:
                self.status.set(f"Choose a supported {mode.lower()} file first.")
                return

        self.preview_image = None
        self.show_details("")
        self.result_title.set(f"{function} · {weights.stem}")
        self.draw_preview()
        self.stop_requested.clear()
        self.set_running(True)
        loading = tracking or weights != self.loaded_weights
        self.status.set(f"Loading {model_name}…" if loading else "Starting…")
        classes = None
        if function in (DETECTION, TRACKING):
            classes = list(self.class_filters.get(weights, {})) or None
        Thread(target=self.detect, args=(mode, source, weights, tracking, classes), daemon=True).start()

    def stop(self) -> None:
        self.stop_requested.set()
        self.stop_button.configure(state="disabled")
        self.status.set("Stopping…")

    def detect(self, mode: str, source: Path | CameraInfo, weights: Path, tracking: bool, classes=None) -> None:
        capture = None
        status = "Processing complete."
        try:
            if tracking or weights != self.loaded_weights:
                self.model = None
                self.loaded_weights = None
                self.model = load_model(weights)
                self.loaded_weights = weights
            if self.stop_requested.is_set():
                return
            if mode == "Image":
                with Image.open(source) as image:
                    self.publish_frame(ImageOps.exif_transpose(image).convert("RGB"), False, classes)
                return

            if mode == "Camera":
                capture = cv2.VideoCapture(source.index, source.backend)
            else:
                capture = cv2.VideoCapture(str(source))
            if not capture.isOpened():
                raise ValueError("Could not open the camera." if mode == "Camera" else "Could not open the video.")
            fps = capture.get(cv2.CAP_PROP_FPS) if mode == "Video" else 0
            interval = 1 / fps if fps > 0 else 0
            frame_count = 0
            while not self.stop_requested.is_set():
                started = monotonic()
                ok, frame = capture.read()
                if not ok:
                    if mode == "Camera" or frame_count == 0:
                        raise ValueError("Could not read frames from the selected source.")
                    break
                self.publish_frame(frame, tracking, classes)
                frame_count += 1
                if interval:
                    self.stop_requested.wait(max(0, interval - (monotonic() - started)))
        except Exception as error:
            status = f"Processing failed. {error}"
        finally:
            if capture is not None:
                capture.release()
            if tracking:
                # Track IDs and model callbacks belong to one stream.
                self.model = None
                self.loaded_weights = None
            self.messages.put("Processing stopped." if self.stop_requested.is_set() else status)

    def publish_frame(self, frame, tracking: bool, classes: list[int] | None = None) -> None:
        if tracking:
            result = self.model.track(frame, device="cpu", persist=True, tracker="bytetrack.yaml", classes=classes, verbose=False)[0]
        else:
            result = self.model.predict(frame, device="cpu", conf=0.25, classes=classes, verbose=False)[0]
        annotated = Image.fromarray(cv2.cvtColor(result.plot(), cv2.COLOR_BGR2RGB))
        self.frames.append((annotated, summarize_result(result)))

    def show_details(self, text: str) -> None:
        if text == self.summary.get():
            return
        self.summary.set(text)
        self.result_details.configure(state="normal")
        self.result_details.delete("1.0", "end")
        self.result_details.insert("1.0", text)
        self.result_details.configure(state="disabled")

    def poll(self) -> None:
        try:
            message = self.messages.get_nowait()
        except Empty:
            message = None

        try:
            self.preview_image, summary = self.frames.popleft()
        except IndexError:
            pass
        else:
            self.show_details(summary)
            self.draw_preview()
            if not self.stop_requested.is_set():
                self.status.set("Processing…")

        if message is not None:
            self.status.set(message)
            self.set_running(False)

        try:
            cameras, error = self.camera_results.get_nowait()
        except Empty:
            pass
        else:
            self.update_cameras(cameras, error)
        self.root.after(30, self.poll)

    def draw_preview(self, _event=None) -> None:
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        center = (width // 2, height // 2)
        self.canvas.coords(self.placeholder, *center)
        self.canvas.coords(self.canvas_image, *center)
        if self.preview_image is None:
            self.canvas.itemconfigure(self.canvas_image, image="")
            self.canvas.itemconfigure(self.placeholder, state="normal")
            self.preview_photo = None
            return
        scaled = self.preview_image.copy()
        scaled.thumbnail((width, height), Image.Resampling.BILINEAR)
        self.preview_photo = ImageTk.PhotoImage(scaled)
        self.canvas.itemconfigure(self.canvas_image, image=self.preview_photo)
        self.canvas.itemconfigure(self.placeholder, state="hidden")

    def close(self) -> None:
        self.stop_requested.set()
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    DetectorApp(window)
    window.mainloop()
