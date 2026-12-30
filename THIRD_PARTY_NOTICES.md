# Сторонние компоненты и лицензии

Исходный код конвертора распространяется под лицензией GNU Affero General Public License v3.0 или более поздней. Полный текст — в файле `LICENSE`.

В состав комплекта входят следующие сторонние компоненты:

| Компонент | Назначение | Лицензия |
|---|---|---|
| liblouis 3.40.0 | Перевод русского литературного текста в Брайль | LGPL-2.1-or-later |
| PyMuPDF 1.28.2 | Извлечение текста из PDF | AGPL-3.0 или коммерческая лицензия Artifex |
| wxPython 4.4.0 | Графический интерфейс Windows | LGPL-2.0-or-later с исключением WxWindows |
| python-docx 1.2.0 | Чтение DOCX | MIT |
| python-pptx 1.0.2 | Чтение PPTX | MIT |
| openpyxl 3.1.5 | Чтение XLSX | MIT |
| lxml 6.2.1 | Разбор XML, ODT, FB2 | BSD-3-Clause |
| Beautiful Soup 4.15.0 | Разбор HTML и EPUB | MIT |
| EbookLib 0.21 | Чтение EPUB | AGPL-3.0-or-later |
| striprtf 0.0.35 | Чтение RTF | BSD-3-Clause |
| charset-normalizer 3.5.3 | Определение кодировки текста | MIT |
| markdown-it-py 4.4.0 | Разбор Markdown | MIT |
| office-oxide 0.1.17 | Чтение старых DOC, XLS, PPT | MIT или Apache-2.0 |
| Pillow 13.0.0 | Значок и вспомогательная работа с изображениями | MIT-CMU |

Тексты лицензий liblouis находятся в `tools/liblouis/COPYING` и `tools/liblouis/COPYING.LESSER`. Лицензии Python-пакетов доступны в их подкаталогах `dist-info` внутри виртуального окружения разработчика и на сайтах проектов.

Ссылки:

- liblouis — https://github.com/liblouis/liblouis
- PyMuPDF — https://github.com/pymupdf/PyMuPDF
- wxPython — https://github.com/wxWidgets/wxPython
- office-oxide — https://pypi.org/project/office-oxide/
- EbookLib — https://github.com/aerkalov/ebooklib

Компоненты используются без изменений. Исходный код конвертора открыт; при распространении бинарной сборки действуют условия AGPLv3.

