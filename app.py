from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from tkinter import colorchooser, filedialog, messagebox
from typing import Callable, Iterable

import customtkinter as ctk
from PIL import Image, ImageOps

# Opsiyonel eklentiler: yüklüyse otomatik aktifleşir.
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:
    HEIF_AVAILABLE = False

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    DND_AVAILABLE = True
except ImportError:
    DND_AVAILABLE = False


# ==========================================
# 1. YAPILANDIRMA VE KALICI AYARLAR (CONFIG)
# ==========================================

CONFIG_PATH = Path.home() / ".pro_image_converter_config.json"
PAGE_SIZE = 40


@dataclass(slots=True)
class AppSettings:
    theme: str = "dark"
    target_format: str = "WEBP"
    quality: int = 85
    keep_metadata: bool = False
    bg_color: str = "#FFFFFF"
    max_width: str = ""
    max_height: str = ""
    overwrite: bool = False
    suffix: str = "_converted"
    preserve_structure: bool = False
    output_dir: str = str(Path.home() / "Downloads" / "converted_images")

    @classmethod
    def load(cls) -> "AppSettings":
        if not CONFIG_PATH.exists():
            return cls()
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            valid_keys = {k for k in cls.__dataclass_fields__}
            filtered = {k: v for k, v in raw.items() if k in valid_keys}
            return cls(**filtered)
        except Exception:
            return cls()

    def save(self) -> None:
        try:
            CONFIG_PATH.write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass


# ==========================================
# 2. DÖNÜŞÜM MOTORU (CORE)
# ==========================================

SUPPORTED_INPUTS: set[str] = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".ico", ".avif"
}
if HEIF_AVAILABLE:
    SUPPORTED_INPUTS.update({".heic", ".heif"})

FORMAT_MAP: dict[str, tuple[str, str]] = {
    "WEBP": ("WEBP", ".webp"),
    "JPG": ("JPEG", ".jpg"),
    "JPEG": ("JPEG", ".jpg"),
    "PNG": ("PNG", ".png"),
    "BMP": ("BMP", ".bmp"),
    "TIFF": ("TIFF", ".tiff"),
    "ICO": ("ICO", ".ico"),
}

ALPHA_FLATTEN_FORMATS: set[str] = {"JPG", "JPEG", "BMP"}


@dataclass(slots=True)
class ConvertOptions:
    target_format: str = "WEBP"
    quality: int = 85
    keep_metadata: bool = False
    bg_color: str = "#FFFFFF"
    max_width: int | None = None
    max_height: int | None = None
    overwrite: bool = False
    suffix: str = "_converted"
    preserve_structure: bool = False


@dataclass(slots=True)
class ConvertResult:
    source: Path
    output: Path | None
    ok: bool
    message: str
    input_bytes: int = 0
    output_bytes: int = 0
    cancelled: bool = False

    @property
    def saved_bytes(self) -> int:
        return self.input_bytes - self.output_bytes if self.ok else 0

    @property
    def saved_percent(self) -> float:
        if not self.ok or self.input_bytes <= 0:
            return 0.0
        return (self.saved_bytes / self.input_bytes) * 100.0


def format_bytes(size: int) -> str:
    units = ("B", "KB", "MB", "GB")
    value = float(size)
    for unit in units:
        if abs(value) < 1024.0 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.1f} GB"


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def _resolve_output_dir(src: Path, base_out: Path, base_root: Path | None, opts: ConvertOptions) -> Path:
    if opts.preserve_structure and base_root is not None:
        try:
            return base_out / src.parent.relative_to(base_root)
        except ValueError:
            pass
    return base_out


def _resolve_output_path(src: Path, out_dir: Path, opts: ConvertOptions) -> Path:
    fmt_upper = opts.target_format.upper()
    _, ext = FORMAT_MAP[fmt_upper]
    suffix = "" if opts.overwrite else opts.suffix
    stem = f"{src.stem}{suffix}"
    candidate = out_dir / f"{stem}{ext}"

    if not opts.overwrite and candidate.exists():
        counter = 1
        while (out_dir / f"{stem}_{counter}{ext}").exists():
            counter += 1
        candidate = out_dir / f"{stem}_{counter}{ext}"

    return candidate


def _flatten_alpha(img: Image.Image, bg_color: str) -> Image.Image:
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        background = Image.new("RGBA", rgba.size, bg_color)
        return Image.alpha_composite(background, rgba).convert("RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def convert_single(
    src: Path,
    out_dir: Path,
    opts: ConvertOptions,
    base_root: Path | None = None,
    cancel_event: threading.Event | None = None,
) -> ConvertResult:
    input_bytes = 0
    src = Path(src)

    if cancel_event and cancel_event.is_set():
        return ConvertResult(source=src, output=None, ok=False, message="İptal edildi", cancelled=True)

    try:
        target_dir = _resolve_output_dir(src, Path(out_dir), base_root, opts)
        target_dir.mkdir(parents=True, exist_ok=True)
        input_bytes = src.stat().st_size

        fmt_upper = opts.target_format.upper()
        if fmt_upper not in FORMAT_MAP:
            return ConvertResult(
                source=src,
                output=None,
                ok=False,
                message=f"Desteklenmeyen format: {fmt_upper}",
                input_bytes=input_bytes,
            )

        pil_format, _ = FORMAT_MAP[fmt_upper]
        dst = _resolve_output_path(src, target_dir, opts)
        quality = max(1, min(100, int(opts.quality)))

        with Image.open(src) as img:
            img = ImageOps.exif_transpose(img)

            exif_data = img.info.get("exif") if opts.keep_metadata else None
            icc_data = img.info.get("icc_profile") if opts.keep_metadata else None

            if opts.max_width or opts.max_height:
                target_w = opts.max_width or img.width
                target_h = opts.max_height or img.height
                img.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)

            save_kwargs: dict = {}

            if pil_format == "JPEG":
                img = _flatten_alpha(img, opts.bg_color)
                save_kwargs.update({"quality": quality, "optimize": True, "progressive": True})
                if exif_data:
                    save_kwargs["exif"] = exif_data

            elif pil_format == "WEBP":
                if img.mode == "P":
                    img = img.convert("RGBA")
                save_kwargs.update({"quality": quality, "method": 4})
                if exif_data:
                    save_kwargs["exif"] = exif_data

            elif pil_format == "PNG":
                compress_level = max(0, min(9, round((100 - quality) / 11)))
                save_kwargs.update({"optimize": True, "compress_level": compress_level})

            elif pil_format == "BMP":
                img = _flatten_alpha(img, opts.bg_color)

            elif pil_format == "TIFF":
                save_kwargs.update({"compression": "tiff_lzw"})

            elif pil_format == "ICO":
                img = img.convert("RGBA")
                max_side = min(256, max(img.width, img.height))
                sizes = [(s, s) for s in (16, 32, 48, 64, 128, 256) if s <= max_side]
                if not sizes:
                    sizes = [(img.width, img.height)]
                save_kwargs["sizes"] = sizes

            if icc_data and pil_format in ("JPEG", "PNG", "WEBP", "TIFF"):
                save_kwargs["icc_profile"] = icc_data

            img.save(dst, format=pil_format, **save_kwargs)

        output_bytes = dst.stat().st_size
        return ConvertResult(
            source=src,
            output=dst,
            ok=True,
            message="OK",
            input_bytes=input_bytes,
            output_bytes=output_bytes,
        )

    except Exception as exc:
        return ConvertResult(
            source=src,
            output=None,
            ok=False,
            message=str(exc),
            input_bytes=input_bytes,
        )


def convert_batch(
    items: Iterable[tuple[Path, Path | None]],
    out_dir: Path,
    opts: ConvertOptions,
    workers: int | None = None,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[int, int, ConvertResult], None] | None = None,
) -> list[ConvertResult]:
    item_list = list(items)
    total = len(item_list)
    results: list[ConvertResult] = []

    if total == 0:
        return results

    max_workers = workers or min(8, max(2, os.cpu_count() or 4))

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {
            pool.submit(convert_single, src, out_dir, opts, root, cancel_event): src
            for src, root in item_list
        }
        done_count = 0
        for future in as_completed(future_map):
            res = future.result()
            results.append(res)
            done_count += 1
            if on_progress:
                on_progress(done_count, total, res)

    return results


# ==========================================
# 3. MASAÜSTÜ ARAYÜZ (UI)
# ==========================================

BaseApp = (type("BaseApp", (ctk.CTk, TkinterDnD.DnDWrapper), {}) if DND_AVAILABLE else ctk.CTk)


class QueueItemWidget(ctk.CTkFrame):
    """Kuyruktaki her dosya için renkli durum rozetli modern satır bileşeni."""

    BADGE_COLORS = {
        "BEKLİYOR": ("#334155", "#e2e8f0"),
        "TAMAM": ("#166534", "#dcfce7"),
        "HATA": ("#991b1b", "#fee2e2"),
        "İPTAL": ("#92400e", "#fef3c7"),
    }

    def __init__(self, master, path: Path, state: str, detail: str, on_select: Callable[[Path], None]) -> None:
        super().__init__(master, corner_radius=8)
        self.path = path
        self.on_select = on_select

        self.grid_columnconfigure(1, weight=1)

        bg, fg = self.BADGE_COLORS.get(state, ("#334155", "#e2e8f0"))
        self.badge = ctk.CTkLabel(
            self,
            text=state,
            width=78,
            height=22,
            corner_radius=6,
            font=("Segoe UI", 10, "bold"),
            fg_color=bg,
            text_color=fg,
        )
        self.badge.grid(row=0, column=0, padx=(8, 10), pady=8)

        self.name_label = ctk.CTkLabel(
            self,
            text=path.name,
            anchor="w",
            font=("Segoe UI", 12, "bold"),
        )
        self.name_label.grid(row=0, column=1, sticky="ew", pady=(6, 0))

        self.detail_label = ctk.CTkLabel(
            self,
            text=detail,
            anchor="w",
            font=("Segoe UI", 10),
            text_color="gray65",
        )
        self.detail_label.grid(row=0, column=2, padx=(8, 10), pady=6)

        for widget in (self, self.badge, self.name_label, self.detail_label):
            widget.bind("<Button-1>", lambda _e: self.on_select(self.path))

    def set_selected(self, selected: bool) -> None:
        self.configure(border_width=2 if selected else 0, border_color="#3b82f6")

    def set_status(self, state: str, detail: str) -> None:
        bg, fg = self.BADGE_COLORS.get(state, ("#334155", "#e2e8f0"))
        self.badge.configure(text=state, fg_color=bg, text_color=fg)
        self.detail_label.configure(text=detail)


class ImageConverterApp(BaseApp):
    def __init__(self) -> None:
        super().__init__()
        if DND_AVAILABLE:
            self.TkdndVersion = TkinterDnD._require(self)

        self.settings = AppSettings.load()
        ctk.set_appearance_mode(self.settings.theme)
        ctk.set_default_color_theme("blue")

        self.title("Pro Görsel Format Dönüştürücü")
        self.geometry("1180x740")
        self.minsize(980, 620)

        self.files: list[Path] = []
        self._roots: dict[Path, Path | None] = {}
        self._states: dict[Path, tuple[str, str]] = {}
        self._results: dict[Path, ConvertResult] = {}
        self._visible_rows: dict[Path, QueueItemWidget] = {}
        self._selected_path: Path | None = None
        self._preview_ctk_image: ctk.CTkImage | None = None
        self._current_page: int = 0

        self.output_dir = Path(self.settings.output_dir)
        self.bg_color = self.settings.bg_color
        self._is_running = False
        self._cancel_event = threading.Event()

        self._build_ui()
        self._update_dynamic_controls()
        self.bind("<Delete>", lambda _e: self.remove_selected())
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2)
        self.grid_rowconfigure(1, weight=1)

        # --- 1. ÜST ARAÇ ÇUBUĞU ---
        toolbar = ctk.CTkFrame(self)
        toolbar.grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 6), sticky="ew")

        ctk.CTkButton(toolbar, text="+ Dosya", width=90, command=self.add_files).pack(
            side="left", padx=(10, 4), pady=8
        )
        ctk.CTkButton(toolbar, text="+ Klasör", width=90, command=self.add_folder).pack(
            side="left", padx=4, pady=8
        )
        ctk.CTkButton(
            toolbar, text="Seçiliyi Sil", width=92, fg_color="gray35", hover_color="gray45", command=self.remove_selected
        ).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(
            toolbar, text="Temizle", width=78, fg_color="gray35", hover_color="gray45", command=self.clear_files
        ).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(
            toolbar,
            text="Çıktıyı Aç",
            width=90,
            fg_color="gray35",
            hover_color="gray45",
            command=lambda: open_folder(self.output_dir),
        ).pack(side="left", padx=4, pady=8)

        theme_text = "Koyu Tema" if self.settings.theme == "light" else "Açık Tema"
        self.theme_btn = ctk.CTkButton(
            toolbar, text=theme_text, width=90, fg_color="gray35", hover_color="gray45", command=self.toggle_theme
        )
        self.theme_btn.pack(side="right", padx=(4, 10), pady=8)

        self.cancel_btn = ctk.CTkButton(
            toolbar,
            text="İptal Et",
            width=90,
            fg_color="#991b1b",
            hover_color="#b91c1c",
            state="disabled",
            command=self.cancel_conversion,
        )
        self.cancel_btn.pack(side="right", padx=4, pady=8)

        self.convert_btn = ctk.CTkButton(
            toolbar, text="Dönüştür", width=110, command=self.start_conversion
        )
        self.convert_btn.pack(side="right", padx=4, pady=8)

        # --- 2. SOL PANEL: SAYFALANMIŞ DOSYA KUYRUĞU ---
        queue_outer = ctk.CTkFrame(self)
        queue_outer.grid(row=1, column=0, padx=(12, 6), pady=6, sticky="nsew")
        queue_outer.grid_rowconfigure(1, weight=1)
        queue_outer.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(queue_outer, fg_color="transparent")
        header.grid(row=0, column=0, padx=12, pady=(10, 4), sticky="ew")
        title_txt = "Dosya Kuyruğu" + (" (Sürükle-Bırak Aktif)" if DND_AVAILABLE else "")
        ctk.CTkLabel(header, text=title_txt, font=("Segoe UI", 14, "bold")).pack(side="left")
        self.queue_count_label = ctk.CTkLabel(header, text="0 dosya", text_color="gray65")
        self.queue_count_label.pack(side="right")

        self.queue_scroll = ctk.CTkScrollableFrame(queue_outer)
        self.queue_scroll.grid(row=1, column=0, padx=10, pady=(0, 6), sticky="nsew")
        self.queue_scroll.grid_columnconfigure(0, weight=1)

        if DND_AVAILABLE:
            self.queue_scroll.drop_target_register(DND_FILES)
            self.queue_scroll.dnd_bind("<<Drop>>", self._on_drop_files)

        # Sayfalama Çubuğu
        pager = ctk.CTkFrame(queue_outer, fg_color="transparent")
        pager.grid(row=2, column=0, padx=10, pady=(0, 8), sticky="ew")
        self.prev_page_btn = ctk.CTkButton(pager, text="◀ Önceki", width=85, height=26, command=self._prev_page)
        self.prev_page_btn.pack(side="left")
        self.page_label = ctk.CTkLabel(pager, text="Sayfa 1 / 1", text_color="gray65")
        self.page_label.pack(side="left", expand=True)
        self.next_page_btn = ctk.CTkButton(pager, text="Sonraki ▶", width=85, height=26, command=self._next_page)
        self.next_page_btn.pack(side="right")

        # --- 3. SAĞ PANEL: ÖNİZLEME + AYARLAR ---
        right_panel = ctk.CTkScrollableFrame(self, label_text="Önizleme ve Ayarlar", label_font=("Segoe UI", 14, "bold"))
        right_panel.grid(row=1, column=1, padx=(6, 12), pady=6, sticky="nsew")
        right_panel.grid_columnconfigure(0, weight=1)

        # Önizleme Kartı
        preview_card = ctk.CTkFrame(right_panel, corner_radius=8)
        preview_card.grid(row=0, column=0, padx=10, pady=(6, 12), sticky="ew")
        preview_card.grid_columnconfigure(0, weight=1)

        self.preview_label = ctk.CTkLabel(
            preview_card,
            text="Önizleme için kuyruktan\nbir görsel seçin",
            height=130,
            text_color="gray65",
        )
        self.preview_label.grid(row=0, column=0, padx=10, pady=(10, 4))

        self.info_label = ctk.CTkLabel(
            preview_card,
            text="Çözünürlük: -  |  Mod: -  |  Boyut: -",
            font=("Segoe UI", 10),
            text_color="gray70",
        )
        self.info_label.grid(row=1, column=0, padx=10, pady=(0, 4))

        self.result_info_label = ctk.CTkLabel(
            preview_card,
            text="",
            font=("Segoe UI", 10, "bold"),
            text_color="#22c55e",
        )
        self.result_info_label.grid(row=2, column=0, padx=10, pady=(0, 8))

        # Format Seçimi
        ctk.CTkLabel(right_panel, text="Hedef Format").grid(row=1, column=0, padx=12, sticky="w")
        self.format_var = ctk.StringVar(value=self.settings.target_format)
        ctk.CTkOptionMenu(
            right_panel,
            values=["WEBP", "JPG", "PNG", "BMP", "TIFF", "ICO"],
            variable=self.format_var,
            command=lambda _v: self._update_dynamic_controls(),
        ).grid(row=2, column=0, padx=12, pady=(4, 10), sticky="ew")

        # Kalite / Sıkıştırma Slider
        q_row = ctk.CTkFrame(right_panel, fg_color="transparent")
        q_row.grid(row=3, column=0, padx=12, sticky="ew")
        self.quality_title = ctk.CTkLabel(q_row, text="Kalite (1–100)")
        self.quality_title.pack(side="left")
        self.quality_value_label = ctk.CTkLabel(q_row, text=str(self.settings.quality), font=("Segoe UI", 12, "bold"))
        self.quality_value_label.pack(side="right")

        self.quality_slider = ctk.CTkSlider(
            right_panel,
            from_=1,
            to=100,
            number_of_steps=99,
            command=lambda v: self.quality_value_label.configure(text=str(int(v))),
        )
        self.quality_slider.set(self.settings.quality)
        self.quality_slider.grid(row=4, column=0, padx=12, pady=(4, 12), sticky="ew")

        # Yeniden Boyutlandırma
        ctk.CTkLabel(right_panel, text="Maks. Boyut (opsiyonel, oran korunur)").grid(
            row=5, column=0, padx=12, sticky="w"
        )
        dim_row = ctk.CTkFrame(right_panel, fg_color="transparent")
        dim_row.grid(row=6, column=0, padx=12, pady=(4, 10), sticky="ew")
        dim_row.grid_columnconfigure((0, 1), weight=1)
        self.max_w_entry = ctk.CTkEntry(dim_row, placeholder_text="Genişlik (px)")
        if self.settings.max_width:
            self.max_w_entry.insert(0, self.settings.max_width)
        self.max_w_entry.grid(row=0, column=0, padx=(0, 4), sticky="ew")

        self.max_h_entry = ctk.CTkEntry(dim_row, placeholder_text="Yükseklik (px)")
        if self.settings.max_height:
            self.max_h_entry.insert(0, self.settings.max_height)
        self.max_h_entry.grid(row=0, column=1, padx=(4, 0), sticky="ew")

        # Sonek
        ctk.CTkLabel(right_panel, text="Dosya Adı Soneki (Suffix)").grid(row=7, column=0, padx=12, sticky="w")
        self.suffix_entry = ctk.CTkEntry(right_panel)
        self.suffix_entry.insert(0, self.settings.suffix)
        self.suffix_entry.grid(row=8, column=0, padx=12, pady=(4, 10), sticky="ew")

        # Arka Plan Rengi
        bg_row = ctk.CTkFrame(right_panel, fg_color="transparent")
        bg_row.grid(row=9, column=0, padx=12, pady=(4, 10), sticky="ew")
        self.bg_label = ctk.CTkLabel(bg_row, text="Alfa Dolgu Rengi (JPG/BMP)")
        self.bg_label.pack(side="left")
        self.bg_btn = ctk.CTkButton(
            bg_row,
            text=self.bg_color,
            width=90,
            fg_color=self.bg_color,
            text_color=self._contrast_text(self.bg_color),
            command=self.pick_bg_color,
        )
        self.bg_btn.pack(side="right")

        # Seçenek Kutuları
        self.keep_meta_var = ctk.BooleanVar(value=self.settings.keep_metadata)
        ctk.CTkCheckBox(right_panel, text="EXIF / ICC Metadata Koru", variable=self.keep_meta_var).grid(
            row=10, column=0, padx=12, pady=5, sticky="w"
        )

        self.overwrite_var = ctk.BooleanVar(value=self.settings.overwrite)
        ctk.CTkCheckBox(right_panel, text="Aynı İsimle Üzerine Yaz", variable=self.overwrite_var).grid(
            row=11, column=0, padx=12, pady=5, sticky="w"
        )

        self.preserve_struct_var = ctk.BooleanVar(value=self.settings.preserve_structure)
        ctk.CTkCheckBox(
            right_panel, text="Alt Klasör Yapısını Koru", variable=self.preserve_struct_var
        ).grid(row=12, column=0, padx=12, pady=5, sticky="w")

        # Çıktı Klasörü
        ctk.CTkButton(
            right_panel,
            text="Çıktı Klasörü Seç",
            fg_color="gray35",
            hover_color="gray45",
            command=self.pick_output_dir,
        ).grid(row=13, column=0, padx=12, pady=(12, 4), sticky="ew")

        self.out_label = ctk.CTkLabel(
            right_panel,
            text=str(self.output_dir),
            wraplength=320,
            justify="left",
            text_color="gray65",
        )
        self.out_label.grid(row=14, column=0, padx=12, pady=(0, 8), sticky="w")

        # --- 4. ALT DURUM ÇUBUĞU ---
        status = ctk.CTkFrame(self)
        status.grid(row=2, column=0, columnspan=2, padx=12, pady=(6, 12), sticky="ew")
        status.grid_columnconfigure(0, weight=1)

        self.progress = ctk.CTkProgressBar(status)
        self.progress.set(0)
        self.progress.grid(row=0, column=0, padx=12, pady=(10, 4), sticky="ew")

        heif_note = "HEIC/AVIF aktif" if HEIF_AVAILABLE else "HEIC için: pip install pillow-heif"
        self.status_text = ctk.CTkLabel(status, text=f"Hazır. • Ayarlar otomatik kaydedilir • {heif_note}")
        self.status_text.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="w")

    # --- YARDIMCI METOTLAR ---
    def _contrast_text(self, hex_color: str) -> str:
        try:
            r, g, b = int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)
            return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 160 else "#FFFFFF"
        except Exception:
            return "#000000"

    def _collect_settings(self) -> AppSettings:
        return AppSettings(
            theme=self.settings.theme,
            target_format=self.format_var.get(),
            quality=int(self.quality_slider.get()),
            keep_metadata=self.keep_meta_var.get(),
            bg_color=self.bg_color,
            max_width=self.max_w_entry.get().strip(),
            max_height=self.max_h_entry.get().strip(),
            overwrite=self.overwrite_var.get(),
            suffix=self.suffix_entry.get().strip() or "_converted",
            preserve_structure=self.preserve_struct_var.get(),
            output_dir=str(self.output_dir),
        )

    def _on_close(self) -> None:
        if self._is_running:
            self._cancel_event.set()
        self.settings = self._collect_settings()
        self.settings.save()
        self.destroy()

    def _update_dynamic_controls(self) -> None:
        fmt = self.format_var.get().upper()
        if fmt in ALPHA_FLATTEN_FORMATS:
            self.bg_btn.configure(state="normal")
            self.bg_label.configure(text_color=("gray10", "gray90"))
        else:
            self.bg_btn.configure(state="disabled")
            self.bg_label.configure(text_color="gray50")

        if fmt in ("JPG", "JPEG", "WEBP"):
            self.quality_title.configure(text="Kalite (1–100)")
            self.quality_slider.configure(state="normal")
            self.quality_value_label.configure(text=str(int(self.quality_slider.get())))
        elif fmt == "PNG":
            self.quality_title.configure(text="Sıkıştırma Seviyesi (Kayıpsız)")
            self.quality_slider.configure(state="normal")
            self.quality_value_label.configure(text=str(int(self.quality_slider.get())))
        else:
            self.quality_title.configure(text="Kalite (Bu formatta kullanılmaz)")
            self.quality_slider.configure(state="disabled")
            self.quality_value_label.configure(text="-")

    def toggle_theme(self) -> None:
        self.settings.theme = "light" if self.settings.theme == "dark" else "dark"
        ctk.set_appearance_mode(self.settings.theme)
        self.theme_btn.configure(text="Koyu Tema" if self.settings.theme == "light" else "Açık Tema")

    def pick_bg_color(self) -> None:
        _, hex_color = colorchooser.askcolor(color=self.bg_color, title="Arka Plan Rengi Seç")
        if hex_color:
            self.bg_color = hex_color.upper()
            self.bg_btn.configure(
                text=self.bg_color,
                fg_color=self.bg_color,
                text_color=self._contrast_text(self.bg_color),
            )

    # --- SAYFALAMA & KUYRUK ---
    def _total_pages(self) -> int:
        return max(1, (len(self.files) + PAGE_SIZE - 1) // PAGE_SIZE)

    def _render_page(self) -> None:
        for w in self._visible_rows.values():
            w.destroy()
        self._visible_rows.clear()

        total_pages = self._total_pages()
        self._current_page = max(0, min(self._current_page, total_pages - 1))

        start = self._current_page * PAGE_SIZE
        end = start + PAGE_SIZE
        page_files = self.files[start:end]

        for idx, path in enumerate(page_files):
            state, detail = self._states.get(path, ("BEKLİYOR", ""))
            widget = QueueItemWidget(self.queue_scroll, path, state, detail, on_select=self._select_item)
            widget.grid(row=idx, column=0, padx=4, pady=3, sticky="ew")
            if path == self._selected_path:
                widget.set_selected(True)
            self._visible_rows[path] = widget

        self.page_label.configure(text=f"Sayfa {self._current_page + 1} / {total_pages}")
        self.prev_page_btn.configure(state="normal" if self._current_page > 0 else "disabled")
        self.next_page_btn.configure(state="normal" if self._current_page < total_pages - 1 else "disabled")
        self.queue_count_label.configure(text=f"{len(self.files)} dosya")

    def _prev_page(self) -> None:
        if self._current_page > 0:
            self._current_page -= 1
            self._render_page()

    def _next_page(self) -> None:
        if self._current_page < self._total_pages() - 1:
            self._current_page += 1
            self._render_page()

    def _select_item(self, path: Path) -> None:
        if self._selected_path and self._selected_path in self._visible_rows:
            self._visible_rows[self._selected_path].set_selected(False)
        self._selected_path = path
        if path in self._visible_rows:
            self._visible_rows[path].set_selected(True)
        self._load_preview(path)

    def _load_preview(self, path: Path) -> None:
        try:
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img)
                w, h = img.size
                mode = img.mode
                thumb = img.copy()
                thumb.thumbnail((220, 125), Image.Resampling.LANCZOS)
                self._preview_ctk_image = ctk.CTkImage(
                    light_image=thumb, dark_image=thumb, size=thumb.size
                )
            self.preview_label.configure(image=self._preview_ctk_image, text="")
            self.info_label.configure(
                text=f"{w}×{h} px  |  Mod: {mode}  |  {format_bytes(path.stat().st_size)}"
            )
            res = self._results.get(path)
            if res and res.ok:
                self.result_info_label.configure(
                    text=f"Çıktı: {format_bytes(res.input_bytes)} -> {format_bytes(res.output_bytes)} ({res.saved_percent:+.1f}%)",
                    text_color="#22c55e",
                )
            elif res and not res.ok:
                self.result_info_label.configure(text=f"Hata: {res.message[:40]}", text_color="#ef4444")
            else:
                self.result_info_label.configure(text="")
        except Exception as exc:
            self.preview_label.configure(image=None, text=f"Önizleme açılamadı:\n{exc}")
            self.info_label.configure(text="Çözünürlük: -  |  Mod: -  |  Boyut: -")
            self.result_info_label.configure(text="")

    def _add_path(self, path: Path, base_root: Path | None = None) -> None:
        if path in self._states or not path.is_file():
            return
        if path.suffix.lower() not in SUPPORTED_INPUTS:
            return
        self.files.append(path)
        self._roots[path] = base_root
        size_str = format_bytes(path.stat().st_size)
        self._states[path] = ("BEKLİYOR", f"{path.suffix.upper().lstrip('.')} • {size_str}")

    def _on_drop_files(self, event) -> None:
        for item in self.tk.splitlist(event.data):
            p = Path(item)
            if p.is_dir():
                for child in sorted(p.rglob("*")):
                    self._add_path(child, base_root=p)
            else:
                self._add_path(p)
        self._render_page()

    def add_files(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in sorted(SUPPORTED_INPUTS))
        paths = filedialog.askopenfilenames(
            title="Görselleri Seç",
            filetypes=[("Desteklenen Görseller", patterns)],
        )
        for p in paths:
            self._add_path(Path(p))
        self._render_page()

    def add_folder(self) -> None:
        folder = filedialog.askdirectory(title="Klasör Seç")
        if not folder:
            return
        root = Path(folder)
        for path in sorted(root.rglob("*")):
            self._add_path(path, base_root=root)
        self._render_page()

    def remove_selected(self) -> None:
        if self._is_running or self._selected_path is None:
            return
        path = self._selected_path
        if path in self.files:
            self.files.remove(path)
        self._roots.pop(path, None)
        self._states.pop(path, None)
        self._results.pop(path, None)
        self._selected_path = None
        self.preview_label.configure(image=None, text="Önizleme için kuyruktan\nbir görsel seçin")
        self.info_label.configure(text="Çözünürlük: -  |  Mod: -  |  Boyut: -")
        self.result_info_label.configure(text="")
        self._render_page()

    def clear_files(self) -> None:
        if self._is_running:
            return
        self.files.clear()
        self._roots.clear()
        self._states.clear()
        self._results.clear()
        self._selected_path = None
        self._current_page = 0
        self.preview_label.configure(image=None, text="Önizleme için kuyruktan\nbir görsel seçin")
        self.info_label.configure(text="Çözünürlük: -  |  Mod: -  |  Boyut: -")
        self.result_info_label.configure(text="")
        self.progress.set(0)
        self._render_page()
        self.status_text.configure(text="Kuyruk temizlendi.")

    def pick_output_dir(self) -> None:
        folder = filedialog.askdirectory(title="Çıktı Klasörü Seç")
        if folder:
            self.output_dir = Path(folder)
            self.out_label.configure(text=str(self.output_dir))

    def _parse_int(self, raw: str) -> int | None:
        raw = raw.strip()
        return int(raw) if raw.isdigit() and int(raw) > 0 else None

    # --- DÖNÜŞTÜRME & İPTAL ---
    def cancel_conversion(self) -> None:
        if self._is_running:
            self._cancel_event.set()
            self.cancel_btn.configure(state="disabled")
            self.status_text.configure(text="İptal ediliyor...")

    def start_conversion(self) -> None:
        if self._is_running:
            return
        if not self.files:
            messagebox.showwarning("Uyarı", "Önce en az bir görsel ekleyin.")
            return

        self.settings = self._collect_settings()
        self.settings.save()

        opts = ConvertOptions(
            target_format=self.format_var.get(),
            quality=int(self.quality_slider.get()),
            keep_metadata=self.keep_meta_var.get(),
            bg_color=self.bg_color,
            max_width=self._parse_int(self.max_w_entry.get()),
            max_height=self._parse_int(self.max_h_entry.get()),
            overwrite=self.overwrite_var.get(),
            suffix=self.suffix_entry.get().strip() or "_converted",
            preserve_structure=self.preserve_struct_var.get(),
        )

        self._cancel_event.clear()
        self._is_running = True
        self.convert_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.progress.set(0)
        self.status_text.configure(text="Dönüştürme başlatıldı...")

        items = [(p, self._roots.get(p)) for p in self.files]

        def worker() -> None:
            def on_prog(done: int, total: int, res: ConvertResult) -> None:
                self.after(0, lambda r=res, d=done, t=total: self._update_progress(d, t, r))

            results = convert_batch(
                items,
                self.output_dir,
                opts,
                cancel_event=self._cancel_event,
                on_progress=on_prog,
            )
            self.after(0, lambda: self._finish(results))

        threading.Thread(target=worker, daemon=True).start()

    def _update_progress(self, done: int, total: int, res: ConvertResult) -> None:
        self.progress.set(done / total)
        self._results[res.source] = res

        if res.cancelled:
            state, detail = "İPTAL", "Durduruldu"
        elif res.ok:
            state, detail = "TAMAM", f"{res.saved_percent:+.1f}% • {format_bytes(res.output_bytes)}"
        else:
            state, detail = "HATA", res.message[:38]

        self._states[res.source] = (state, detail)
        row = self._visible_rows.get(res.source)
        if row is not None:
            row.set_status(state, detail)

        if self._selected_path == res.source:
            self._load_preview(res.source)

        self.status_text.configure(text=f"{done}/{total} işlendi — {res.source.name} ({state})")

    def _finish(self, results: list[ConvertResult]) -> None:
        self._is_running = False
        self.convert_btn.configure(state="normal")
        self.cancel_btn.configure(state="disabled")

        ok_results = [r for r in results if r.ok]
        err_results = [r for r in results if not r.ok and not r.cancelled]
        cancel_results = [r for r in results if r.cancelled]

        total_in = sum(r.input_bytes for r in ok_results)
        total_out = sum(r.output_bytes for r in ok_results)
        pct = ((total_in - total_out) / total_in * 100.0) if total_in > 0 else 0.0

        summary = (
            f"{len(ok_results)}/{len(results)} tamamlandı"
            f" ({len(err_results)} hata, {len(cancel_results)} iptal) • "
            f"{format_bytes(total_in)} -> {format_bytes(total_out)} ({pct:+.1f}%)"
        )
        self.status_text.configure(text=summary)

        if err_results:
            err_preview = "\n".join(f"- {r.source.name}: {r.message}" for r in err_results[:5])
            messagebox.showwarning(
                "İşlem Tamamlandı (Hatalar Var)",
                f"{summary}\n\nHatalar:\n{err_preview}\n\nÇıktı: {self.output_dir}",
            )
        else:
            messagebox.showinfo("İşlem Tamamlandı", f"{summary}\nÇıktı: {self.output_dir}")


if __name__ == "__main__":
    ImageConverterApp().mainloop()