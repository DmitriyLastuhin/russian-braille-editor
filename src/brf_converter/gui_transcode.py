"""Диалог перекодировки готовых брайлевских файлов.

Открывается из главного окна.  В отличие от основного потока, здесь файл уже
состоит из брайлевских клеток: конвертор ничего не переводит и не верстает,
а только меняет представление клеток и сохраняет разметку строк.
"""

from __future__ import annotations

from pathlib import Path

from .branding import APP_PATH_NAME
from .braille_transcode import (
    ENCODING_BRF,
    ENCODING_UNICODE,
    SOURCE_CHOICES,
    TARGET_CHOICES,
    BrailleTranscodeResult,
    expand_inputs,
    transcode_file,
)
from .models import ConversionError


_WILDCARD = (
    "Готовые файлы Брайля (*.brf;*.brl;*.brb;*.bru;*.txt)"
    "|*.brf;*.brl;*.brb;*.bru;*.txt"
    "|Все файлы (*.*)|*.*"
)


def show_transcode_dialog(parent, wx, *, out_dir: str | Path | None = None) -> None:
    """Показать модальный диалог перекодировки готового Брайля."""

    class TranscodeDialog(wx.Dialog):
        def __init__(self, owner, default_out: str | Path | None) -> None:
            super().__init__(
                owner,
                title="Перекодировать готовый Брайль",
                size=(920, 790),
            )
            self.SetMinSize((760, 620))
            self.files: list[Path] = []
            self.busy = False
            self._stop = False
            self._out_dir = (
                Path(default_out).expanduser()
                if default_out
                else Path.home() / "Documents" / APP_PATH_NAME
            )
            self._build()
            self.Bind(wx.EVT_BUTTON, lambda e: self._choose_files(), id=self.add_files_btn.GetId())
            self.Bind(wx.EVT_BUTTON, lambda e: self._choose_folder(), id=self.add_folder_btn.GetId())
            self.Bind(wx.EVT_BUTTON, lambda e: self._clear_files(), id=self.clear_btn.GetId())
            self.Bind(wx.EVT_BUTTON, lambda e: self._choose_output(), id=self.choose_output_btn.GetId())
            self.Bind(wx.EVT_BUTTON, lambda e: self._convert(), id=self.convert_btn.GetId())
            self.Bind(wx.EVT_BUTTON, lambda e: self.Close(), id=self.close_btn.GetId())
            self.Bind(wx.EVT_RADIOBOX, self._on_source_changed, id=self.source_radio.GetId())
            self.Bind(wx.EVT_CLOSE, self._on_close)
            self.Centre()
            self.add_files_btn.SetFocus()

        # ------------------------------------------------------------------ UI
        def _build(self) -> None:
            root = wx.BoxSizer(wx.VERTICAL)

            title = wx.StaticText(self, label="Перекодировать готовый Брайль")
            font = title.GetFont()
            font.SetPointSize(font.GetPointSize() + 3)
            font.SetWeight(wx.FONTWEIGHT_BOLD)
            title.SetFont(font)
            root.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            intro = wx.StaticText(
                self,
                label=(
                    "Этот режим для файлов, в которых уже записаны брайлевские клетки. "
                    "Текст не переводится и не верстается заново: сохраняются строки, "
                    "разрывы страниц, оглавление и другие знаки. Исходный файл не изменяется."
                ),
            )
            intro.Wrap(860)
            root.Add(intro, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.source_radio = wx.RadioBox(
                self,
                label="Кодировка исходного файла",
                choices=[label for _, label in SOURCE_CHOICES],
                majorDimension=1,
                style=wx.RA_SPECIFY_COLS,
                name="Кодировка исходного файла",
            )
            self.source_radio.SetSelection(0)
            self.source_radio.SetMinSize((-1, 72))
            root.Add(self.source_radio, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.target_radio = wx.RadioBox(
                self,
                label="Во что перекодировать",
                choices=[label for _, label in TARGET_CHOICES],
                majorDimension=1,
                style=wx.RA_SPECIFY_COLS,
                name="Выходная кодировка",
            )
            self.target_radio.SetSelection(0)
            self.target_radio.SetMinSize((-1, 72))
            root.Add(self.target_radio, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            buttons = wx.BoxSizer(wx.HORIZONTAL)
            self.add_files_btn = wx.Button(self, label="&Добавить файлы…")
            self.add_folder_btn = wx.Button(self, label="Добавить &папку…")
            self.clear_btn = wx.Button(self, label="О&чистить список")
            for button in (self.add_files_btn, self.add_folder_btn, self.clear_btn):
                button.SetMinSize((150, 34))
                buttons.Add(button, 0, wx.RIGHT, 8)
            root.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.file_list = wx.ListBox(
                self,
                style=wx.LB_SINGLE | wx.BORDER_SUNKEN,
                name="Файлы для перекодировки",
            )
            self.file_list.SetMinSize((-1, 110))
            root.Add(self.file_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.status_label = wx.StaticText(self, label="Файлы не выбраны.")
            root.Add(self.status_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            out_sizer = wx.BoxSizer(wx.HORIZONTAL)
            # Мнемоника должна быть уникальной: &папку, &результата, &кодировать…
            out_label = wx.StaticText(self, label="Папка &результата:")
            self.output_ctrl = wx.TextCtrl(
                self, value=str(self._out_dir), name="Папка результата"
            )
            self.choose_output_btn = wx.Button(self, label="В&ыбрать…")
            self.choose_output_btn.SetMinSize((110, 30))
            out_sizer.Add(out_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            out_sizer.Add(self.output_ctrl, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
            out_sizer.Add(self.choose_output_btn, 0, wx.ALIGN_CENTER_VERTICAL)
            root.Add(out_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            action_sizer = wx.BoxSizer(wx.HORIZONTAL)
            self.convert_btn = wx.Button(self, label="Пере&кодировать")
            self.convert_btn.SetMinSize((180, 38))
            self.close_btn = wx.Button(self, label="Закрыть", id=wx.ID_CANCEL)
            self.close_btn.SetMinSize((130, 38))
            action_sizer.Add(self.convert_btn, 0, wx.RIGHT, 8)
            action_sizer.Add(self.close_btn, 0)
            root.Add(action_sizer, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.gauge = wx.Gauge(self, range=100, style=wx.GA_HORIZONTAL)
            self.gauge.SetName("Ход перекодировки")
            self.gauge.SetValue(0)
            root.Add(self.gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            log_label = wx.StaticText(self, label="Журнал перекодировки")
            root.Add(log_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
            self.log_ctrl = wx.TextCtrl(
                self,
                style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP | wx.BORDER_SUNKEN,
                name="Журнал перекодировки",
            )
            self.log_ctrl.SetMinSize((-1, 110))
            root.Add(self.log_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.TOP, 12)
            self.log_ctrl.SetValue(
                "Готово к работе. Выберите кодировки, добавьте файлы и нажмите «Перекодировать».\n"
            )

            self.SetSizer(root)
            self._update_state()

        # ------------------------------------------------------------- helpers
        def _log(self, text: str) -> None:
            current = self.log_ctrl.GetValue()
            if current and not current.endswith("\n"):
                self.log_ctrl.AppendText("\n")
            self.log_ctrl.AppendText(text.rstrip() + "\n")

        def _set_status(self, text: str) -> None:
            self.status_label.SetLabel(text)
            self.status_label.GetParent().Layout()

        def _selected_source(self) -> str:
            return SOURCE_CHOICES[self.source_radio.GetSelection()][0]

        def _selected_target(self) -> str:
            return TARGET_CHOICES[self.target_radio.GetSelection()][0]

        def _on_source_changed(self, event) -> None:
            # Если исходная кодировка совпала с выходной, выбираем обычную
            # противоположную: BRF → Unicode, всё остальное → BRF.
            if self._selected_source() == self._selected_target():
                preferred = (
                    ENCODING_UNICODE
                    if self._selected_source() == ENCODING_BRF
                    else ENCODING_BRF
                )
                for index, (value, _) in enumerate(TARGET_CHOICES):
                    if value == preferred:
                        self.target_radio.SetSelection(index)
                        break
            if event is not None:
                event.Skip()

        def _update_state(self) -> None:
            self.convert_btn.Enable(bool(self.files) and not self.busy)
            self.clear_btn.Enable(bool(self.files) and not self.busy)

        def _set_busy(self, busy: bool) -> None:
            self.busy = busy
            for widget in (
                self.add_files_btn,
                self.add_folder_btn,
                self.clear_btn,
                self.choose_output_btn,
                self.output_ctrl,
                self.source_radio,
                self.target_radio,
                self.convert_btn,
            ):
                widget.Enable(not busy)
            self._update_state()
            self.close_btn.SetLabel("Остановить" if busy else "Закрыть")
            self.close_btn.Enable(True)

        def _refresh_list(self) -> None:
            self.file_list.Clear()
            for path in self.files:
                self.file_list.Append(str(path))
            self._set_status(f"Выбрано файлов: {len(self.files)}.")
            self._update_state()

        def _add_paths(self, raw_paths: list[Path]) -> None:
            skipped = 0
            added = 0
            candidates: list[Path] = []
            try:
                candidates = expand_inputs(raw_paths)
            except OSError as exc:
                wx.MessageBox(
                    f"Не удалось прочитать папку:\n{exc}",
                    "Ошибка чтения папки",
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                return
            for candidate in candidates:
                try:
                    resolved = candidate.expanduser().resolve()
                except OSError:
                    skipped += 1
                    continue
                if not resolved.is_file():
                    skipped += 1
                    continue
                if resolved in self.files:
                    skipped += 1
                    continue
                self.files.append(resolved)
                added += 1
            if added:
                self._refresh_list()
                self.file_list.SetFocus()
            message = f"Добавлено файлов: {added}."
            if skipped:
                message += f" Пропущено: {skipped}."
            self._log(message)
            self._set_status(f"Выбрано файлов: {len(self.files)}.")

        def _choose_files(self) -> None:
            if self.busy:
                return
            with wx.FileDialog(
                self,
                "Выберите готовые брайлевские файлы",
                wildcard=_WILDCARD,
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST | wx.FD_MULTIPLE,
            ) as dialog:
                if dialog.ShowModal() == wx.ID_OK:
                    self._add_paths([Path(path) for path in dialog.GetPaths()])

        def _choose_folder(self) -> None:
            if self.busy:
                return
            with wx.DirDialog(
                self,
                "Выберите папку с готовыми брайлевскими файлами",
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

        def _clear_files(self) -> None:
            if self.busy:
                return
            self.files.clear()
            self.file_list.Clear()
            self.gauge.SetValue(0)
            self._set_status("Файлы не выбраны.")
            self._log("Список файлов очищен.")
            self._update_state()
            self.add_files_btn.SetFocus()

        def _on_close(self, event) -> None:
            if self.busy:
                if self._stop:
                    return
                self._stop = True
                self.close_btn.SetLabel("Останавливаю…")
                self.close_btn.Disable()
                self._set_status("Запрошена остановка после текущего файла…")
                self._log("Запрошена остановка после текущего файла.")
                return
            self.EndModal(wx.ID_CANCEL)

        # ----------------------------------------------------------- convert
        def _convert(self) -> None:
            if self.busy:
                return
            if not self.files:
                wx.MessageBox(
                    "Сначала добавьте файлы.",
                    "Нет файлов",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                return
            source = self._selected_source()
            target = self._selected_target()
            if source == target:
                wx.MessageBox(
                    "Исходная и выходная кодировки совпадают. Выберите другую выходную "
                    "кодировку: например, для Braille Unicode — BRF для Braille eMotion.",
                    "Одинаковые кодировки",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                self.target_radio.SetFocus()
                return
            output_text = self.output_ctrl.GetValue().strip()
            if not output_text:
                wx.MessageBox(
                    "Укажите папку результата: поле «Папка результата» пустое.",
                    "Папка результата",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                self.output_ctrl.SetFocus()
                return
            try:
                self._out_dir = Path(output_text).expanduser().resolve()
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

            total = len(self.files)
            self.gauge.SetRange(total)
            self.gauge.SetValue(0)
            self._log(
                f"Начало перекодировки. Файлов: {total}; исходная кодировка: "
                f"{SOURCE_CHOICES[self.source_radio.GetSelection()][1]}; "
                f"выходная: {TARGET_CHOICES[self.target_radio.GetSelection()][1]}."
            )
            succeeded = 0
            failed = 0
            processed = 0
            self._stop = False
            self._set_busy(True)
            for index, path in enumerate(self.files, 1):
                if self._stop:
                    break
                self._set_status(f"Обработка: {index} из {total}.")
                try:
                    result = transcode_file(
                        path,
                        self._out_dir,
                        source=source,
                        target=target,
                    )
                except (ConversionError, OSError) as exc:
                    result = BrailleTranscodeResult(
                        input_path=path, ok=False, message=str(exc)
                    )
                except Exception as exc:
                    result = BrailleTranscodeResult(
                        input_path=path,
                        ok=False,
                        message=f"непредвиденная ошибка: {exc}",
                    )
                if result.ok:
                    succeeded += 1
                    self._log(f"[{index}/{total}] {path.name}: {result.message}")
                    for warning in result.warnings:
                        self._log(f"    предупреждение: {warning}")
                else:
                    failed += 1
                    self._log(f"[{index}/{total}] ОШИБКА: {path.name}: {result.message}")
                processed += 1
                self.gauge.SetValue(index)
                wx.YieldIfNeeded()

            self._set_busy(False)
            cancelled = processed < total
            if cancelled:
                summary = (
                    f"Остановлено. Успешно: {succeeded}; ошибок: {failed}; "
                    f"обработано: {succeeded + failed}."
                )
            else:
                summary = f"Готово: успешно {succeeded}, ошибок {failed}."
            self._log(summary)
            self._set_status(summary)
            wx.MessageBox(
                summary + "\n\nПодробности — в журнале перекодировки.",
                "Перекодировка остановлена" if cancelled else "Перекодировка завершена",
                wx.OK | (wx.ICON_INFORMATION if failed == 0 else wx.ICON_WARNING),
                self,
            )

    dialog = TranscodeDialog(parent, out_dir)
    dialog.ShowModal()
    dialog.Destroy()
