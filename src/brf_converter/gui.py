from __future__ import annotations

import os
import re
import sys
import threading
from difflib import SequenceMatcher
from pathlib import Path

from . import __version__
from .autofix import auto_fix_blocks
from .branding import (
    APP_NAME,
    APP_NAME_EN,
    APP_PATH_NAME,
    APP_TAGLINE,
    APP_TAGLINE_EN,
    APP_TITLE,
)
from .drafts import load_draft, remove_draft, save_draft
from .extractors.dispatch import SUPPORTED_EXTENSIONS, detect_format
from .folder_layout import output_subdir, unique_folder_label
from .models import (
    BRAILLE_BRF,
    BRAILLE_RUSSIAN_BRL,
    Block,
    ConversionError,
    ConversionOptions,
    ConversionResult,
)
from .paths import app_icon_path, resource_root
from .pipeline import convert_many, prepare_blocks
from .preferences import load_settings, save_settings
from .proofread import Issue, check_blocks, check_spelling
from .smart_assist import (
    SMART_MODEL_LICENSE_URL,
    SMART_MODEL_SIZE,
    LocalSmartEngine,
    SmartAssistError,
    SmartDownloadCancelled,
    check_model_update,
    download_model,
    improve_blocks,
    install_model_update,
    license_file,
    model_is_installed,
    model_path,
)
from .spellcheck import SpellcheckError, get_russian_spellchecker


# 3: после исправления «воскресающих» старых настроек один раз заново
# применяем выбор по умолчанию — русский BRL и оба TXT выключены.
_OUTPUT_SETTINGS_REVISION = 3


def load_autofix_excluded_words() -> set[str]:
    """Слова, которые пользователь запретил менять автопроверке."""

    raw = load_settings().get("autofix_excluded_words", [])
    if not isinstance(raw, list):
        return set()
    return {str(word).strip().casefold() for word in raw if str(word).strip()}


def save_autofix_excluded_words(words: set[str]) -> None:
    data = load_settings()
    data["autofix_excluded_words"] = sorted(words)
    save_settings(data)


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


def describe_autofix_changes(
    before: list[Block], after: list[Block], *, limit: int = 200
) -> list[str]:
    """Коротко описать все изменения текста, включая механические.

    Раньше кнопка «Показать автозамены» знала только словарные замены и
    оставалась недоступной, даже если автопроверка исправила пробелы,
    кавычки и повторы. Возвращаем фрагменты «было → стало» для абзацев,
    текст которых действительно изменился.
    """

    lines: list[str] = []
    for index, (old_block, new_block) in enumerate(zip(before, after)):
        if old_block.text == new_block.text:
            continue
        matcher = SequenceMatcher(
            None, old_block.text, new_block.text, autojunk=False
        )
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            old = old_block.text[i1:i2]
            new = new_block.text[j1:j2]
            old_shown = f"«{old}»" if old else "(пусто)"
            new_shown = f"«{new}»" if new else "(пусто)"
            lines.append(f"Абзац {index + 1}: {old_shown} → {new_shown}")
            if len(lines) >= limit:
                lines.append("…Остальные изменения не показаны.")
                return lines
    return lines


def main(argv: list[str] | None = None) -> int:
    try:
        import wx
    except Exception as exc:  # pragma: no cover
        print("Не удалось загрузить wxPython:", exc, file=sys.stderr)
        return 1

    args = list(sys.argv[1:] if argv is None else argv)

    class BlockEditorDialog(wx.Dialog):
        """Edit extracted blocks while keeping their structure."""

        KIND_LABELS = {
            "heading": "заголовок",
            "paragraph": "абзац",
            "list_item": "пункт списка",
            "quote": "цитата",
            "verse": "строка стиха",
            "footnote": "сноска",
            "table_row": "строка таблицы",
        }
        STALE_CHECK = "Текст изменён после проверки. Нажмите «Проверить ошибки» ещё раз."

        def __init__(
            self,
            parent,
            path: Path,
            blocks: list[Block],
            warnings: list[str] | None = None,
        ) -> None:
            super().__init__(
                parent,
                title=f"Редактирование текста — {path.name}",
                size=(1000, 780),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            self.SetMinSize((760, 600))
            self.path = path
            self.blocks = [
                Block(
                    kind=block.kind,
                    text=block.text,
                    level=block.level,
                    emphasis=list(block.emphasis),
                )
                for block in blocks
            ]
            self.source_warnings = list(warnings or [])
            self.changed_any = False
            self._current = -1
            self._loading = False
            self._filling_issues = False
            self._checked_once = False
            self._issues: list[Issue] = []
            self._selected_issue: Issue | None = None
            self._revision = 0
            self._check_running = False
            self._autofix_running = False
            self._smart_running = False
            self._check_cancel = threading.Event()
            self._check_generation = 0
            self._autofix_history: list[list[Block]] = []
            self._last_changes: list[str] = []
            self._excluded_words = load_autofix_excluded_words()

            root = wx.BoxSizer(wx.VERTICAL)
            hint = wx.StaticText(
                self,
                label=(
                    "Выберите абзац в списке и измените его текст справа. "
                    "Изменения сохраняются в этом окне сразу. Тип абзаца — "
                    "обычный, заголовок или список — не меняется. При изменении "
                    "абзаца вручную пометки курсива и жирного сбрасываются; "
                    "автопроверка переносит их на исправленный текст.\n"
                    "«Проверить ошибки» только показывает замечания и подсказки. "
                    "Она ничего не исправляет и не изменяет текст. В списке "
                    "замечаний стрелки листают пункты, а Enter переводит "
                    "в текст к выбранному месту. После любой правки запустите "
                    "проверку заново.\n"
                    "«Исправить автоматически» исправит однозначные механические "
                    "ошибки и уверенно распознанные опечатки; спорные слова "
                    "останутся в списке замечаний. Сам текст во время просмотра "
                    "не меняется и фокус не перескакивает: нажмите эту кнопку, "
                    "когда действительно готовы принять исправления. Перед "
                    "преобразованием автопроверка по-прежнему запускается сама. "
                    "Она не заменяет слова по словарю, если в тексте больше "
                    "200 незнакомых слов: это могут быть имена, сленг или "
                    "обрывки слов.\n"
                    "«Применить правки и закрыть» запоминает изменённый текст для "
                    "следующего преобразования; исходный файл не изменяется. "
                    "«Отмена» отбрасывает все правки этого окна."
                ),
            )
            hint.Wrap(940)
            root.Add(hint, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)
            self.warnings_btn = None
            if self.source_warnings:
                self.warnings_btn = wx.Button(
                    self,
                    label=(
                        f"&Предупреждения при чтении исходника "
                        f"({len(self.source_warnings)})…"
                    ),
                )
                self.warnings_btn.SetMinSize((420, 32))
                root.Add(
                    self.warnings_btn, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12
                )

            split = wx.BoxSizer(wx.HORIZONTAL)
            left = wx.BoxSizer(wx.VERTICAL)
            left.Add(
                wx.StaticText(self, label=f"&Абзацы ({len(self.blocks)}):"),
                0,
                wx.BOTTOM,
                4,
            )
            choices = [self._label_for(i) for i in range(len(self.blocks))]
            self.block_list = wx.ListBox(
                self,
                choices=choices,
                style=wx.LB_SINGLE | wx.LB_NEEDED_SB,
                name="Абзацы",
            )
            self.block_list.SetMinSize((330, 300))
            left.Add(self.block_list, 1, wx.EXPAND)
            split.Add(left, 1, wx.EXPAND | wx.RIGHT, 10)

            right = wx.BoxSizer(wx.VERTICAL)
            self.block_info = wx.StaticText(self, label="")
            right.Add(self.block_info, 0, wx.BOTTOM, 4)
            self.text_ctrl = wx.TextCtrl(
                self,
                value="",
                style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER | wx.TE_RICH2,
                name="Текст выбранного абзаца",
            )
            self.text_ctrl.SetMinSize((510, 300))
            right.Add(
                wx.StaticText(self, label="&Текст абзаца:"), 0, wx.BOTTOM, 4
            )
            right.Add(self.text_ctrl, 1, wx.EXPAND)
            split.Add(right, 2, wx.EXPAND)
            root.Add(split, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            find_row = wx.BoxSizer(wx.HORIZONTAL)
            find_row.Add(
                wx.StaticText(self, label="&Найти:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                6,
            )
            self.find_ctrl = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER, name="Найти")
            find_row.Add(self.find_ctrl, 1, wx.ALIGN_CENTER_VERTICAL)
            self.find_btn = wx.Button(self, label="Найти &далее")
            self.find_btn.SetMinSize((150, 32))
            find_row.Add(self.find_btn, 0, wx.LEFT, 6)
            root.Add(find_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            replace_row = wx.BoxSizer(wx.HORIZONTAL)
            replace_row.Add(
                wx.StaticText(self, label="&Заменить на:"),
                0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
                6,
            )
            self.replace_ctrl = wx.TextCtrl(
                self, style=wx.TE_PROCESS_ENTER, name="Заменить на"
            )
            replace_row.Add(self.replace_ctrl, 1, wx.ALIGN_CENTER_VERTICAL)
            self.replace_btn = wx.Button(self, label="&Заменить")
            self.replace_btn.SetMinSize((130, 32))
            replace_row.Add(self.replace_btn, 0, wx.LEFT, 6)
            self.replace_all_btn = wx.Button(self, label="Заменить &везде")
            self.replace_all_btn.SetMinSize((170, 32))
            replace_row.Add(self.replace_all_btn, 0, wx.LEFT, 6)
            root.Add(replace_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 6)

            check_row = wx.BoxSizer(wx.HORIZONTAL)
            self.check_btn = wx.Button(self, label="&Проверить ошибки")
            self.check_btn.SetMinSize((200, 32))
            check_row.Add(self.check_btn, 0)
            self.autofix_btn = wx.Button(self, label="&Исправить автоматически")
            self.autofix_btn.SetMinSize((230, 32))
            check_row.Add(self.autofix_btn, 0, wx.LEFT, 8)
            self.smart_btn = wx.Button(self, label="&Умное исправление…")
            self.smart_btn.SetMinSize((230, 32))
            check_row.Add(self.smart_btn, 0, wx.LEFT, 8)
            self.suggest_btn = wx.Button(self, label="Подсказать &замену")
            self.suggest_btn.SetMinSize((190, 32))
            check_row.Add(self.suggest_btn, 0, wx.LEFT, 8)
            root.Add(check_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            autofix_actions = wx.BoxSizer(wx.HORIZONTAL)
            self.undo_autofix_btn = wx.Button(
                self, label="&Вернуть до автопроверки"
            )
            self.undo_autofix_btn.SetMinSize((250, 32))
            self.undo_autofix_btn.Disable()
            autofix_actions.Add(self.undo_autofix_btn, 0)
            self.replacements_btn = wx.Button(
                self, label="&Показать изменения…"
            )
            self.replacements_btn.SetMinSize((220, 32))
            self.replacements_btn.Disable()
            autofix_actions.Add(self.replacements_btn, 0, wx.LEFT, 8)
            root.Add(autofix_actions, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            exclusion_row = wx.BoxSizer(wx.HORIZONTAL)
            self.exclude_word_btn = wx.Button(
                self, label="&Не автозаменять это слово"
            )
            self.exclude_word_btn.SetMinSize((300, 32))
            self.exclude_word_btn.Disable()
            exclusion_row.Add(self.exclude_word_btn, 0)
            self.clear_excluded_btn = wx.Button(
                self, label="Сбросить &исключения"
            )
            self.clear_excluded_btn.SetMinSize((190, 32))
            exclusion_row.Add(self.clear_excluded_btn, 0, wx.LEFT, 8)
            self.excluded_label = wx.StaticText(self, label="")
            exclusion_row.Add(
                self.excluded_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8
            )
            root.Add(exclusion_row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.issues_label = wx.StaticText(
                self,
                label=(
                    "Проверка ещё не выполнялась. «Проверить ошибки» покажет "
                    "замечания по словарю и правилам оформления, но не будет "
                    "исправлять текст. «Исправить автоматически» внесёт только "
                    "однозначные исправления."
                ),
            )
            root.Add(self.issues_label, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.issues_list = wx.ListBox(
                self,
                choices=[],
                style=wx.LB_SINGLE | wx.LB_NEEDED_SB,
                name="Замечания проверки",
            )
            self.issues_list.SetMinSize((-1, 95))
            root.Add(self.issues_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.message_label = wx.StaticText(self, label="")
            root.Add(self.message_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            button_row = wx.BoxSizer(wx.HORIZONTAL)
            button_row.AddStretchSpacer(1)
            self.save_btn = wx.Button(self, wx.ID_OK, "&Применить правки и закрыть")
            self.save_btn.SetMinSize((220, 36))
            self.cancel_btn = wx.Button(self, wx.ID_CANCEL, "&Отмена")
            self.cancel_btn.SetMinSize((130, 36))
            button_row.Add(self.save_btn, 0, wx.RIGHT, 8)
            button_row.Add(self.cancel_btn, 0)
            root.Add(button_row, 0, wx.EXPAND | wx.ALL, 12)
            self.SetSizer(root)

            self.block_list.Bind(wx.EVT_LISTBOX, self._on_block_selected)
            self.text_ctrl.Bind(wx.EVT_TEXT, self._on_text_changed)
            self.find_btn.Bind(wx.EVT_BUTTON, lambda e: self._find_next())
            self.replace_btn.Bind(wx.EVT_BUTTON, lambda e: self._replace_one())
            self.replace_all_btn.Bind(wx.EVT_BUTTON, lambda e: self._replace_all())
            self.check_btn.Bind(wx.EVT_BUTTON, lambda e: self._run_checks())
            self.autofix_btn.Bind(wx.EVT_BUTTON, lambda e: self._run_autofix())
            self.smart_btn.Bind(wx.EVT_BUTTON, lambda e: self._run_smart())
            self.suggest_btn.Bind(wx.EVT_BUTTON, lambda e: self._suggest_for_issue())
            self.undo_autofix_btn.Bind(
                wx.EVT_BUTTON, lambda e: self._undo_autofix()
            )
            self.replacements_btn.Bind(
                wx.EVT_BUTTON, lambda e: self._show_replacements()
            )
            self.exclude_word_btn.Bind(
                wx.EVT_BUTTON, lambda e: self._exclude_selected_word()
            )
            self.clear_excluded_btn.Bind(
                wx.EVT_BUTTON, lambda e: self._clear_excluded_words()
            )
            if self.warnings_btn is not None:
                self.warnings_btn.Bind(
                    wx.EVT_BUTTON, lambda e: self._show_source_warnings()
                )
            self.issues_list.Bind(wx.EVT_LISTBOX, self._on_issue_selected)
            self.issues_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self._activate_issue())
            self.issues_list.Bind(wx.EVT_CHAR_HOOK, self._on_issues_key)
            self.save_btn.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_OK))
            self.cancel_btn.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CANCEL))
            self.find_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda e: self._find_next())
            self.replace_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda e: self._replace_one())

            if self.blocks:
                self.block_list.SetSelection(0)
                self._show_block(0)
            self.Centre()
            self.block_list.SetFocus()
            self._update_action_states()

        def _kind_label(self, block: Block) -> str:
            label = self.KIND_LABELS.get(block.kind, "абзац")
            if block.kind == "heading":
                return f"{label} {block.level}"
            return label

        def _label_for(self, index: int) -> str:
            block = self.blocks[index]
            preview = " ".join(block.text.split())
            if len(preview) > 95:
                preview = preview[:92] + "…"
            if not preview:
                preview = "(пустой)"
            return f"{index + 1}. [{self._kind_label(block)}] {preview}"

        def _show_block(self, index: int) -> None:
            if index < 0 or index >= len(self.blocks):
                return
            self._current = index
            block = self.blocks[index]
            self._loading = True
            self.text_ctrl.SetValue(block.text)
            self._loading = False
            self.text_ctrl.SetInsertionPoint(0)
            self.block_info.SetLabel(
                f"Абзац {index + 1} из {len(self.blocks)}: "
                f"{self._kind_label(block)}."
            )
            self.Layout()

        def _refresh_current_text(self) -> None:
            """Обновить поле текущего абзаца, не сбрасывая позицию курсора."""

            if self._current < 0 or self._current >= len(self.blocks):
                return
            new_text = self.blocks[self._current].text
            if self.text_ctrl.GetValue() == new_text:
                return
            start, end = self.text_ctrl.GetSelection()
            insertion = self.text_ctrl.GetInsertionPoint()
            self._loading = True
            try:
                self.text_ctrl.ChangeValue(new_text)
            finally:
                self._loading = False
            limit = len(new_text)
            start = max(0, min(start, limit))
            end = max(start, min(end, limit))
            if start != end:
                self.text_ctrl.SetInsertionPoint(end)
                self.text_ctrl.SetSelection(start, end)
            else:
                self.text_ctrl.SetInsertionPoint(max(0, min(insertion, limit)))

        def _on_block_selected(self, event) -> None:
            if self._current >= 0 and self._current != event.GetSelection():
                # Обновляем превью только при уходе с абзаца, а не на каждый
                # введённый символ: иначе экранный диктор слышит новый длинный
                # пункт списка после каждого нажатия клавиши.
                self._set_list_item(self._current)
            self._show_block(event.GetSelection())
            event.Skip()

        def _select_block(self, index: int) -> None:
            if index < 0 or index >= len(self.blocks):
                return
            if self._current >= 0:
                self.block_list.SetString(self._current, self._label_for(self._current))
            self.block_list.SetSelection(index)
            self._show_block(index)

        def _on_text_changed(self, event) -> None:
            if self._loading or self._current < 0:
                return
            new_text = self.text_ctrl.GetValue()
            old = self.blocks[self._current]
            if new_text != old.text:
                self._revision += 1
                if self._check_running:
                    self._check_cancel.set()
                self.blocks[self._current] = Block(
                    kind=old.kind,
                    text=new_text,
                    level=old.level,
                    emphasis=[],
                )
                self.changed_any = True
                self._autofix_history.clear()
                self._last_changes = []
                self._selected_issue = None
                if self._checked_once or self._check_running:
                    self._issues = []
                    self._selected_issue = None
                    self._filling_issues = True
                    self.issues_list.Clear()
                    self._filling_issues = False
                    self._checked_once = False
                    self.issues_label.SetLabel(self.STALE_CHECK)
                self.message_label.SetLabel("")
                self._update_action_states()
            event.Skip()

        def _require_query(self) -> str | None:
            query = self.find_ctrl.GetValue()
            if not query:
                self.message_label.SetLabel("Введите текст для поиска.")
                self.find_ctrl.SetFocus()
                return None
            return query

        def _find_next(self) -> bool:
            query = self._require_query()
            if query is None:
                return False
            pattern = re.compile(re.escape(query), re.IGNORECASE)
            current_text = self.text_ctrl.GetValue()
            start = self._current
            from_pos = self.text_ctrl.GetSelection()[1]
            n = len(self.blocks)
            if n == 0:
                return False
            for step in range(n):
                index = (start + step) % n
                first = step == 0
                text = current_text if first else self.blocks[index].text
                match = pattern.search(text, from_pos if first else 0)
                if match is not None:
                    if index != self._current:
                        self._select_block(index)
                    self.text_ctrl.SetSelection(match.start(), match.end())
                    self.message_label.SetLabel(
                        f"Найдено в абзаце {index + 1}: «{match.group(0)}»."
                    )
                    self.text_ctrl.SetFocus()
                    return True
            if from_pos:
                match = pattern.search(current_text, 0, from_pos)
                if match is not None:
                    self.text_ctrl.SetSelection(match.start(), match.end())
                    self.message_label.SetLabel(
                        f"Найдено в абзаце {self._current + 1}: «{match.group(0)}»."
                    )
                    self.text_ctrl.SetFocus()
                    return True
            self.message_label.SetLabel(f"Не найдено: «{query}».")
            return False

        def _replace_here(self, query: str, replacement: str) -> bool:
            start, end = self.text_ctrl.GetSelection()
            if start == end:
                return False
            if self.text_ctrl.GetStringSelection().casefold() != query.casefold():
                return False
            self.text_ctrl.Replace(start, end, replacement)
            self.message_label.SetLabel("Заменено одно вхождение.")
            return True

        def _replace_one(self) -> None:
            query = self._require_query()
            if query is None:
                return
            replacement = self.replace_ctrl.GetValue()
            if not self._replace_here(query, replacement):
                if not self._find_next():
                    return
                self._replace_here(query, replacement)
            self.text_ctrl.SetFocus()

        def _replace_all(self) -> None:
            query = self._require_query()
            if query is None:
                return
            replacement = self.replace_ctrl.GetValue()
            pattern = re.compile(re.escape(query), re.IGNORECASE)
            total = 0
            affected = 0
            current = self._current
            for index, block in enumerate(self.blocks):
                new_text, count = pattern.subn(lambda m: replacement, block.text)
                if not count:
                    continue
                self.blocks[index] = Block(
                    kind=block.kind,
                    text=new_text,
                    level=block.level,
                    emphasis=[],
                )
                self._set_list_item(index)
                total += count
                affected += 1
            if not total:
                self.message_label.SetLabel(f"Не найдено: «{query}».")
                return
            self.changed_any = True
            self._revision += 1
            self._autofix_history.clear()
            self._last_changes = []
            self._selected_issue = None
            if self._check_running:
                self._check_cancel.set()
            if current >= 0:
                self._refresh_current_text()
            self._issues = []
            self._selected_issue = None
            self._checked_once = False
            self._filling_issues = True
            self.issues_list.Clear()
            self._filling_issues = False
            self.issues_label.SetLabel(self.STALE_CHECK)
            self.message_label.SetLabel(
                f"Заменено вхождений: {total}; изменено абзацев: {affected}."
            )
            self._update_action_states()

        def _set_list_item(self, index: int) -> None:
            self.block_list.SetString(index, self._label_for(index))

        def _update_action_states(self) -> None:
            idle = not self._check_running
            # Кнопку, с которой запущена автопроверка, не отключаем: disabling
            # сфокусированной кнопки в Windows передаёт фокус следующему
            # элементу (часто списку замечаний) прямо посреди работы.
            self.autofix_btn.Enable(idle or self._autofix_running)
            self.smart_btn.Enable(idle or self._smart_running)
            self.suggest_btn.Enable(idle)
            self.undo_autofix_btn.Enable(idle and bool(self._autofix_history))
            self.replacements_btn.Enable(idle and bool(self._last_changes))
            word_issue = (
                self._selected_issue is not None
                and bool(self._selected_issue.word)
            )
            self.exclude_word_btn.Enable(idle and word_issue)
            self.clear_excluded_btn.Enable(idle and bool(self._excluded_words))
            count = len(self._excluded_words)
            if count:
                self.excluded_label.SetLabel(
                    f"Слов в исключениях: {count}."
                )
            else:
                self.excluded_label.SetLabel("Исключённых слов нет.")

        def _show_source_warnings(self) -> None:
            if not self.source_warnings:
                wx.MessageBox(
                    "Предупреждений при чтении исходника не было.",
                    "Предупреждения при чтении исходника",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                return
            lines = [
                f"{index}. {warning}"
                for index, warning in enumerate(self.source_warnings, 1)
            ]
            wx.MessageBox(
                "Предупреждения при чтении исходного файла:\n\n"
                + "\n".join(lines),
                "Предупреждения при чтении исходника",
                wx.OK | wx.ICON_WARNING,
                self,
            )

        def _undo_autofix(self) -> None:
            if self._check_running or not self._autofix_history:
                return
            snapshot = self._autofix_history.pop()
            changed_indices = [
                index
                for index, (old, new) in enumerate(zip(self.blocks, snapshot))
                if old.text != new.text
            ]
            self.blocks = [
                Block(
                    kind=block.kind,
                    text=block.text,
                    level=block.level,
                    emphasis=list(block.emphasis),
                )
                for block in snapshot
            ]
            if self._current < 0 or self._current >= len(self.blocks):
                self._current = 0 if self.blocks else -1
            self._revision += 1
            self.changed_any = True
            for index in changed_indices:
                self._set_list_item(index)
            if self._current >= 0:
                self._refresh_current_text()
            self._issues = []
            self._selected_issue = None
            self._checked_once = False
            self._last_changes = []
            self._filling_issues = True
            try:
                self.issues_list.Clear()
                self.issues_list.SetSelection(-1)
            finally:
                self._filling_issues = False
            self.issues_label.SetLabel(
                "Текст возвращён к состоянию до последней автопроверки. "
                "Проверка устарела: нажмите «Проверить ошибки» или "
                "«Исправить автоматически»."
            )
            self.message_label.SetLabel("Автопроверка отменена.")
            self._update_action_states()

        def _show_replacements(self) -> None:
            if not self._last_changes:
                self.message_label.SetLabel("Автоматических изменений пока не было.")
                return
            lines = list(self._last_changes)
            dialog = wx.Dialog(
                self,
                title="Что изменила автопроверка",
                size=(640, 440),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            body = wx.BoxSizer(wx.VERTICAL)
            label = wx.StaticText(
                dialog,
                label=(
                    f"Показано изменений: {len(lines)}. Было → стало."
                ),
            )
            body.Add(label, 0, wx.ALL, 10)
            text = wx.TextCtrl(
                dialog,
                value="\n".join(lines),
                style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP,
                name="Список изменений автопроверки",
            )
            text.SetMinSize((580, 280))
            body.Add(text, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
            close_btn = wx.Button(dialog, wx.ID_OK, "Закрыть")
            body.Add(close_btn, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
            dialog.SetSizer(body)
            close_btn.Bind(wx.EVT_BUTTON, lambda e: dialog.EndModal(wx.ID_OK))
            dialog.Centre()
            text.SetFocus()
            dialog.ShowModal()
            dialog.Destroy()

        def _exclude_selected_word(self) -> None:
            issue = self._selected_issue
            if issue is None or not issue.word:
                self.message_label.SetLabel(
                    "Выберите в списке замечание о слове, которого нет в словаре."
                )
                return
            word = issue.word
            key = word.casefold()
            if key in self._excluded_words:
                self.message_label.SetLabel(
                    f"Слово «{word}» уже исключено из автозамены."
                )
                return
            self._excluded_words.add(key)
            try:
                save_autofix_excluded_words(self._excluded_words)
                note = "Слово сохранено в исключениях."
            except OSError as exc:
                note = (
                    "Не удалось сохранить исключение в настройки; "
                    f"оно действует до конца работы программы: {exc}"
                )
            self.message_label.SetLabel(
                f"Слово «{word}» больше не будет автоматически заменяться. "
                + note
            )
            self._update_action_states()

        def _clear_excluded_words(self) -> None:
            if not self._excluded_words:
                return
            answer = wx.MessageBox(
                f"Сбросить все исключения из автозамены? "
                f"Их {len(self._excluded_words)}. После этого автопроверка "
                "снова сможет заменять эти слова.",
                "Исключения из автозамены",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self,
            )
            if answer != wx.YES:
                return
            old_words = set(self._excluded_words)
            self._excluded_words.clear()
            try:
                save_autofix_excluded_words(self._excluded_words)
            except OSError as exc:
                self._excluded_words = old_words
                wx.MessageBox(
                    f"Не удалось сохранить настройки: {exc}",
                    "Исключения из автозамены",
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                return
            self.message_label.SetLabel("Исключения из автозамены сброшены.")
            self._update_action_states()

        def _run_checks(self) -> None:
            if self._check_running:
                self._check_cancel.set()
                self.issues_label.SetLabel("Останавливаю проверку…")
                return
            self._check_running = True
            self._check_cancel = threading.Event()
            self._check_generation += 1
            generation = self._check_generation
            revision = self._revision
            blocks = self.get_blocks()
            self._issues = []
            self._selected_issue = None
            self._checked_once = False
            self._filling_issues = True
            try:
                self.issues_list.Clear()
                self.issues_list.SetSelection(-1)
            finally:
                self._filling_issues = False
            self.message_label.SetLabel("")
            self.issues_label.SetLabel("Идёт проверка текста…")
            self.check_btn.SetLabel("&Остановить проверку")
            self.suggest_btn.Disable()
            self.autofix_btn.Disable()
            self._autofix_running = False
            self._update_action_states()
            threading.Thread(
                target=self._check_worker,
                args=(generation, revision, blocks, self._check_cancel),
                daemon=True,
            ).start()

        def _run_autofix(self) -> None:
            if self._check_running:
                return
            self._check_running = True
            self._autofix_running = True
            self._check_cancel = threading.Event()
            self._check_generation += 1
            generation = self._check_generation
            revision = self._revision
            blocks = self.get_blocks()
            self._issues = []
            self._selected_issue = None
            self._checked_once = False
            self._filling_issues = True
            try:
                self.issues_list.Clear()
                self.issues_list.SetSelection(-1)
            finally:
                self._filling_issues = False
            self.message_label.SetLabel("")
            self.issues_label.SetLabel(
                "Идёт автоматическая проверка и исправление текста…"
            )
            self.check_btn.SetLabel("&Остановить проверку")
            self.check_btn.Enable(True)
            self.suggest_btn.Disable()
            self._update_action_states()
            threading.Thread(
                target=self._autofix_worker,
                args=(
                    generation,
                    revision,
                    blocks,
                    self._check_cancel,
                    set(self._excluded_words),
                ),
                daemon=True,
            ).start()

        def _download_smart_model(self) -> bool:
            size_gb = SMART_MODEL_SIZE / 1024**3
            answer = wx.MessageBox(
                "Для умного исправления нужна локальная модель "
                "YandexGPT-5 Lite 8B. Она занимает около "
                f"{size_gb:.1f} ГБ и скачивается один раз с официального "
                "хранилища Яндекса. После загрузки текст книги никуда не "
                "отправляется. Скачать модель сейчас?\n\n"
                f"Условия лицензии: {SMART_MODEL_LICENSE_URL}\n"
                f"Текст лицензии сохранён в комплекте: {license_file()}",
                "Умный помощник",
                wx.YES_NO | wx.ICON_INFORMATION,
                self,
            )
            if answer != wx.YES:
                return False
            progress = wx.ProgressDialog(
                "Загрузка умной модели",
                "Подготовка к скачиванию…",
                1000,
                self,
                wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME
                | wx.PD_ESTIMATED_TIME | wx.PD_REMAINING_TIME,
            )
            cancel = threading.Event()

            def report(done: int, total: int) -> None:
                keep_going, _ = progress.Update(
                    min(1000, int(done * 1000 / max(1, total))),
                    f"Скачано {done / 1024**3:.2f} из {total / 1024**3:.2f} ГБ. "
                    "Можно остановить и продолжить позже.",
                )
                if not keep_going:
                    cancel.set()

            try:
                download_model(progress=report, cancel_event=cancel)
            except SmartDownloadCancelled as exc:
                progress.Destroy()
                wx.MessageBox(str(exc), "Умный помощник", wx.OK | wx.ICON_INFORMATION, self)
                return False
            except SmartAssistError as exc:
                progress.Destroy()
                wx.MessageBox(str(exc), "Умный помощник", wx.OK | wx.ICON_ERROR, self)
                return False
            progress.Destroy()
            wx.MessageBox(
                "Умная модель скачана и проверена. Теперь она работает без интернета.",
                "Умный помощник",
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return True

        def _run_smart(self) -> None:
            if self._check_running:
                return
            if not model_is_installed():
                if not self._download_smart_model():
                    return
            if self._check_running:
                return
            self._check_running = True
            self._smart_running = True
            self._autofix_running = False
            self._check_cancel = threading.Event()
            self._check_generation += 1
            generation = self._check_generation
            revision = self._revision
            blocks = self.get_blocks()
            self._issues = []
            self._selected_issue = None
            self._checked_once = False
            self._filling_issues = True
            try:
                self.issues_list.Clear()
                self.issues_list.SetSelection(-1)
            finally:
                self._filling_issues = False
            self._last_changes = []
            self.message_label.SetLabel("")
            self.issues_label.SetLabel("Умное исправление: подготовка локальной модели…")
            self.check_btn.SetLabel("&Остановить проверку")
            self._update_action_states()
            threading.Thread(
                target=self._smart_worker,
                args=(generation, revision, blocks, self._check_cancel),
                daemon=True,
            ).start()

        def _smart_progress(self, generation: int, done: int, total: int) -> None:
            if generation == self._check_generation and self._smart_running:
                self.issues_label.SetLabel(
                    f"Умное исправление: проверено абзацев {done} из {total}. "
                    "Текст и фокус не меняются до окончания."
                )

        def _smart_worker(self, generation, revision, blocks, cancel_event) -> None:
            result = None
            error = None
            try:
                checker = get_russian_spellchecker()
                with LocalSmartEngine() as engine:
                    result = improve_blocks(
                        blocks,
                        spellchecker=checker,
                        engine=engine,
                        cancel_event=cancel_event,
                        progress=lambda done, total: wx.CallAfter(
                            self._smart_progress, generation, done, total
                        ),
                    )
            except Exception as exc:
                error = str(exc)
            wx.CallAfter(
                self._finish_smart,
                generation, revision, blocks, result, error, cancel_event.is_set(),
            )

        def _finish_smart(
            self, generation, revision, previous_blocks, result, error, cancelled
        ) -> None:
            if generation != self._check_generation:
                return
            self._check_running = False
            self._smart_running = False
            self.check_btn.SetLabel("&Проверить ошибки")
            self._update_action_states()
            if error:
                self.issues_label.SetLabel(f"Умное исправление недоступно: {error}")
                wx.MessageBox(error, "Умное исправление", wx.OK | wx.ICON_ERROR, self)
                return
            if cancelled or result is None or revision != self._revision:
                self.issues_label.SetLabel(
                    "Умное исправление остановлено: текст не изменён."
                )
                wx.MessageBox(
                    "Умное исправление остановлено. Текст не изменён.",
                    "Умное исправление", wx.OK | wx.ICON_INFORMATION, self,
                )
                return
            changed_indices = [
                index for index, (old, new) in enumerate(zip(previous_blocks, result.blocks))
                if old.text != new.text
            ]
            if changed_indices:
                self._autofix_history.append(previous_blocks)
                self.blocks = result.blocks
                self._revision += 1
                self.changed_any = True
                self._last_changes = describe_autofix_changes(previous_blocks, self.blocks)
                for index in changed_indices:
                    self._set_list_item(index)
                if self._current not in changed_indices:
                    self._select_block(changed_indices[0])
                else:
                    self._refresh_current_text()
            uncertain = result.uncertain
            summary = (
                f"Умное исправление: принято исправлений слов: "
                f"{len(result.corrections)} в {len(changed_indices)} абзацах. "
                f"Абзацев, требующих ручной проверки: {len(uncertain)}. "
            )
            if uncertain:
                shown = ", ".join(str(i + 1) for i in uncertain[:20])
                summary += f"Номера: {shown}" + ("…" if len(uncertain) > 20 else ".")
            summary += (
                "\nПодробности — кнопка «Показать изменения…». "
                "Автоматически не принятые изменения текста не меняют."
            )
            self.issues_label.SetLabel(
                f"Умное исправление завершено. Исправлено слов: "
                f"{len(result.corrections)}. Требуют проверки абзацев: {len(uncertain)}."
            )
            self.message_label.SetLabel("")
            wx.MessageBox(summary, "Умное исправление", wx.OK | wx.ICON_INFORMATION, self)

        def _autofix_worker(
            self, generation, revision, blocks, cancel_event, excluded_words
        ) -> None:
            new_blocks = None
            report = None
            error = None
            try:
                checker = get_russian_spellchecker()
                new_blocks, report = auto_fix_blocks(
                    blocks,
                    checker,
                    cancel_event=cancel_event,
                    excluded_words=excluded_words,
                )
            except Exception as exc:
                error = str(exc)
            wx.CallAfter(
                self._finish_autofix,
                generation,
                revision,
                new_blocks,
                report,
                error,
                cancel_event.is_set(),
                blocks,
            )

        def _finish_autofix(
            self,
            generation,
            revision,
            new_blocks,
            report,
            error,
            cancelled,
            previous_blocks,
        ) -> None:
            if generation != self._check_generation:
                return
            self._check_running = False
            self._autofix_running = False
            self.check_btn.SetLabel("&Проверить ошибки")
            if error:
                self.issues_label.SetLabel(
                    f"Не удалось выполнить автоматическую проверку: {error}"
                )
                self._update_action_states()
                wx.MessageBox(
                    self.issues_label.GetLabel(),
                    "Автоматическая проверка",
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                return
            if cancelled or report is None or revision != self._revision:
                self.issues_label.SetLabel(
                    "Автоматическая проверка остановлена: текст изменён. "
                    "Нажмите «Проверить ошибки» ещё раз."
                )
                self._update_action_states()
                return

            changed_indices: list[int] = []
            if report.total_fixes:
                self._autofix_history.append(previous_blocks)
                self._last_changes = describe_autofix_changes(
                    previous_blocks, new_blocks
                )
                changed_indices = [
                    index
                    for index, (old, new) in enumerate(zip(previous_blocks, new_blocks))
                    if old.text != new.text
                ]
                self.blocks = new_blocks
                self._revision += 1
                self.changed_any = True
                for index in changed_indices:
                    self._set_list_item(index)
                if changed_indices and self._current not in changed_indices:
                    # Пользователь сам нажал «Исправить автоматически»:
                    # показываем первый изменённый абзац, но фокус не отнимаем.
                    self._select_block(changed_indices[0])
                else:
                    self._refresh_current_text()

            self._issues = list(report.remaining)
            self._selected_issue = None
            self._checked_once = True
            self._filling_issues = True
            try:
                self.issues_list.Set(
                    [
                        f"Абзац {issue.block_index + 1}: {issue.message}"
                        for issue in self._issues
                    ]
                )
                self.issues_list.SetSelection(-1)
            finally:
                self._filling_issues = False

            if report.remaining_total:
                summary = (
                    f"Автоматически исправлено: {report.total_fixes} "
                    f"(механических: {report.mechanical_fixes}, "
                    f"по словарю: {report.spelling_fixes}); "
                    f"изменено абзацев: {report.changed_blocks}. "
                    f"Осталось замечаний: {report.remaining_total}, "
                    f"из них по словарю: {report.remaining_spelling}. "
                    "Оставшиеся проверьте вручную в списке «Замечания проверки»."
                )
            elif report.total_fixes:
                summary = (
                    f"Автоматически исправлено: {report.total_fixes} "
                    f"(механических: {report.mechanical_fixes}, "
                    f"по словарю: {report.spelling_fixes}); "
                    f"изменено абзацев: {report.changed_blocks}. "
                    "Проверка после исправления: замечаний не осталось."
                )
            else:
                summary = "Автоматически исправлять нечего: замечаний не найдено."
            notes: list[str] = []
            if report.spelling_autofix_skipped:
                notes.append(
                    "Словарные автозамены не применялись: в тексте "
                    f"{report.spelling_unknown_words} незнакомых слов, "
                    "больше безопасного порога 200. Это могут быть имена, "
                    "сленг или обрывки слов; проверьте их вручную."
                )
            if report.suggestion_limit_reached:
                notes.append(
                    "Подбор словарных замен остановлен по лимиту времени; "
                    "нажмите «Исправить автоматически» ещё раз, чтобы продолжить."
                )
            if report.excluded_skipped:
                notes.append(
                    f"Пропущено слов из ваших исключений: {report.excluded_skipped}."
                )
            if report.replacements:
                notes.append(
                    f"Подробности: кнопка «Показать изменения» "
                    f"(фрагментов: {len(self._last_changes)})."
                )
            elif report.mechanical_fixes and self._last_changes:
                notes.append(
                    f"Подробности: кнопка «Показать изменения» "
                    f"(фрагментов: {len(self._last_changes)})."
                )
            if report.total_fixes and changed_indices:
                notes.append(
                    f"Первый изменённый абзац — {changed_indices[0] + 1}."
                )
            if notes:
                summary += "\n\n" + " ".join(notes)
            self.issues_label.SetLabel(summary)
            wx.MessageBox(
                summary,
                "Автоматическая проверка и исправление",
                wx.OK | (wx.ICON_WARNING if report.remaining_total else wx.ICON_INFORMATION),
                self,
            )
            self._update_action_states()

        def _check_worker(self, generation, revision, blocks, cancel_event) -> None:
            tech: list[Issue] = []
            spell: list[Issue] = []
            error = None
            try:
                tech = check_blocks(
                    blocks,
                    progress=lambda done, total: wx.CallAfter(
                        self._on_check_progress,
                        generation,
                        done,
                        total,
                        "Грамматика",
                    ),
                    cancel_event=cancel_event,
                )
                if not cancel_event.is_set():
                    wx.CallAfter(
                        self._on_check_progress,
                        generation,
                        0,
                        len(blocks),
                        "Орфография",
                    )
                    try:
                        checker = get_russian_spellchecker()
                    except SpellcheckError as exc:
                        error = str(exc)
                    else:
                        spell = check_spelling(
                            blocks,
                            checker,
                            progress=lambda done, total: wx.CallAfter(
                                self._on_check_progress,
                                generation,
                                done,
                                total,
                                "Орфография",
                            ),
                            cancel_event=cancel_event,
                        )
            except Exception as exc:
                error = f"ошибка проверки: {exc}"
            wx.CallAfter(
                self._finish_checks,
                generation,
                revision,
                tech,
                spell,
                error,
                cancel_event.is_set(),
            )

        def _on_check_progress(
            self, generation: int, done: int, total: int, phase: str
        ) -> None:
            if generation != self._check_generation or not self._check_running:
                return
            self.issues_label.SetLabel(f"{phase}: {done} из {total} абзацев…")

        def _finish_checks(
            self,
            generation: int,
            revision: int,
            tech: list[Issue],
            spell: list[Issue],
            error: str | None,
            cancelled: bool,
        ) -> None:
            if generation != self._check_generation:
                return
            self._check_running = False
            self.check_btn.SetLabel("&Проверить ошибки")
            self.suggest_btn.Enable(True)
            self.autofix_btn.Enable(True)
            self._update_action_states()
            if cancelled:
                if revision == self._revision:
                    self.issues_label.SetLabel("Проверка остановлена.")
                else:
                    self.issues_label.SetLabel(self.STALE_CHECK)
                return
            if revision != self._revision:
                self.issues_label.SetLabel(self.STALE_CHECK)
                return
            self._issues = sorted(
                tech + spell,
                key=lambda issue: (
                    issue.block_index,
                    issue.start if issue.start is not None else -1,
                    issue.message,
                ),
            )
            self._selected_issue = None
            self._checked_once = True
            self._filling_issues = True
            try:
                self.issues_list.Set(
                    [f"Абзац {issue.block_index + 1}: {issue.message}" for issue in self._issues]
                )
                self.issues_list.SetSelection(-1)
            finally:
                self._filling_issues = False
            if self._issues:
                summary = (
                    f"Проверка завершена. Найдено замечаний: {len(self._issues)}, "
                    f"из них по словарю: {len(spell)}. Это подсказки; "
                    "текст автоматически не изменялся."
                )
            else:
                summary = (
                    "Проверка завершена: замечаний не найдено. "
                    "Текст не изменялся."
                )
            if error:
                summary += f" Словарь недоступен: {error}"
            self.issues_label.SetLabel(summary)
            wx.MessageBox(
                summary,
                "Проверка текста",
                wx.OK | (wx.ICON_WARNING if error else wx.ICON_INFORMATION),
                self,
            )

        def Destroy(self) -> bool:
            self._check_generation += 1
            self._check_cancel.set()
            return super().Destroy()

        def _on_issue_selected(self, event) -> None:
            if self._filling_issues:
                return
            number = event.GetSelection()
            if number < 0 or number >= len(self._issues):
                return
            issue = self._issues[number]
            self._selected_issue = issue
            self._select_block(issue.block_index)
            self.message_label.SetLabel(issue.message)
            self._update_action_states()
            if issue.start is not None:
                text = self.text_ctrl.GetValue()
                start = max(0, min(issue.start, len(text)))
                end = start + 1 if issue.end is None else max(start, min(issue.end, len(text)))
                self.text_ctrl.SetSelection(start, max(start, end))
            # Фокус остаётся в списке замечаний: стрелки продолжают листать
            # замечания. Для перехода в поле текста пользователь сам нажимает
            # Enter или дважды активирует пункт.
            event.Skip()

        def _activate_issue(self) -> None:
            if self._selected_issue is not None:
                self.text_ctrl.SetFocus()

        def _on_issues_key(self, event) -> None:
            if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self._activate_issue()
                return
            event.Skip()

        def _suggest_for_issue(self) -> None:
            issue = self._selected_issue
            if issue is None or not issue.word:
                self.message_label.SetLabel(
                    "Выберите в списке замечание о слове, которого нет в словаре."
                )
                return
            try:
                with wx.BusyCursor():
                    suggestions = get_russian_spellchecker().suggest(issue.word)
            except SpellcheckError as exc:
                self.message_label.SetLabel(f"Не удалось подобрать замену: {exc}")
                return
            if not suggestions:
                self.message_label.SetLabel(
                    f"Для слова «{issue.word}» подходящих замен не найдено."
                )
                return
            self.find_ctrl.SetValue(issue.word)
            self.replace_ctrl.SetValue(suggestions[0])
            self.message_label.SetLabel(
                "Возможные замены: "
                + "; ".join(suggestions)
                + ". Первая подставлена в поле «Заменить на». "
                "Нажмите «Заменить» или «Заменить везде»."
            )

        def get_blocks(self) -> list[Block]:
            return [
                Block(
                    kind=block.kind,
                    text=block.text,
                    level=block.level,
                    emphasis=list(block.emphasis),
                )
                for block in self.blocks
            ]

    class SimpleBlockEditorDialog(wx.Dialog):
        """Один текст и только нужные действия. Без списка абзацев и поиска."""

        KIND_LABELS = {
            "heading": "заголовок", "paragraph": "абзац",
            "list_item": "пункт списка", "quote": "цитата",
            "verse": "строка стиха", "footnote": "сноска",
            "table_row": "строка таблицы",
        }

        def __init__(self, parent, path, blocks, warnings=None):
            super().__init__(
                parent, title=f"Редактирование текста — {path.name}",
                size=(900, 700), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            self.SetMinSize((700, 560))
            self.path = path
            self.blocks = [
                Block(b.kind, b.text, b.level, list(b.emphasis)) for b in blocks
            ]
            self._current = 0
            self._loading = False
            self._busy = False
            self._smart_running = False
            self._cancel = threading.Event()
            self._generation = 0
            self._revision = 0
            self._history: list[list[Block]] = []
            self._last_changes: list[str] = []
            self.changed_any = False
            root = wx.BoxSizer(wx.VERTICAL)
            hint = wx.StaticText(
                self,
                label=(
                    "Здесь только текст одного абзаца. Стрелки в поле двигают "
                    "курсор по тексту. Кнопки «Предыдущий абзац» и «Следующий "
                    "абзац» открывают соседний абзац. Изменения сохраняются в "
                    "окне сразу; исходный файл не изменяется."
                ),
            )
            hint.Wrap(850)
            root.Add(hint, 0, wx.ALL, 10)
            self.position_label = wx.StaticText(self, label="")
            self.position_label.SetName("Номер текущего абзаца")
            root.Add(self.position_label, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
            self.text_ctrl = wx.TextCtrl(
                self,
                style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER | wx.TE_RICH2,
                name="Текст выбранного абзаца",
            )
            root.Add(self.text_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
            nav = wx.BoxSizer(wx.HORIZONTAL)
            self.prev_btn = wx.Button(self, label="&Предыдущий абзац")
            self.next_btn = wx.Button(self, label="&Следующий абзац")
            nav.Add(self.prev_btn, 0, wx.RIGHT, 8)
            nav.Add(self.next_btn, 0)
            root.Add(nav, 0, wx.ALL, 10)
            actions = wx.BoxSizer(wx.HORIZONTAL)
            self.autofix_btn = wx.Button(self, label="&Исправить автоматически")
            self.smart_btn = wx.Button(self, label="&Умное исправление…")
            self.changes_btn = wx.Button(self, label="Показать &изменения…")
            self.undo_btn = wx.Button(self, label="&Вернуть до исправлений")
            for button in (self.autofix_btn, self.smart_btn, self.changes_btn, self.undo_btn):
                actions.Add(button, 0, wx.RIGHT, 8)
            root.Add(actions, 0, wx.LEFT | wx.RIGHT, 10)
            root.Add(wx.StaticText(self, label="Результат действия:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            self.result_ctrl = wx.TextCtrl(
                self, value="", style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP | wx.BORDER_SUNKEN,
                name="Результат действия",
            )
            self.result_ctrl.SetMinSize((-1, 95))
            root.Add(self.result_ctrl, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
            bottom = wx.BoxSizer(wx.HORIZONTAL)
            bottom.AddStretchSpacer(1)
            self.save_btn = wx.Button(self, wx.ID_OK, "&Применить правки и закрыть")
            self.cancel_btn = wx.Button(self, wx.ID_CANCEL, "&Отмена")
            bottom.Add(self.save_btn, 0, wx.RIGHT, 8)
            bottom.Add(self.cancel_btn, 0)
            root.Add(bottom, 0, wx.EXPAND | wx.ALL, 10)
            self.SetSizer(root)
            self.text_ctrl.Bind(wx.EVT_TEXT, self._on_text_changed)
            self.prev_btn.Bind(wx.EVT_BUTTON, lambda e: self._move(-1))
            self.next_btn.Bind(wx.EVT_BUTTON, lambda e: self._move(1))
            self.autofix_btn.Bind(wx.EVT_BUTTON, lambda e: self._run_autofix())
            self.smart_btn.Bind(wx.EVT_BUTTON, lambda e: self._run_smart())
            self.changes_btn.Bind(wx.EVT_BUTTON, lambda e: self._show_changes())
            self.undo_btn.Bind(wx.EVT_BUTTON, lambda e: self._undo())
            self._show_block(0)
            self.text_ctrl.SetFocus()

        def _show_block(self, index: int) -> None:
            if not 0 <= index < len(self.blocks):
                return
            self._current = index
            self._loading = True
            try:
                self.text_ctrl.ChangeValue(self.blocks[index].text)
            finally:
                self._loading = False
            self.text_ctrl.SetInsertionPoint(0)
            kind = self.KIND_LABELS.get(self.blocks[index].kind, self.blocks[index].kind)
            self.position_label.SetLabel(
                f"Абзац {index + 1} из {len(self.blocks)} — {kind}."
            )
            self.prev_btn.Enable(index > 0)
            self.next_btn.Enable(index + 1 < len(self.blocks))

        def get_blocks(self) -> list[Block]:
            return [
                Block(b.kind, b.text, b.level, list(b.emphasis)) for b in self.blocks
            ]

        def _move(self, delta: int) -> None:
            self._show_block(self._current + delta)
            self.text_ctrl.SetFocus()

        def _on_text_changed(self, event) -> None:
            if self._loading:
                return
            text = self.text_ctrl.GetValue()
            if self._current < len(self.blocks) and text != self.blocks[self._current].text:
                block = self.blocks[self._current]
                self.blocks[self._current] = Block(block.kind, text, block.level, [])
                self.changed_any = True
                self._revision += 1
                self._history.clear()
                self._last_changes = []
                self._cancel.set()
            event.Skip()

        def _refresh_current(self) -> None:
            new = self.blocks[self._current].text
            if self.text_ctrl.GetValue() == new:
                return
            start, end = self.text_ctrl.GetSelection()
            insertion = self.text_ctrl.GetInsertionPoint()
            self._loading = True
            try:
                self.text_ctrl.ChangeValue(new)
            finally:
                self._loading = False
            n = len(new)
            self.text_ctrl.SetInsertionPoint(min(insertion, n))
            if start != end:
                start, end = min(start, n), min(end, n)
                if start > end:
                    start, end = end, start
                self.text_ctrl.SetSelection(start, end)

        def _announce(self, text: str) -> None:
            self.result_ctrl.ChangeValue(text)
            self.result_ctrl.SetInsertionPoint(0)
            self.result_ctrl.SetFocus()

        def _show_changes(self) -> None:
            if not self._last_changes:
                self._announce("Автоматических изменений в этом сеансе пока не было.")
            else:
                self._announce("Что изменила автопроверка:\n" + "\n".join(self._last_changes))

        def _undo(self) -> None:
            if self._busy or not self._history:
                self._announce("Возвращать нечего: текст ещё не исправлялся автоматически.")
                return
            snapshot = self._history.pop()
            self.blocks = snapshot
            self._revision += 1
            self.changed_any = True
            self._last_changes = []
            self._refresh_current()
            self._announce("Исправления отменены. Текст возвращён к исходному в этом сеансе.")

        def _run_autofix(self) -> None:
            if self._busy:
                return
            self._busy = True
            self._smart_running = False
            self._cancel = threading.Event()
            self._generation += 1
            generation, revision = self._generation, self._revision
            blocks = list(self.blocks)
            self.result_ctrl.ChangeValue("Идёт автоматическое исправление…")
            threading.Thread(
                target=self._autofix_worker,
                args=(generation, revision, blocks, self._cancel), daemon=True,
            ).start()

        def _autofix_worker(self, generation, revision, blocks, cancel) -> None:
            report = None
            error = None
            fixed = None
            try:
                fixed, report = auto_fix_blocks(blocks, get_russian_spellchecker(), cancel_event=cancel)
            except Exception as exc:
                error = str(exc)
            wx.CallAfter(self._finish_autofix, generation, revision, blocks, fixed, report, error, cancel.is_set())

        def _finish_autofix(self, generation, revision, previous, fixed, report, error, cancelled) -> None:
            if generation != self._generation:
                return
            self._busy = False
            if error:
                self._announce("Автоматическое исправление не выполнено: " + error)
                return
            if cancelled or fixed is None or revision != self._revision:
                self._announce("Автоматическое исправление остановлено или текст был изменён. Изменения не применены.")
                return
            if report.total_fixes:
                self._history.append(previous)
                changed = [i for i, (a, b) in enumerate(zip(previous, fixed)) if a.text != b.text]
                self.blocks = fixed
                self._revision += 1
                self.changed_any = True
                self._last_changes = describe_autofix_changes(previous, fixed)
                if self._current not in changed:
                    self._current = changed[0]
                    self._show_block(self._current)
                else:
                    self._refresh_current()
                text = (
                    f"Автоматически исправлено: {report.total_fixes}, изменено абзацев: {len(changed)}. "
                    f"Осталось замечаний: {report.remaining_total}, из них по словарю: {report.remaining_spelling}. "
                    "Кнопка «Показать изменения…» перечислит исправленные фрагменты."
                )
                if report.spelling_autofix_skipped:
                    text += (
                        f" Словарные замены не применялись: незнакомых слов "
                        f"{report.spelling_unknown_words}, больше безопасного порога."
                    )
                self._announce(text)
            else:
                self._announce("Автоматически исправлять нечего. Текст не изменён.")

        def _download_smart_model(self) -> bool:
            answer = wx.MessageBox(
                "Для умного исправления нужна локальная модель YandexGPT-5 Lite 8B "
                "размером около 4,6 ГБ. Скачать её один раз с официального хранилища? "
                "После загрузки интернет не нужен, текст книги наружу не передаётся.\n\n"
                f"Лицензия: {SMART_MODEL_LICENSE_URL}",
                "Умный помощник", wx.YES_NO | wx.ICON_INFORMATION, self,
            )
            if answer != wx.YES:
                return False
            progress = wx.ProgressDialog(
                "Загрузка умной модели", "Подготовка…", 1000, self,
                wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME | wx.PD_REMAINING_TIME,
            )
            cancel = threading.Event()
            def report(done: int, total: int) -> None:
                keep, _ = progress.Update(
                    min(1000, int(done * 1000 / max(1, total))),
                    f"Скачано {done / 1024**3:.2f} из {total / 1024**3:.2f} ГБ. Можно остановить и продолжить позже.",
                )
                if not keep:
                    cancel.set()
            try:
                download_model(progress=report, cancel_event=cancel)
            except (SmartDownloadCancelled, SmartAssistError) as exc:
                progress.Destroy()
                self._announce(str(exc))
                return False
            progress.Destroy()
            return True

        def _run_smart(self) -> None:
            if self._busy:
                if self._smart_running:
                    self._cancel.set()
                    self.result_ctrl.ChangeValue("Останавливаю умное исправление после текущего абзаца…")
                return
            if not model_is_installed():
                if not self._download_smart_model():
                    return
            if self._busy:
                return
            self._busy = True
            self._smart_running = True
            self._cancel = threading.Event()
            self._generation += 1
            generation, revision = self._generation, self._revision
            blocks = list(self.blocks)
            self.smart_btn.SetLabel("&Остановить умное исправление")
            self.result_ctrl.ChangeValue("Умное исправление: подготовка модели…")
            threading.Thread(
                target=self._smart_worker,
                args=(generation, revision, blocks, self._cancel), daemon=True,
            ).start()

        def _smart_worker(self, generation, revision, blocks, cancel) -> None:
            result = None
            error = None
            try:
                with LocalSmartEngine() as engine:
                    result = improve_blocks(
                        blocks, spellchecker=get_russian_spellchecker(), engine=engine,
                        cancel_event=cancel,
                        full_text=True,
                        workers=1,
                        progress=lambda done, total: wx.CallAfter(
                            self._smart_progress, generation, done, total
                        ),
                    )
            except Exception as exc:
                error = str(exc)
            wx.CallAfter(self._finish_smart, generation, revision, blocks, result, error, cancel.is_set())

        def _smart_progress(self, generation, done, total) -> None:
            if generation == self._generation and self._smart_running:
                self.result_ctrl.ChangeValue(f"Умное исправление: проверено абзацев {done} из {total}…")

        def _finish_smart(self, generation, revision, previous, result, error, cancelled) -> None:
            if generation != self._generation:
                return
            self._busy = False
            self._smart_running = False
            self.smart_btn.SetLabel("&Умное исправление…")
            if error:
                self._announce("Умное исправление не выполнено: " + error)
                return
            if cancelled or result is None or revision != self._revision:
                self._announce("Умное исправление остановлено. Текст не изменён.")
                return
            changed = [i for i, (a, b) in enumerate(zip(previous, result.blocks)) if a.text != b.text]
            if changed:
                self._history.append(previous)
                self.blocks = result.blocks
                self._revision += 1
                self.changed_any = True
                self._last_changes = describe_autofix_changes(previous, result.blocks)
                if self._current not in changed:
                    self._current = changed[0]
                    self._show_block(self._current)
                else:
                    self._refresh_current()
            summary = (
                f"Умное исправление всей книги завершено. Исправлено абзацев: {len(changed)}. "
                f"Осталось проблемных абзацев: {len(result.uncertain)}."
            )
            if result.uncertain:
                summary += " Номера: " + ", ".join(str(i + 1) for i in result.uncertain[:20])
                if len(result.uncertain) > 20:
                    summary += "…"
            if changed:
                summary += " Подробности — кнопка «Показать изменения…»; отменить всё можно кнопкой «Вернуть до исправлений»."
            self._announce(summary)

    class ConverterFrame(wx.Frame):
        def __init__(self) -> None:
            super().__init__(
                None,
                title=APP_TITLE,
                size=(1000, 900),
            )
            self.SetMinSize((760, 640))
            self.inputs: list[Path] = []
            self.busy = False
            self._model_checking = False
            self._closing = False
            self.cancel_event = threading.Event()
            self._done_indices: set[int] = set()
            self.edited_documents: dict[Path, tuple[list[Block], list[str]]] = {}
            self.output_subdirs: dict[Path, Path] = {}
            self._folder_labels: set[str] = set()
            self._out_dir = Path.home() / "Documents" / APP_PATH_NAME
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
            # Параметров много, поэтому на небольших экранах и при крупном
            # шрифте окно должно прокручиваться, а не сжимать список файлов и
            # журнал до нулевой высоты.
            panel = wx.ScrolledWindow(self, style=wx.VSCROLL | wx.TAB_TRAVERSAL)
            panel.SetScrollRate(0, 20)
            root = wx.BoxSizer(wx.VERTICAL)

            title = wx.StaticText(panel, label=APP_NAME)
            font = title.GetFont()
            font.SetPointSize(font.GetPointSize() + 3)
            font.SetWeight(wx.FONTWEIGHT_BOLD)
            title.SetFont(font)
            root.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            title_en = wx.StaticText(panel, label=APP_NAME_EN)
            root.Add(title_en, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.intro = intro = wx.StaticText(
                panel,
                label=(
                    "Выберите один или несколько документов. Конвертор извлечёт текст, "
                    "очистит его и создаст выбранный основной файл Брайля: русский BRL "
                    "для русского кода или стандартный BRF. Очищенный TXT и TXT для "
                    "встроенного переводчика можно дополнительно включить флажками. "
                    "Исходные файлы не изменяются."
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
            out_label = wx.StaticText(panel, label="Папка резу&льтата:")
            self.output_ctrl = wx.TextCtrl(
                panel, value=str(self._out_dir), name="Папка результата"
            )
            self.choose_output_btn = wx.Button(panel, label="Вы&брать…")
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
                params_parent, label="Разделять все &уровни заголовков, а не только верхний"
            )
            self.all_separators_check.SetValue(False)
            self.footnotes_check = wx.CheckBox(
                params_parent, label="&Сохранять сноски и примечания"
            )
            self.footnotes_check.SetValue(True)
            self.hyphenation_check = wx.CheckBox(
                params_parent, label="Переносить длинн&ые слова по слогам"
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
                params_parent, label="Добавлять о&главление"
            )
            self.toc_check.SetValue(True)
            self.page_numbers_check = wx.CheckBox(
                params_parent, label="&Нумеровать страницы"
            )
            self.page_numbers_check.SetValue(True)
            self.format_radio = wx.RadioBox(
                params_parent,
                label="Основной формат Брайля — выберите один",
                choices=[
                    "Русский BRL — по умолчанию: сразу готовые клетки для русского "
                    "брайлевского кода, переключать дисплей на US не нужно",
                    "Стандартный BRF — универсальный запасной вариант для кода US "
                    "и других устройств: в русском коде может читаться неверно",
                ],
                majorDimension=1,
                style=wx.RA_SPECIFY_COLS,
                name="Основной формат Брайля",
            )
            self.format_radio.SetSelection(0)
            params_box.Add(self.format_radio, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

            self.clean_text_check = wx.CheckBox(
                params_parent,
                label=(
                    "Дополнительно сохранить очищенный TXT — для поиска, синтеза "
                    "речи и архива, но не для чтения на дисплее"
                ),
            )
            self.clean_text_check.SetValue(False)
            self.emotion_text_check = wx.CheckBox(
                params_parent,
                label=(
                    "Дополнительно сохранить TXT для встроенного переводчика "
                    "eMotion — запасной вариант для чтения текста силами дисплея"
                ),
            )
            self.emotion_text_check.SetValue(False)
            self.overwrite_check = wx.CheckBox(
                params_parent, label="Разре&шить перезапись готовых файлов"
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
            self.convert_btn = wx.Button(panel, label="Созд&ать Брайль")
            self.convert_btn.SetMinSize((200, 38))
            self.smart_convert_btn = wx.Button(
                panel, label="&Исправить всю книгу и создать Брайль"
            )
            self.smart_convert_btn.SetMinSize((350, 38))
            self.cancel_btn = wx.Button(panel, label="Остано&вить")
            self.cancel_btn.SetMinSize((130, 38))
            self.open_folder_btn = wx.Button(panel, label="&Открыть папку с результатами")
            self.open_folder_btn.SetMinSize((240, 38))
            action_sizer.Add(self.convert_btn, 0, wx.RIGHT, 8)
            action_sizer.Add(self.smart_convert_btn, 0, wx.RIGHT, 8)
            action_sizer.Add(self.cancel_btn, 0, wx.RIGHT, 8)
            action_sizer.Add(self.open_folder_btn, 0)
            root.Add(action_sizer, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)

            self.status_label = wx.StaticText(panel, label="Файлы не выбраны.")
            root.Add(self.status_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
            self.gauge = wx.Gauge(panel, range=100, style=wx.GA_HORIZONTAL)
            self.gauge.SetName("Ход преобразования")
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
                ("overwrite", self.overwrite_check),
            ):
                if key in data:
                    widget.SetValue(bool(data[key]))
            # В старых настройках были отдельные флажки BRF/BRL и TXT были
            # включены. Новый выбор форматов и снятые по умолчанию TXT
            # применяем один раз, не перенося старый «зоопарк» форматов.
            if data.get("output_settings_revision") == _OUTPUT_SETTINGS_REVISION:
                if "output_clean_text" in data:
                    self.clean_text_check.SetValue(bool(data["output_clean_text"]))
                if "output_emotion_text" in data:
                    self.emotion_text_check.SetValue(bool(data["output_emotion_text"]))
                if data.get("braille_format") == BRAILLE_BRF:
                    self.format_radio.SetSelection(1)
                elif data.get("braille_format") == BRAILLE_RUSSIAN_BRL:
                    self.format_radio.SetSelection(0)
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
            data = load_settings()
            data.pop("output_russian_brl", None)
            data.pop("output_brf", None)
            data.pop("autofix_autorun", None)
            data.pop("autofix_before_convert", None)
            data.update({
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
                "output_settings_revision": _OUTPUT_SETTINGS_REVISION,
                "braille_format": (
                    BRAILLE_BRF if self.format_radio.GetSelection() == 1
                    else BRAILLE_RUSSIAN_BRL
                ),
                "output_clean_text": self.clean_text_check.GetValue(),
                "output_emotion_text": self.emotion_text_check.GetValue(),
                "overwrite": self.overwrite_check.GetValue(),
                "output_dir": self.output_ctrl.GetValue().strip(),
            })
            try:
                save_settings(data)
            except OSError:
                pass

        def _build_menu(self) -> None:
            menu_bar = wx.MenuBar()
            file_menu = wx.Menu()
            self.id_add_files = wx.NewIdRef()
            self.id_add_folder = wx.NewIdRef()
            self.id_transcode = wx.NewIdRef()
            self.id_exit = wx.NewIdRef()
            self.id_help = wx.NewIdRef()
            self.id_about = wx.NewIdRef()
            file_menu.Append(self.id_add_files, "Добавить файлы…\tCtrl+O")
            file_menu.Append(self.id_add_folder, "Добавить папку…\tCtrl+Shift+O")
            file_menu.Append(self.id_transcode, "Перекодировать готовый Брайль…")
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
            self.Bind(wx.EVT_MENU, lambda e: self._open_transcode(), id=self.id_transcode)
            self.Bind(wx.EVT_MENU, lambda e: self.Close(), id=self.id_exit)
            self.Bind(wx.EVT_MENU, lambda e: self._open_help(), id=self.id_help)
            self.Bind(wx.EVT_MENU, lambda e: self._about(), id=self.id_about)

        def _bind(self) -> None:
            self.add_files_btn.Bind(wx.EVT_BUTTON, lambda e: self._choose_files())
            self.add_folder_btn.Bind(wx.EVT_BUTTON, lambda e: self._choose_folder())
            self.clear_btn.Bind(wx.EVT_BUTTON, lambda e: self._clear_files())
            self.output_ctrl.Bind(wx.EVT_TEXT, self._on_output_changed)
            self.choose_output_btn.Bind(wx.EVT_BUTTON, lambda e: self._choose_output())
            self.convert_btn.Bind(wx.EVT_BUTTON, lambda e: self._convert())
            self.smart_convert_btn.Bind(wx.EVT_BUTTON, lambda e: self._smart_convert())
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
            self.smart_convert_btn.Enable(bool(self.inputs) and not self.busy)
            self.cancel_btn.Enable(self.busy)
            out_text = self.output_ctrl.GetValue().strip()
            open_folder_ready = False
            if out_text:
                try:
                    open_folder_ready = Path(out_text).expanduser().is_dir()
                except (OSError, ValueError):
                    open_folder_ready = False
            self.open_folder_btn.Enable(open_folder_ready and not self.busy)
            for widget in (
                self.add_files_btn, self.add_folder_btn, self.clear_btn,
                self.choose_output_btn, self.output_ctrl, self.width_spin,
                self.indent_spin, self.caps_radio, self.separators_check,
                self.all_separators_check, self.footnotes_check, self.hyphenation_check,
                self.emphasis_check, self.inline_footnotes_check, self.toc_check,
                self.page_numbers_check, self.page_lines_spin, self.format_radio,
                self.clean_text_check, self.emotion_text_check,
                self.overwrite_check,
            ):
                widget.Enable(not self.busy)
            self.all_separators_check.Enable(
                not self.busy and self.separators_check.GetValue()
            )
            menu_bar = self.GetMenuBar()
            if menu_bar is not None:
                for menu_id in (
                    self.id_add_files,
                    self.id_add_folder,
                    self.id_transcode,
                ):
                    item = menu_bar.FindItemById(menu_id)
                    if item is not None:
                        item.Enable(not self.busy)

        def _edit_selected_text(self) -> None:
            if self.busy:
                return
            row = self.file_list.GetFirstSelected()
            if row < 0 or row >= len(self.inputs):
                wx.MessageBox(
                    "Выберите один файл в списке, затем нажмите «Редактировать текст».",
                    "Редактирование текста",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                return
            path = self.inputs[row]
            try:
                with wx.BusyCursor():
                    if path in self.edited_documents:
                        blocks, warnings = self.edited_documents[path]
                        blocks = [
                            Block(
                                kind=b.kind,
                                text=b.text,
                                level=b.level,
                                emphasis=list(b.emphasis),
                            )
                            for b in blocks
                        ]
                        warnings = list(warnings)
                    else:
                        blocks, warnings = prepare_blocks(
                            path, self._collect_options()
                        )
            except ConversionError as exc:
                wx.MessageBox(
                    f"Не удалось извлечь текст из файла:\n{exc}",
                    "Ошибка редактирования",
                    wx.OK | wx.ICON_ERROR,
                    self,
                )
                return
            dialog = SimpleBlockEditorDialog(
                self,
                path,
                blocks,
                warnings,
            )
            result = dialog.ShowModal()
            if result == wx.ID_OK:
                new_blocks = dialog.get_blocks()
                if dialog.changed_any:
                    self.edited_documents[path] = (new_blocks, list(warnings))
                    self.file_list.SetItem(row, 1, "ожидает (текст изменён)")
                    self._log(
                        f"Правки текста файла {path.name} приняты; "
                        "при преобразовании будет использована изменённая версия."
                    )
                    try:
                        save_draft(path, new_blocks, warnings)
                        self._log(
                            "    черновик сохранён; он переживёт закрытие программы "
                            "до успешного преобразования."
                        )
                    except Exception as exc:
                        self._log(
                            f"    предупреждение: не удалось сохранить черновик: {exc}"
                        )
                        wx.MessageBox(
                            "Правки приняты в этой сессии, но не удалось "
                            f"сохранить их на диск:\n{exc}",
                            "Черновик не сохранён",
                            wx.OK | wx.ICON_WARNING,
                            self,
                        )
                    self._set_status(
                        f"Выбрано файлов: {len(self.inputs)}. "
                        "Есть изменённые тексты."
                    )
                self._apply_idle_state()
            dialog.Destroy()

        def _add_paths(self, paths: list[Path]) -> None:
            if self.busy:
                return
            added = 0
            skipped = 0
            restored = 0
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
                accepted: list[Path] = []
                for candidate in candidates:
                    if candidate in self.inputs:
                        skipped += 1
                        continue
                    if candidate.suffix.lower() not in SUPPORTED_EXTENSIONS:
                        try:
                            detect_format(candidate)
                        except Exception:
                            skipped += 1
                            continue
                    accepted.append(candidate)
                if not accepted:
                    continue
                if path.is_dir():
                    label = unique_folder_label(path, self._folder_labels)
                    self._folder_labels.add(label)
                    for candidate in accepted:
                        self.output_subdirs[candidate] = output_subdir(
                            path, candidate, label
                        )
                for candidate in accepted:
                    self.inputs.append(candidate)
                    row = self.file_list.InsertItem(self.file_list.GetItemCount(), str(candidate))
                    saved = load_draft(candidate)
                    if saved is not None:
                        self.edited_documents[candidate] = saved
                        self.file_list.SetItem(row, 1, "ожидает (сохранённые правки)")
                        restored += 1
                    else:
                        self.file_list.SetItem(row, 1, "ожидает")
                    added += 1
            self._log(
                f"Добавлено файлов: {added}."
                + (f" Пропущено: {skipped}." if skipped else "")
                + (
                    f" Восстановлено сохранённых черновиков: {restored}."
                    if restored
                    else ""
                )
            )
            self._set_status(f"Выбрано файлов: {len(self.inputs)}.")
            if added and self.file_list.GetFirstSelected() < 0:
                self.file_list.Select(0)
            self._apply_idle_state()
            if added:
                self.file_list.SetFocus()

        def _clear_files(self) -> None:
            if self.busy:
                return
            self.inputs.clear()
            self.file_list.DeleteAllItems()
            self.edited_documents.clear()
            self.output_subdirs.clear()
            self._folder_labels.clear()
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

        def _open_transcode(self) -> None:
            if self.busy:
                return
            from .gui_transcode import show_transcode_dialog

            raw = self.output_ctrl.GetValue().strip()
            show_transcode_dialog(self, wx, out_dir=raw or str(self._out_dir))

        def _on_separator_toggle(self, event) -> None:
            self.all_separators_check.Enable(
                not self.busy and self.separators_check.GetValue()
            )

        def _on_output_changed(self, event) -> None:
            text = self.output_ctrl.GetValue().strip()
            if text:
                try:
                    self._out_dir = Path(text).expanduser()
                except (OSError, ValueError):
                    pass
            self._apply_idle_state()
            if event is not None:
                event.Skip()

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
                f"{APP_NAME}\n{APP_NAME_EN}\n\n"
                f"Версия {__version__}\n\n"
                f"{APP_TAGLINE}.\n{APP_TAGLINE_EN}.\n\n"
                "Русский литературный Брайль: BRL для русского кода "
                "или стандартный BRF; проверка и редактирование текста.",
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
                braille_format=(
                    BRAILLE_BRF if self.format_radio.GetSelection() == 1
                    else BRAILLE_RUSSIAN_BRL
                ),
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

        def _ensure_smart_model_for_batch(self) -> bool:
            if model_is_installed():
                return True
            answer = wx.MessageBox(
                "Для полного исправления всей книги нужна локальная модель "
                "YandexGPT-5 Lite 8B. Она занимает около 4,6 ГБ и скачивается "
                "один раз с официального хранилища. После загрузки интернет не "
                "нужен, текст книги наружу не передаётся.\n\n"
                "Скачать модель сейчас? Без неё полное исправление не начнётся.\n\n"
                f"Лицензия: {SMART_MODEL_LICENSE_URL}",
                "Исправить всю книгу и создать Брайль",
                wx.YES_NO | wx.ICON_INFORMATION,
                self,
            )
            if answer != wx.YES:
                self._log("Полное исправление не запущено: модель не загружена.")
                return False
            progress = wx.ProgressDialog(
                "Загрузка умной модели", "Подготовка…", 1000, self,
                wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME | wx.PD_REMAINING_TIME,
            )
            cancel = threading.Event()

            def report(done: int, total: int) -> None:
                keep, _ = progress.Update(
                    min(1000, int(done * 1000 / max(1, total))),
                    f"Скачано {done / 1024**3:.2f} из {total / 1024**3:.2f} ГБ. "
                    "Можно остановить и продолжить позже.",
                )
                if not keep:
                    cancel.set()

            try:
                download_model(progress=report, cancel_event=cancel)
            except (SmartDownloadCancelled, SmartAssistError) as exc:
                progress.Destroy()
                self._log("Модель не загружена: " + str(exc))
                wx.MessageBox(str(exc), "Умная модель", wx.OK | wx.ICON_ERROR, self)
                return False
            progress.Destroy()
            self._log("Умная модель скачана и проверена.")
            return True

        def _smart_convert(self) -> None:
            if self.busy or self._model_checking:
                return
            if not self.inputs:
                self._convert(smart=True)
                return
            if not self._ensure_smart_model_for_batch():
                return
            self._model_checking = True
            self.smart_convert_btn.Disable()
            self._set_status("Проверяю обновление умной модели…")
            self._log("Проверяю обновление умной модели…")
            threading.Thread(target=self._model_update_worker, daemon=True).start()

        def _model_update_worker(self) -> None:
            release = None
            error = None
            try:
                release = check_model_update()
            except Exception as exc:
                error = str(exc)
            wx.CallAfter(self._after_model_update_check, release, error)

        def _install_model_update_with_progress(self, release) -> bool:
            progress = wx.ProgressDialog(
                "Обновление умной модели", "Подготовка…", 1000, self,
                wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME | wx.PD_REMAINING_TIME,
            )
            cancel = threading.Event()

            def report(done: int, total: int) -> None:
                keep, _ = progress.Update(
                    min(1000, int(done * 1000 / max(1, total))),
                    f"Скачано {done / 1024**3:.2f} из {total / 1024**3:.2f} ГБ. "
                    "Старая модель пока работает. Можно остановить и продолжить позже.",
                )
                if not keep:
                    cancel.set()

            try:
                install_model_update(
                    release, progress=report, cancel_event=cancel
                )
            except Exception as exc:
                progress.Destroy()
                self._log(
                    "Обновление модели не установлено: "
                    + str(exc) + " Старая проверенная модель сохранена."
                )
                return False
            progress.Destroy()
            self._log("Умная модель обновлена и проверена.")
            return True

        def _after_model_update_check(self, release, error) -> None:
            self._model_checking = False
            if self._closing:
                return
            self._apply_idle_state()
            if self.busy:
                return
            if error:
                self._log(
                    "Проверить обновление модели не удалось: " + error
                    + " Продолжаю с установленной версией."
                )
                self._convert(smart=True)
                return
            if release is None:
                self._log("Установленная умная модель актуальна.")
                self._convert(smart=True)
                return
            answer = wx.MessageBox(
                "Доступна новая версия умной модели.\n"
                f"Размер: {release.size / 1024**3:.2f} ГБ. "
                f"Версия: {release.revision[:12]}.\n\n"
                "Скачать и установить её сейчас? Старая модель продолжает работать "
                "до полной проверки новой. При отказе преобразование пойдёт со старой.",
                "Доступно обновление умной модели",
                wx.YES_NO | wx.ICON_INFORMATION,
                self,
            )
            if answer == wx.YES:
                self._install_model_update_with_progress(release)
            else:
                self._log("Обновление модели отложено. Использую старую версию.")
            self._convert(smart=True)

        def _convert(self, smart: bool = False) -> None:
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
            options = self._collect_options()
            if options.paragraph_indent >= options.width:
                wx.MessageBox(
                    "Абзацный отступ должен быть меньше ширины строки. "
                    f"Сейчас отступ {options.paragraph_indent}, "
                    f"ширина {options.width}. Уменьшите отступ или увеличьте ширину.",
                    "Параметры Брайля",
                    wx.OK | wx.ICON_INFORMATION,
                    self,
                )
                self.indent_spin.SetFocus()
                return
            self.cancel_event.clear()
            self.busy = True
            self._done_indices = set()
            for row in range(self.file_list.GetItemCount()):
                self.file_list.SetItem(row, 1, "в очереди")
            self.gauge.SetRange(len(self.inputs))
            self.gauge.SetValue(0)
            self._set_status(f"Обработка: 0 из {len(self.inputs)}.")
            self._log(
                ("Начало исправления всей книги и создания Брайля. "
                 if smart else "Начало создания Брайля. ")
                + f"Файлов: {len(self.inputs)}; папка результата: {self._out_dir}"
            )
            self._apply_idle_state()
            inputs = list(self.inputs)
            prepared = dict(self.edited_documents)
            relative_dirs = dict(self.output_subdirs)
            threading.Thread(
                target=self._worker,
                args=(
                    inputs,
                    self._out_dir,
                    options,
                    prepared,
                    relative_dirs,
                    True,
                    smart,
                ),
                daemon=True,
            ).start()

        def _preprocess_autofix(self, inputs, options, prepared, *, smart=False, engine=None):
            if smart:
                with LocalSmartEngine() as local_engine:
                    wx.CallAfter(
                        self._log,
                        "Вычисления умной модели: "
                        + local_engine.plan.description + ".",
                    )
                    return self._preprocess_autofix(
                        inputs, options, prepared, engine=local_engine
                    )
            try:
                checker = get_russian_spellchecker()
            except SpellcheckError as exc:
                wx.CallAfter(
                    self._log,
                    f"Автопроверка перед преобразованием недоступна: {exc}",
                )
                return prepared
            excluded_words = load_autofix_excluded_words()
            for index, path in enumerate(inputs, 1):
                if self.cancel_event.is_set():
                    break
                if path in prepared:
                    # Пользователь уже правил этот файл в редакторе; его
                    # решения (в том числе отмена автозамен) не перезаписываем.
                    continue
                wx.CallAfter(
                    self._set_status,
                    f"Автопроверка перед преобразованием: {index} из "
                    f"{len(inputs)} — {path.name}…",
                )
                try:
                    blocks, warnings = prepare_blocks(path, options)
                except ConversionError:
                    # Ошибку чтения покажет обычный конвейер преобразования.
                    continue
                fixed, report = auto_fix_blocks(
                    blocks,
                    checker,
                    cancel_event=self.cancel_event,
                    excluded_words=excluded_words,
                )
                if report.cancelled:
                    break
                text = (
                    f"Автопроверка {path.name}: исправлено "
                    f"{report.total_fixes} (механических: "
                    f"{report.mechanical_fixes}, по словарю: "
                    f"{report.spelling_fixes}); осталось замечаний: "
                    f"{report.remaining_total}, по словарю: "
                    f"{report.remaining_spelling}."
                )
                if report.spelling_autofix_skipped:
                    text += (
                        f" Словарные автозамены не применялись: "
                        f"{report.spelling_unknown_words} незнакомых слов — "
                        "больше безопасного порога 200."
                    )
                elif report.suggestion_limit_reached:
                    text += (
                        " Подбор словарных замен остановлен по лимиту времени."
                    )
                wx.CallAfter(self._log, text)
                if engine is not None:
                    wx.CallAfter(
                        self._set_status,
                        f"Умное исправление книги {index} из {len(inputs)}: {path.name}…",
                    )
                    smart_result = improve_blocks(
                        fixed,
                        spellchecker=checker,
                        engine=engine,
                        only_unknown=True,
                        full_text=True,
                        workers=1,
                        cancel_event=self.cancel_event,
                        progress=lambda done, total, name=path.name: wx.CallAfter(
                            self._set_status,
                            f"Умное исправление {name}: проверено абзацев {done} из {total}.",
                        ),
                    )
                    if self.cancel_event.is_set():
                        break
                    changed = sum(
                        1 for before, after in zip(fixed, smart_result.blocks)
                        if before.text != after.text
                    )
                    fixed = smart_result.blocks
                    wx.CallAfter(
                        self._log,
                        f"Умное исправление {path.name}: исправлено абзацев {changed}; "
                        f"не удалось автоматически исправить: {len(smart_result.uncertain)}."
                        + (
                            " Номера проблемных абзацев: "
                            + ", ".join(str(i + 1) for i in smart_result.uncertain[:20])
                            if smart_result.uncertain else ""
                        ),
                    )
                prepared[path] = (fixed, warnings)
            return prepared

        def _worker(
            self,
            inputs,
            out_dir,
            options,
            prepared=None,
            relative_dirs=None,
            auto_fix_before_convert=False,
            smart=False,
        ) -> None:
            try:
                if auto_fix_before_convert:
                    prepared = self._preprocess_autofix(
                        inputs, options, dict(prepared or {}), smart=smart
                    )
                if self.cancel_event.is_set():
                    results = []
                else:
                    results = convert_many(
                        inputs,
                        out_dir,
                        options=options,
                        cancel_event=self.cancel_event,
                        progress=lambda i, n, r: wx.CallAfter(self._on_result, i, n, r),
                        prepared_blocks=prepared,
                        relative_dirs=relative_dirs,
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
                if (
                    result.ok
                    and row < len(self.inputs)
                    and self.inputs[row] in self.edited_documents
                ):
                    self.file_list.SetItem(row, 1, "готово (изменённый текст)")
                    if not remove_draft(self.inputs[row]):
                        self._log(
                            "    предупреждение: не удалось удалить сохранённый черновик"
                        )
            if result.ok:
                self._log(f"[{index}/{total}] {result.input_path.name}: {result.message}")
                if result.brf_path:
                    self._log(f"    BRF: {result.brf_path}")
                if result.russian_brl_path:
                    self._log(f"    BRL для русского кода: {result.russian_brl_path}")
                if result.text_path:
                    self._log(f"    TXT: {result.text_path}")
                if result.emotion_path:
                    self._log(f"    TXT для встроенного переводчика eMotion: {result.emotion_path}")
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
            if self._closing:
                self._closing = False
                self.Destroy()
                return
            if processed or cancelled:
                # Не показываем итог только в MessageBox с кнопкой ОК:
                # экранный диктор может не прочитать его. Выводим итог в
                # журнал, переводим туда фокус и выделяем итоговую строку.
                if cancelled:
                    self._log(summary)
                content = self.log_ctrl.GetValue()
                pos = content.rfind(summary)
                self.log_ctrl.SetFocus()
                self.log_ctrl.SetSelection(pos if pos >= 0 else len(content), len(content))

        def _fatal(self, message: str) -> None:
            self.busy = False
            self._log("НЕПРЕДВИДЕННАЯ ОШИБКА: " + message)
            self._set_status("Произошла непредвиденная ошибка.")
            self._apply_idle_state()
            if self._closing:
                self._closing = False
                self.Destroy()
                return
            wx.MessageBox(message, "Ошибка преобразования", wx.OK | wx.ICON_ERROR, self)

        def _cancel(self) -> None:
            if not self.busy:
                return
            self.cancel_event.set()
            self.cancel_btn.Enable(False)
            self._set_status("Останавливаю после текущего шага…")
            self._log("Запрошена остановка после текущего шага.")

        def _on_close(self, event) -> None:
            if self.busy:
                if self._closing:
                    return
                answer = wx.MessageBox(
                    "Идёт преобразование. Остановить его и закрыть программу?",
                    "Подтверждение выхода",
                    wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                    self,
                )
                if answer != wx.YES:
                    return
                self._closing = True
                self.cancel_event.set()
                self.cancel_btn.Disable()
                self._set_status("Останавливаю преобразование перед закрытием…")
                self._log("Запрошена остановка перед закрытием программы.")
                return
            self._save_ui_settings()
            self.Destroy()

    class ConverterApp(wx.App):
        def OnInit(self) -> bool:
            self.SetAppName(APP_NAME_EN)
            self.SetAppDisplayName(APP_NAME)
            self.frame = ConverterFrame()
            self.SetTopWindow(self.frame)
            self.frame.Show()
            return True

    app = ConverterApp(False)
    app.MainLoop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
