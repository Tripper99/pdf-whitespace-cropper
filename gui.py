"""
PDF White Border Cropper – Tkinter GUI v0.4.2
"""

from __future__ import annotations

import pathlib
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from crop_pdf_whitespace import (
    PADDING_POINTS,
    RENDER_DPI,
    WHITESPACE_THRESHOLD,
    preview_page_crop,
    process_pdf,
)

DEFAULT_SUFFIX = "_CROPPED"
QUEUE_POLL_MS = 100
SLIDER_DEBOUNCE_MS = 300
LOG_MAX_LINES = 500


class App:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("PDF White Border Cropper")
        self.root.minsize(800, 620)

        # State
        self.input_folder: pathlib.Path | None = None
        self.output_folder: pathlib.Path | None = None
        self.pdf_files: list[pathlib.Path] = []
        self.worker_thread: threading.Thread | None = None
        self.abort_event = threading.Event()
        self.msg_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._preview_refs: list[ImageTk.PhotoImage] = []
        self._slider_after_id: str | None = None

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI construction ─────────────────────────────────────────────

    def _build_ui(self) -> None:
        pad = {"padx": 6, "pady": 3}

        # ── Settings frame ──────────────────────────────────────────
        settings = ttk.LabelFrame(self.root, text="Settings")
        settings.pack(fill="x", **pad)

        # Input folder
        row = ttk.Frame(settings)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Input folder:").pack(side="left")
        self.input_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.input_var, state="readonly").pack(
            side="left", fill="x", expand=True, padx=(4, 4)
        )
        ttk.Button(row, text="Browse", command=self._browse_input).pack(side="left")

        # Output folder
        row = ttk.Frame(settings)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Output folder:").pack(side="left")
        self.output_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.output_var, state="readonly").pack(
            side="left", fill="x", expand=True, padx=(4, 4)
        )
        ttk.Button(row, text="Browse", command=self._browse_output).pack(side="left")

        # Suffix
        row = ttk.Frame(settings)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Filename suffix:").pack(side="left")
        self.suffix_var = tk.StringVar(value=DEFAULT_SUFFIX)
        ttk.Entry(row, textvariable=self.suffix_var, width=20).pack(
            side="left", padx=(4, 0)
        )

        # Threshold slider
        row = ttk.Frame(settings)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Threshold:").pack(side="left")
        self.threshold_var = tk.IntVar(value=WHITESPACE_THRESHOLD)
        self.threshold_slider = ttk.Scale(
            row,
            from_=180,
            to=255,
            variable=self.threshold_var,
            command=self._on_threshold_change,
        )
        self.threshold_slider.pack(side="left", fill="x", expand=True, padx=(4, 4))
        self.threshold_label = ttk.Label(row, text=str(WHITESPACE_THRESHOLD), width=4)
        self.threshold_label.pack(side="left")

        # ── Middle area: file list + preview (resizable pane) ───────
        middle = ttk.PanedWindow(self.root, orient="horizontal")
        middle.pack(fill="both", expand=True, **pad)

        # File list
        file_frame = ttk.LabelFrame(middle, text="PDF Files")

        self.file_listbox = tk.Listbox(file_frame, width=28, exportselection=False)
        file_scroll = ttk.Scrollbar(
            file_frame, orient="vertical", command=self.file_listbox.yview
        )
        self.file_listbox.configure(yscrollcommand=file_scroll.set)
        self.file_listbox.pack(side="left", fill="both", expand=True)
        file_scroll.pack(side="right", fill="y")
        self.file_listbox.bind("<<ListboxSelect>>", self._on_file_select)

        middle.add(file_frame, weight=0)

        # Preview
        preview_frame = ttk.LabelFrame(middle, text="Preview (Page 1)")
        middle.add(preview_frame, weight=1)

        self.preview_container = ttk.Frame(preview_frame)
        self.preview_container.pack(fill="both", expand=True, padx=4, pady=4)

        # Before label + canvas
        before_col = ttk.Frame(self.preview_container)
        before_col.pack(side="left", fill="both", expand=True, padx=(0, 4))
        ttk.Label(before_col, text="Before").pack()
        self.before_canvas = tk.Canvas(before_col, bg="#e0e0e0", highlightthickness=0)
        self.before_canvas.pack(fill="both", expand=True)
        self.before_size_label = ttk.Label(before_col, text="")
        self.before_size_label.pack()

        # After label + canvas
        after_col = ttk.Frame(self.preview_container)
        after_col.pack(side="left", fill="both", expand=True, padx=(4, 0))
        ttk.Label(after_col, text="After").pack()
        self.after_canvas = tk.Canvas(after_col, bg="#e0e0e0", highlightthickness=0)
        self.after_canvas.pack(fill="both", expand=True)
        self.after_size_label = ttk.Label(after_col, text="")
        self.after_size_label.pack()

        # ── Progress bar ────────────────────────────────────────────
        prog_frame = ttk.Frame(self.root)
        prog_frame.pack(fill="x", **pad)
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(
            prog_frame, variable=self.progress_var, maximum=100
        )
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.progress_label = ttk.Label(prog_frame, text="")
        self.progress_label.pack(side="left")

        # ── Log area ────────────────────────────────────────────────
        log_frame = ttk.LabelFrame(self.root, text="Log")
        log_frame.pack(fill="x", **pad)

        self.log_text = tk.Text(log_frame, height=6, state="disabled", wrap="word")
        log_scroll = ttk.Scrollbar(
            log_frame, orient="vertical", command=self.log_text.yview
        )
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

        # ── Buttons ─────────────────────────────────────────────────
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill="x", **pad)
        self.start_btn = ttk.Button(
            btn_frame, text="Start Processing", command=self._start_processing
        )
        self.start_btn.pack(side="right", padx=(4, 0))
        self.abort_btn = ttk.Button(
            btn_frame, text="Abort", command=self._abort_processing, state="disabled"
        )
        self.abort_btn.pack(side="right")

    # ── Folder browsing ─────────────────────────────────────────────

    def _browse_input(self) -> None:
        folder = filedialog.askdirectory(title="Select Input Folder")
        if not folder:
            return
        self.input_folder = pathlib.Path(folder)
        self.input_var.set(folder)
        self._populate_file_list()

        # Auto-set output folder to same as input if not yet set
        if not self.output_folder:
            self.output_folder = self.input_folder
            self.output_var.set(folder)

    def _browse_output(self) -> None:
        folder = filedialog.askdirectory(title="Select Output Folder")
        if not folder:
            return
        self.output_folder = pathlib.Path(folder)
        self.output_var.set(folder)

    def _populate_file_list(self) -> None:
        self.file_listbox.delete(0, "end")
        self.pdf_files = []
        if not self.input_folder:
            return
        suffix = self.suffix_var.get()
        all_pdfs = sorted(self.input_folder.glob("*.pdf"))
        for f in all_pdfs:
            if suffix and suffix in f.stem:
                continue
            self.pdf_files.append(f)
            self.file_listbox.insert("end", f.name)

    # ── Preview ─────────────────────────────────────────────────────

    def _on_file_select(self, _event: tk.Event) -> None:
        sel = self.file_listbox.curselection()
        if not sel:
            return
        self._update_preview(self.pdf_files[sel[0]])

    def _on_threshold_change(self, _value: str) -> None:
        val = int(float(_value))
        self.threshold_label.configure(text=str(val))
        # Debounce preview refresh
        if self._slider_after_id:
            self.root.after_cancel(self._slider_after_id)
        self._slider_after_id = self.root.after(
            SLIDER_DEBOUNCE_MS, self._debounced_preview
        )

    def _debounced_preview(self) -> None:
        self._slider_after_id = None
        sel = self.file_listbox.curselection()
        if not sel:
            return
        self._update_preview(self.pdf_files[sel[0]])

    def _update_preview(self, pdf_path: pathlib.Path) -> None:
        threshold = int(self.threshold_var.get())
        try:
            before_img, after_img, crop_rect = preview_page_crop(
                pdf_path, page_num=0, threshold=threshold
            )
        except Exception as exc:
            self._log(f"Preview error: {exc}")
            return

        # Fit images into canvas
        self._preview_refs.clear()
        self.root.update_idletasks()

        for canvas, img, size_label, label_prefix in [
            (self.before_canvas, before_img, self.before_size_label, "Original"),
            (self.after_canvas, after_img, self.after_size_label, "Cropped"),
        ]:
            cw = max(canvas.winfo_width(), 100)
            ch = max(canvas.winfo_height(), 100)
            iw, ih = img.size

            scale = min(cw / iw, ch / ih, 1.0)
            new_w = max(int(iw * scale), 1)
            new_h = max(int(ih * scale), 1)
            resized = img.resize((new_w, new_h), Image.LANCZOS)

            photo = ImageTk.PhotoImage(resized)
            self._preview_refs.append(photo)

            canvas.delete("all")
            canvas.create_image(cw // 2, ch // 2, image=photo)
            size_label.configure(text=f"{label_prefix}: {iw}x{ih} px")

    # ── Logging ─────────────────────────────────────────────────────

    def _log(self, msg: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg + "\n")
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > LOG_MAX_LINES:
            self.log_text.delete("1.0", f"{line_count - LOG_MAX_LINES}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ── Processing ──────────────────────────────────────────────────

    def _start_processing(self) -> None:
        if not self.input_folder or not self.output_folder:
            messagebox.showwarning("Missing folders", "Select both input and output folders.")
            return
        if not self.pdf_files:
            messagebox.showinfo("No files", "No PDF files found in input folder.")
            return

        self.abort_event.clear()
        self.start_btn.configure(state="disabled")
        self.abort_btn.configure(state="normal")
        self.progress_var.set(0)
        self.progress_label.configure(text="")
        self._log("--- Starting processing ---")

        self.worker_thread = threading.Thread(
            target=self._worker, daemon=True
        )
        self.worker_thread.start()
        self.root.after(QUEUE_POLL_MS, self._poll_queue)

    def _abort_processing(self) -> None:
        self.abort_event.set()
        self._log("Abort requested...")
        self.abort_btn.configure(state="disabled")

    def _worker(self) -> None:
        suffix = self.suffix_var.get()
        threshold = int(self.threshold_var.get())
        total = len(self.pdf_files)
        cropped = 0

        for i, pdf_path in enumerate(self.pdf_files):
            if self.abort_event.is_set():
                self.msg_queue.put(("log", "Aborted by user."))
                break

            output_name = f"{pdf_path.stem}{suffix}.pdf"
            output_path = self.output_folder / output_name

            if output_path.exists():
                self.msg_queue.put(("log", f"  Skipping (output exists): {output_name}"))
                self.msg_queue.put(("progress", (i + 1, total)))
                continue

            self.msg_queue.put(("log", f"Processing: {pdf_path.name}"))

            def log_cb(msg: str) -> None:
                self.msg_queue.put(("log", msg))

            result = process_pdf(
                pdf_path,
                output_path,
                render_dpi=RENDER_DPI,
                threshold=threshold,
                padding=PADDING_POINTS,
                log_callback=log_cb,
                abort_event=self.abort_event,
            )
            if result:
                cropped += 1

            self.msg_queue.put(("progress", (i + 1, total)))

        self.msg_queue.put(("done", cropped))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, data = self.msg_queue.get_nowait()
                if kind == "log":
                    self._log(data)
                elif kind == "progress":
                    current, total = data
                    pct = (current / total) * 100 if total else 0
                    self.progress_var.set(pct)
                    self.progress_label.configure(text=f"{current} / {total} files")
                elif kind == "done":
                    self._log(f"--- Done. Cropped {data} file(s). ---")
                    self.start_btn.configure(state="normal")
                    self.abort_btn.configure(state="disabled")
                    return
        except queue.Empty:
            pass

        # Keep polling while worker is alive
        if self.worker_thread and self.worker_thread.is_alive():
            self.root.after(QUEUE_POLL_MS, self._poll_queue)
        else:
            # Worker finished but we might have remaining messages
            self.start_btn.configure(state="normal")
            self.abort_btn.configure(state="disabled")

    # ── Window close ────────────────────────────────────────────────

    def _on_close(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            if not messagebox.askyesno(
                "Processing active",
                "Processing is still running. Abort and quit?",
            ):
                return
            self.abort_event.set()
        self.root.destroy()

    # ── Run ─────────────────────────────────────────────────────────

    def run(self) -> None:
        self.root.mainloop()
