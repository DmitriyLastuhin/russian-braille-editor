from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from . import __version__
from .extractors.dispatch import SUPPORTED_EXTENSIONS, detect_format
from .models import ConversionOptions, ConversionResult
from .paths import app_icon_path, resource_root
from .pipeline import convert_many
from .preferences import load_settings, save_settings


def _make_wildcard() -> str:
    groups = [
        ("Все поддерживаемые документы", [
            ".docx", ".pdf", ".txt", ".epub", ".fb2", ".rtf", ".odt",
            ".html", ".htm", ".md", ".xlsx", ".pptx", ".doc", ".xls", ".ppt",
        ]),
        ("Word", [".docx", ".docm", ".doc", ".rtf"]),
        ("PDF", [".pdf"]),
        ("Электронные книги", [".epub", ".fb2"]),
        ("Текст и разметка", [".txt", ".md", ".html", ".htm", ".xhtml"]),
        ("OpenDocument", [".odt"]),
        ("Таблицы и презентации", [".xlsx", ".xlsm", ".xls", ".pptx", ".ppt"]),
    ]
    parts = []
    for title, exts in groups:
        pattern = ";".join("*" + ext for ext in exts)
        parts.append(f"{title} ({pattern})|{pattern}")
    parts.append("Все файлы (*.*)|*.*")
    return "|".join(parts)


def _folder_has_files(path: Path) -> bool:
    return path.is_dir() and any(path.iterdir())


def main(argv: list[str] | None = None) -> int:
    try:
        import wx
    except Exception as exc:  # pragma: no cover
        print("Не удалось загрузить wxPython:", exc, file=sys.stderr)
        return 1

    args = list(sys.argv[1:] if argv is None else argv)

    class ConverterFrame(wx.Frame):
        def __init__(self) -> None:
            super().__init__(
                None,
                title="BRF Converter — документы в Брайль",
                size=(1000, 900),
            )
            self.SetMinSize((760, 640))
            self.inputs: list[Path] = []
            self.busy = False
            self.cancel_event = threading.Event()
            self._done_indices: set[int] = set()
            self._out_dir = Path.home() / "Documents" / "BRF Converter"
            icon = app_icon_path()
            if icon.is_file():
                try:
                    self.SetIcon(wx.Icon(str(icon)))
                except Exception:
                    pass
            self._build()
            self._load_ui_settings()
            self._build_menu()
            self._bind()
            self._apply_idle_state()
            self.Centre()
            self.add_files_btn.SetFocus()
            if args:
                wx.CallAfter(self._add_paths, [Path(a) for a in args])

        # ------------------------------------------------------------------ UI
        def _build(self) -> None:
            panel = wx.Panel(self)
            root = wx.BoxSizer(wx.VERTICAL)

            title = wx.StaticText(panel, label="BRF Converter")
            font = title.GetFont()
            font.SetPointSize(font.GetPointSize() + 3)
            font.SetWeight(wx.FONTWEIGHT_BOLD)
            title.SetFont(font)
            root.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.intro = intro = wx.StaticText(
                panel,
                label=(
                    "Выберите один или несколько документов. Конвертор извлечёт текст, "
                    "очистит его и создаст стандартный файл BRF, обычный очищенный TXT "
                    "и TXT для встроенного переводчика eMotion. Исходные файлы не изменяются."
                ),
            )
            intro.Wrap(920)
            root.Add(intro, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            file_btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
            self.add_files_btn = wx.Button(panel, label="&Добавить файлы…")
            self.add_folder_btn = wx.Button(panel, label="Добавить &папку…")
            self.clear_btn = wx.Button(panel, label="О&чистить список")
            for button in (self.add_files_btn, self.add_folder_btn, self.clear_btn):
                button.SetMinSize((150, 34))
                file_btn_sizer.Add(button, 0, wx.RIGHT, 8)
            root.Add(file_btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.file_list = wx.ListCtrl(
                panel,
                style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
                name="Список файлов",
            )
            self.file_list.InsertColumn(0, "Файл", width=560)
            self.file_list.InsertColumn(1, "Состояние", width=300)
            self.file_list.SetMinSize((-1, 150))
            root.Add(self.file_list, 2, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            out_sizer = wx.BoxSizer(wx.HORIZONTAL)
            out_label = wx.StaticText(panel, label="&Папка результата:")
            self.output_ctrl = wx.TextCtrl(
                panel, value=str(self._out_dir), name="Папка результата"
            )
            self.choose_output_btn = wx.Button(panel, label="В&ыбрать…")
            self.choose_output_btn.SetMinSize((110, 30))
            out_sizer.Add(out_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            out_sizer.Add(self.output_ctrl, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            out_sizer.Add(self.choose_output_btn, 0, wx.ALIGN_CENTER_VERTICAL)
            root.Add(out_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            params_box = wx.StaticBoxSizer(wx.VERTICAL, panel, "Параметры")
            params_parent = params_box.GetStaticBox()
            grid = wx.FlexGridSizer(cols=2, vgap=7, hgap=10)
            grid.AddGrowableCol(1, 1)

            grid.Add(wx.StaticText(params_parent, label="Ширина строки, ячеек:"), 0, wx.ALIGN_CENTER_VERTICAL)
            self.width_spin = wx.SpinCtrl(params_parent, min=10, max=80, initial=40, name="Ширина строки")
            grid.Add(self.width_spin, 0, wx.ALIGN_CENTER_VERTICAL)

            grid.Add(wx.StaticText(params_parent, label="Абзацный отступ, ячеек:"), 0, wx.ALIGN_CENTER_VERTICAL)
            self.indent_spin = wx.SpinCtrl(params_parent, min=0, max=12, initial=1, name="Абзацный отступ")
            grid.Add(self.indent_spin, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(wx.StaticText(params_parent, label="Строк на странице:"), 0, wx.ALIGN_CENTER_VERTICAL)
            self.page_lines_spin = wx.SpinCtrl(params_parent, min=3, max=200, initial=26, name="Строк на странице")
            grid.Add(self.page_lines_spin, 0, wx.ALIGN_CENTER_VERTICAL)

            params_box.Add(grid, 0, wx.EXPAND | wx.ALL, 8)
            self.caps_radio = wx.RadioBox(
                params_parent,
                label="Заглавные буквы",
                choices=[
                    "Обычный русский литературный Брайль — без дополнительных признаков",
                    "С признаками заглавных букв",
                ],
                majorDimension=1,
                style=wx.RA_SPECIFY_COLS,
                name="Режим заглавных букв",
            )
            self.caps_radio.SetSelection(0)
            params_box.Add(self.caps_radio, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

            self.separators_check = wx.CheckBox(
                params_parent, label="Отделять &заголовки строкой из дефисов"
            )
            self.separators_check.SetValue(True)
            self.all_separators_check = wx.CheckBox(
                params_parent, label="Разделять &все уровни заголовков, а не только верхний"
            )
            self.all_separators_check.SetValue(False)
            self.footnotes_check = wx.CheckBox(
                params_parent, label="Сохранять &сноски и примечания"
            )
            self.footnotes_check.SetValue(True)
            self.hyphenation_check = wx.CheckBox(
                params_parent, label="&Переносить длинные слова по слогам"
            )
            self.hyphenation_check.SetValue(True)
            self.emphasis_check = wx.CheckBox(
                params_parent, label="Сохранять пометки &курсива и жирного"
            )
            self.emphasis_check.SetValue(True)
            self.inline_footnotes_check = wx.CheckBox(
                params_parent, label="Сноски прямо в &тексте"
            )
            self.inline_footnotes_check.SetValue(True)
            self.toc_check = wx.CheckBox(
                params_parent, label="Добавлять &оглавление"
            )
            self.toc_check.SetValue(True)
            self.page_numbers_check = wx.CheckBox(
                params_parent, label="&Нумеровать страницы"
            )
            self.page_numbers_check.SetValue(True)
            self.clean_text_check = wx.CheckBox(
                params_parent, label="Сохранять очищенный &текст TXT"
            )
            self.clean_text_check.SetValue(True)
            self.emotion_text_check = wx.CheckBox(
                params_parent, label="Готовить TXT для встроенного переводчика &eMotion"
            )
            self.emotion_text_check.SetValue(True)
            self.overwrite_check = wx.CheckBox(
                params_parent, label="&Разрешить перезапись готовых файлов"
            )
            self.overwrite_check.SetValue(False)
            for check in (
                self.separators_check,
                self.all_separators_check,
                self.footnotes_check,
                self.hyphenation_check,
                self.emphasis_check,
                self.inline_footnotes_check,
                self.toc_check,
                self.page_numbers_check,
                self.clean_text_check,
                self.emotion_text_check,
                self.overwrite_check,
            ):
                params_box.Add(check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
            root.Add(params_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            action_sizer = wx.BoxSizer(wx.HORIZONTAL)
            self.convert_btn = wx.Button(panel, label="&Преобразовать")
            self.convert_btn.SetMinSize((170, 38))
            self.cancel_btn = wx.Button(panel, label="О&становить")
            self.cancel_btn.SetMinSize((130, 38))
            self.open_folder_btn = wx.Button(panel, label="&Открыть папку с результатами")
            self.open_folder_btn.SetMinSize((240, 38))
            action_sizer.Add(self.convert_btn, 0, wx.RIGHT, 8)
            action_sizer.Add(self.cancel_btn, 0, wx.RIGHT, 8)
            action_sizer.Add(self.open_folder_btn, 0)
            root.Add(action_sizer, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.status_label = wx.StaticText(panel, label="Файлы не выбраны.")
            root.Add(self.status_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
            self.gauge = wx.Gauge(panel, range=100, style=wx.GA_HORIZONTAL)
            self.gauge.SetValue(0)
            root.Add(self.gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            log_label = wx.StaticText(panel, label="Сообщения")
            root.Add(log_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
            self.log_ctrl = wx.TextCtrl(
                panel,
                style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP | wx.BORDER_SUNKEN,
                name="Журнал сообщений",
            )
            self.log_ctrl.SetMinSize((-1, 110))
            root.Add(self.log_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.TOP, 12)
            self.log_ctrl.SetValue(
                "Готово к работе. Нажмите «Добавить файлы» или «Добавить папку».\n"
            )

            panel.SetSizer(root)
            self.panel = panel

        def _load_ui_settings(self) -> None:
            data = load_settings()
            if not data:
                return
            for widget, key, low, high in (
                (self.width_spin, "width", 10, 80),
                (self.indent_spin, "indent", 0, 12),
                (self.page_lines_spin, "lines_per_page", 3, 200),
            ):
                try:
                    value = max(low, min(high, int(data.get(key))))
                except (TypeError, ValueError):
                    continue
                widget.SetValue(value)
            for key, widget in (
                ("heading_separators", self.separators_check),
                ("all_heading_separators", self.all_separators_check),
                ("include_footnotes", self.footnotes_check),
                ("hyphenate", self.hyphenation_check),
                ("emphasis", self.emphasis_check),
                ("inline_footnotes", self.inline_footnotes_check),
                ("table_of_contents", self.toc_check),
                ("page_numbers", self.page_numbers_check),
                ("output_clean_text", self.clean_text_check),
                ("output_emotion_text", self.emotion_text_check),
                ("overwrite", self.overwrite_check),
            ):
                if key in data:
                    widget.SetValue(bool(data[key]))
            if "capital_mode" in data:
                self.caps_radio.SetSelection(1 if data["capital_mode"] == "detailed" else 0)
            output_dir = data.get("output_dir")
            if isinstance(output_dir, str) and output_dir.strip():
                try:
                    self._out_dir = Path(output_dir).expanduser()
                    self.output_ctrl.SetValue(str(self._out_dir))
                except (OSError, ValueError):
                    pass

        def _save_ui_settings(self) -> None:
            data = {
                "width": self.width_spin.GetValue(),
                "indent": self.indent_spin.GetValue(),
                "lines_per_page": self.page_lines_spin.GetValue(),
                "capital_mode": "detailed" if self.caps_radio.GetSelection() == 1 else "literary",
                "heading_separators": self.separators_check.GetValue(),
                "all_heading_separators": self.all_separators_check.GetValue(),
                "include_footnotes": self.footnotes_check.GetValue(),
                "hyphenate": self.hyphenation_check.GetValue(),
                "emphasis": self.emphasis_check.GetValue(),
                "inline_footnotes": self.inline_footnotes_check.GetValue(),
                "table_of_contents": self.toc_check.GetValue(),
                "page_numbers": self.page_numbers_check.GetValue(),
                "output_clean_text": self.clean_text_check.GetValue(),
                "output_emotion_text": self.emotion_text_check.GetValue(),
                "overwrite": self.overwrite_check.GetValue(),
                "output_dir": self.output_ctrl.GetValue().strip(),
            }
            try:
                save_settings(data)
            except OSError:
                pass

        def _build_menu(self) -> None:
            menu_bar = wx.MenuBar()
            file_menu = wx.Menu()
            self.id_add_files = wx.NewIdRef()
            self.id_add_folder = wx.NewIdRef()
            self.id_exit = wx.NewIdRef()
            self.id_help = wx.NewIdRef()
            self.id_about = wx.NewIdRef()
            file_menu.Append(self.id_add_files, "Добавить файлы…\tCtrl+O")
            file_menu.Append(self.id_add_folder, "Добавить папку…\tCtrl+Shift+O")
            file_menu.AppendSeparator()
            file_menu.Append(self.id_exit, "Выход")
            help_menu = wx.Menu()
            help_menu.Append(self.id_help, "Руководство пользователя")
            help_menu.Append(self.id_about, "О программе")
            menu_bar.Append(file_menu, "&Файл")
            menu_bar.Append(help_menu, "&Справка")
            self.SetMenuBar(menu_bar)
            try:
                entries = [
                    wx.AcceleratorEntry(wx.ACCEL_CTRL, ord("O"), self.id_add_files),
                    wx.AcceleratorEntry(wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("O"), self.id_add_folder),
                ]
                self.SetAcceleratorTable(wx.AcceleratorTable(entries))
            except Exception:
                pass
            self.Bind(wx.EVT_MENU, lambda e: self._choose_files(), id=self.id_add_files)
            self.Bind(wx.EVT_MENU, lambda e: self._choose_folder(), id=self.id_add_folder)
            self.Bind(wx.EVT_MENU, lambda e: self.Close(), id=self.id_exit)
            self.Bind(wx.EVT_MENU, lambda e: self._open_help(), id=self.id_help)
            self.Bind(wx.EVT_MENU, lambda e: self._about(), id=self.id_about)

        def _bind(self) -> None:
            self.add_files_btn.Bind(wx.EVT_BUTTON, lambda e: self._choose_files())
            self.add_folder_btn.Bind(wx.EVT_BUTTON, lambda e: self._choose_folder())
            self.clear_btn.Bind(wx.EVT_BUTTON, lambda e: self._clear_files())
            self.choose_output_btn.Bind(wx.EVT_BUTTON, lambda e: self._choose_output())
            self.convert_btn.Bind(wx.EVT_BUTTON, lambda e: self._convert())
            self.cancel_btn.Bind(wx.EVT_BUTTON, lambda e: self._cancel())
            self.open_folder_btn.Bind(wx.EVT_BUTTON, lambda e: self._open_folder())
            self.separators_check.Bind(wx.EVT_CHECKBOX, self._on_separator_toggle)
            self.Bind(wx.EVT_CLOSE, self._on_close)
            self.Bind(wx.EVT_SIZE, self._on_resize)

        # ------------------------------------------------------------- helpers
        def _log(self, text: str) -> None:
            if self.log_ctrl.GetValue() and not self.log_ctrl.GetValue().endswith("\n"):
                self.log_ctrl.AppendText("\n")
            self.log_ctrl.AppendText(text.rstrip() + "\n")

        def _set_status(self, text: str) -> None:
            self.status_label.SetLabel(text)
            self.status_label.GetParent().Layout()

        def _apply_idle_state(self) -> None:
            self.convert_btn.Enable(bool(self.inputs) and not self.busy)
            self.cancel_btn.Enable(self.busy)
            self.open_folder_btn.Enable(self._out_dir.is_dir() and not self.busy)
            for widget in (
                self.add_files_btn, self.add_folder_btn, self.clear_btn,
                self.choose_output_btn, self.output_ctrl, self.width_spin,
                self.indent_spin, self.caps_radio, self.separators_check,
                self.all_separators_check, self.footnotes_check, self.hyphenation_check,
                self.emphasis_check, self.inline_footnotes_check, self.toc_check,
                self.page_numbers_check, self.page_lines_spin, self.clean_text_check,
                self.emotion_text_check,
                self.overwrite_check,
            ):
                widget.Enable(not self.busy)
            self.all_separators_check.Enable(
                not self.busy and self.separators_check.GetValue()
            )

        def _add_paths(self, paths: list[Path]) -> None:
            if self.busy:
                return
            added = 0
            skipped = 0
            for raw in paths:
                try:
                    path = Path(raw).expanduser().resolve()
                except OSError:
                    skipped += 1
                    continue
                candidates: list[Path]
                if path.is_dir():
                    candidates = sorted(p for p in path.rglob("*") if p.is_file())
                elif path.is_file():
                    candidates = [path]
                else:
                    skipped += 1
                    continue
                for candidate in candidates:
                    if candidate in self.inputs:
                        continue
                    if candidate.suffix.lower() not in SUPPORTED_EXTENSIONS:
                        try:
                            detect_format(candidate)
                        except Exception:
                            skipped += 1
                            continue
                    self.inputs.append(candidate)
                    row = self.file_list.InsertItem(self.file_list.GetItemCount(), str(candidate))
                    self.file_list.SetItem(row, 1, "ожидает")
                    added += 1
            self._log(
                f"Добавлено файлов: {added}."
                + (f" Пропущено: {skipped}." if skipped else "")
            )
            self._set_status(f"Выбрано файлов: {len(self.inputs)}.")
            self._apply_idle_state()

        def _clear_files(self) -> None:
            if self.busy:
                return
            self.inputs.clear()
            self.file_list.DeleteAllItems()
            self._set_status("Файлы не выбраны.")
            self.gauge.SetValue(0)
            self._log("Список файлов очищен.")
            self._apply_idle_state()
            self.add_files_btn.SetFocus()

        def _choose_files(self) -> None:
            if self.busy:
                return
            with wx.FileDialog(
                self,
                "Выберите документы",
                wildcard=_make_wildcard(),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE,
            ) as dialog:
                if dialog.ShowModal() == wx.ID_OK:
                    self._add_paths([Path(p) for p in dialog.GetPaths()])

        def _choose_folder(self) -> None:
            if self.busy:
                return
            with wx.DirDialog(
                self,
                "Выберите папку с документами",
                style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
            ) as dialog:
                if dialog.ShowModal() == wx.ID_OK:
                    self._add_paths([Path(dialog.GetPath())])

        def _choose_output(self) -> None:
            if self.busy:
                return
            with wx.DirDialog(
                self,
                "Выберите папку для результатов",
                defaultPath=str(self._out_dir),
                style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
            ) as dialog:
                if dialog.ShowModal() == wx.ID_OK:
                    self._out_dir = Path(dialog.GetPath())
                    self.output_ctrl.SetValue(str(self._out_dir))
                    self._apply_idle_state()

        def _on_separator_toggle(self, event) -> None:
            self.all_separators_check.Enable(
                not self.busy and self.separators_check.GetValue()
            )

        def _on_resize(self, event) -> None:
            if event is not None:
                event.Skip()
            try:
                width = self.file_list.GetClientSize().GetWidth()
                if width > 300:
                    self.file_list.SetColumnWidth(0, max(240, int(width * 0.63)))
                    self.file_list.SetColumnWidth(1, max(140, width - int(width * 0.63) - 8))
                panel_width = self.panel.GetClientSize().GetWidth()
                if panel_width > 200:
                    self.intro.Wrap(panel_width - 24)
            except Exception:
                pass

        def _open_folder(self) -> None:
            try:
                self._out_dir.mkdir(parents=True, exist_ok=True)
                os.startfile(str(self._out_dir))
            except Exception as exc:
                wx.MessageBox(
                    f"Не удалось открыть папку:\n{self._out_dir}\n{exc}",
                    "Ошибка",
                    wx.OK | wx.ICON_ERROR,
                    self,
                )

        def _open_help(self) -> None:
            candidates = [resource_root() / "README.md"]
            if not getattr(sys, "frozen", False):
                candidates.append(Path(__file__).resolve().parents[2] / "README.md")
            for candidate in candidates:
                if candidate.is_file():
                    try:
                        os.startfile(str(candidate))
                        return
                    except OSError:
                        pass
            wx.MessageBox(
                "Руководство пользователя README.md находится рядом с программой.",
                "Руководство",
                wx.OK | wx.ICON_INFORMATION,
                self,
            )

        def _about(self) -> None:
            wx.MessageBox(
                f"BRF Converter\nВерсия {__version__}\n\n"
                "Русский литературный Брайль, стандартный BRF для тактильных дисплеев, "
                "очистка текста и пакетная обработка.",
                "О программе",
                wx.OK | wx.ICON_INFORMATION,
                self,
            )

        # ---------------------------------------------------------- conversion
        def _collect_options(self) -> ConversionOptions:
            return ConversionOptions(
                width=self.width_spin.GetValue(),
                capital_mode="detailed" if self.caps_radio.GetSelection() == 1 else "literary",
                paragraph_indent=self.indent_spin.GetValue(),
                heading_separators=self.separators_check.GetValue(),
                top_level_only_separators=not self.all_separators_check.GetValue(),
                output_clean_text=self.clean_text_check.GetValue(),
                output_emotion_text=self.emotion_text_check.GetValue(),
                include_footnotes=self.footnotes_check.GetValue(),
                hyphenate=self.hyphenation_check.GetValue(),
                emphasis=self.emphasis_check.GetValue(),
                inline_footnotes=self.inline_footnotes_check.GetValue(),
                table_of_contents=self.toc_check.GetValue(),
                page_numbers=self.page_numbers_check.GetValue(),
                lines_per_page=self.page_lines_spin.GetValue(),
                overwrite=self.overwrite_check.GetValue(),
            )

        def _convert(self) -> None:
            if self.busy:
                return
            if not self.inputs:
                wx.MessageBox(
                    "Сначала добавьте файлы или папку с документами.",
                    "Нет файлов",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                return
            try:
                self._out_dir = Path(self.output_ctrl.GetValue().strip()).expanduser().resolve()
                self._out_dir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                wx.MessageBox(
                    f"Не удалось создать папку результата:\n{self.output_ctrl.GetValue()}\n{exc}",
                    "Ошибка папки",
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                return
            self.output_ctrl.SetValue(str(self._out_dir))
            options = self._collect_options()
            self.cancel_event.clear()
            self.busy = True
            self._done_indices = set()
            for row in range(self.file_list.GetItemCount()):
                self.file_list.SetItem(row, 1, "в очереди")
            self.gauge.SetRange(len(self.inputs))
            self.gauge.SetValue(0)
            self._set_status(f"Обработка: 0 из {len(self.inputs)}.")
            self._log(
                f"Начало преобразования. Файлов: {len(self.inputs)}; "
                f"папка результата: {self._out_dir}"
            )
            self._apply_idle_state()
            inputs = list(self.inputs)
            threading.Thread(
                target=self._worker, args=(inputs, self._out_dir, options), daemon=True
            ).start()

        def _worker(self, inputs, out_dir, options) -> None:
            try:
                results = convert_many(
                    inputs,
                    out_dir,
                    options=options,
                    cancel_event=self.cancel_event,
                    progress=lambda i, n, r: wx.CallAfter(self._on_result, i, n, r),
                )
                wx.CallAfter(self._finish, results)
            except Exception as exc:  # unexpected bug; still report instead of freezing
                wx.CallAfter(self._fatal, str(exc))

        def _on_result(self, index: int, total: int, result: ConversionResult) -> None:
            row = index - 1
            if 0 <= row < self.file_list.GetItemCount():
                self._done_indices.add(row)
                if result.ok:
                    status = "готово"
                    if result.warnings:
                        status += f", предупреждений: {len(result.warnings)}"
                else:
                    status = "ошибка"
                self.file_list.SetItem(row, 1, status)
            if result.ok:
                self._log(f"[{index}/{total}] {result.input_path.name}: {result.message}")
                if result.brf_path:
                    self._log(f"    BRF: {result.brf_path}")
                if result.text_path:
                    self._log(f"    TXT: {result.text_path}")
                if result.emotion_path:
                    self._log(f"    TXT для eMotion: {result.emotion_path}")
            else:
                self._log(f"[{index}/{total}] ОШИБКА: {result.input_path.name}: {result.message}")
            for warning in result.warnings:
                self._log("    предупреждение: " + warning)
            self.gauge.SetValue(index)
            self._set_status(f"Обработано {index} из {total}.")

        def _finish(self, results: list[ConversionResult]) -> None:
            self.busy = False
            cancelled = self.cancel_event.is_set()
            for row in range(self.file_list.GetItemCount()):
                if row not in self._done_indices:
                    self.file_list.SetItem(row, 1, "отменено")
            succeeded = sum(1 for result in results if result.ok)
            failed = sum(1 for result in results if not result.ok)
            processed = len(results)
            if cancelled:
                self._log("Обработка остановлена пользователем.")
                summary = f"Остановлено. Успешно: {succeeded}; ошибок: {failed}; обработано: {processed}."
            else:
                summary = f"Готово: успешно {succeeded}, ошибок {failed}."
                self._log(summary)
            self._set_status(summary)
            if not cancelled and processed:
                self.gauge.SetValue(self.gauge.GetRange())
            self._apply_idle_state()
            self._save_ui_settings()
            if processed:
                wx.MessageBox(
                    summary + "\n\nПодробности — в журнале сообщений.",
                    "Преобразование завершено" if not cancelled else "Обработка остановлена",
                    wx.OK | (wx.ICON_INFORMATION if failed == 0 else wx.ICON_WARNING),
                    self,
                )

        def _fatal(self, message: str) -> None:
            self.busy = False
            self._log("НЕПРЕДВИДЕННАЯ ОШИБКА: " + message)
            self._set_status("Произошла непредвиденная ошибка.")
            self._apply_idle_state()
            wx.MessageBox(message, "Ошибка преобразования", wx.OK | wx.ICON_ERROR, self)

        def _cancel(self) -> None:
            if not self.busy:
                return
            self.cancel_event.set()
            self.cancel_btn.Enable(False)
            self._set_status("Запрошена остановка после текущего файла…")
            self._log("Запрошена остановка после текущего файла.")

        def _on_close(self, event) -> None:
            if self.busy:
                answer = wx.MessageBox(
                    "Идёт преобразование. Остановить его и закрыть программу?",
                    "Подтверждение выхода",
                    wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                    self,
                )
                if answer != wx.YES:
                    return
                self.cancel_event.set()
            self._save_ui_settings()
            self.Destroy()

    class ConverterApp(wx.App):
        def OnInit(self) -> bool:
            self.SetAppName("BRF Converter")
            self.SetAppDisplayName("BRF Converter")
            self.frame = ConverterFrame()
            self.SetTopWindow(self.frame)
            self.frame.Show()
            return True

    app = ConverterApp(False)
    app.MainLoop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
