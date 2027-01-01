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
| spylls 0.1.7 | Проверка русской орфографии по словарю Hunspell | MPL-2.0 |
| pymorphy3 2.0.6 и pymorphy3-dicts-ru | Распознавание форм русских слов, снижение ложных срабатываний | MIT |
| DAWG2-Python 0.9.0 | Хранение словаря pymorphy3 | MIT |
| Русский словарь Hunspell ru_RU | Морфологический словарь русского языка | BSD-подобная лицензия Александра И. Лебедева |

Тексты лицензий liblouis находятся в `tools/liblouis/COPYING` и `tools/liblouis/COPYING.LESSER`. Лицензии Python-пакетов доступны в их подкаталогах `dist-info` внутри виртуального окружения разработчика и на сайтах проектов.

Ссылки:

- liblouis — https://github.com/liblouis/liblouis
- PyMuPDF — https://github.com/pymupdf/PyMuPDF
- wxPython — https://github.com/wxWidgets/wxPython
- office-oxide — https://pypi.org/project/office-oxide/
- EbookLib — https://github.com/aerkalov/ebooklib
- spylls — https://github.com/zverok/spylls
- pymorphy3 — https://github.com/no-plagiarism/pymorphy3
- русский словарь ru_RU — https://github.com/LibreOffice/dictionaries/tree/master/ru_RU

Тексты лицензий spylls, pymorphy3, pymorphy3-dicts-ru, DAWG2-Python и русского словаря находятся в `assets/dictionaries/` (`LICENSE-MPL-2.0-spylls.txt`, `LICENSE-pymorphy3.txt`, `LICENSE-pymorphy3-dicts-ru.txt`, `LICENSE-dawg2-python.txt`, `README_ru_RU.txt`). Словарь ru_RU и spylls используются без изменений.

Компоненты используются без изменений. Исходный код конвертора открыт; при распространении бинарной сборки действуют условия AGPLv3.

## Необязательный умный помощник

- **llama.cpp b13885** (MIT) — локальный запуск языковой модели; файлы движка находятся в `tools/llama/`, лицензия — `tools/llama/LICENSE-llama.cpp.txt`.
- **YandexGPT-5-Lite-8B-Instruct-GGUF**, ревизия `9fe287d2f512503046bb008aed350f2b4bbb903d` (лицензионное соглашение YandexGPT-5-Lite-8B, Copyright (c) 2025 ООО «ЯНДЕКС»). Веса модели в комплект не входят и скачиваются пользователем отдельно по явной команде. Текст соглашения — `assets/YandexGPT-5-Lite-8B-LICENSE.txt`; источник — https://huggingface.co/yandex/YandexGPT-5-Lite-8B-instruct-GGUF. Без загруженной модели основные функции программы работают как обычно.

## Таблицы ГОСТ-кодировки, Logos и «Чтения»

Файл `src/brf_converter/gost_table.py` содержит 222 фактические пары
«символ CP866 — клетка Брайля» для ГОСТ Р 58511-2019. Они воспроизводят
таблицу `data/gost.json` проекта Braille Encoding Converter
(https://github.com/Futyn-Maker/brlc-converter, автор Андрей Якубой,
версия 2026.09.30). Отдельная лицензия у этого репозитория не указана;
исходный код brlc-converter не заимствован, указаны автор и источник
фактических данных.

Файл `src/brf_converter/logos_table.py` содержит 161 фактическую пару
«символ CP866 — клетка Брайля» для кодировки Logos. Они воспроизводят
таблицу `data/logos.json` того же проекта Braille Encoding Converter
(автор Андрей Якубой, версия 2026.09.30); условия и указание авторства
те же.

Файл `src/brf_converter/chtenie_table.py` содержит 222 фактические пары
«символ CP866 — клетка Брайля» для кодировки издательства «Чтение» ВОС.
Они воспроизводят таблицу `data/chtenie.json` того же проекта Braille
Encoding Converter (автор Андрей Якубой, версия 2026.09.30); условия и
указание авторства те же.

## Частотный список русских слов

Файл `assets/ru_frequency_50k.txt` — список 50 000 русских слов с частотами
FrequencyWords (список `content/2018/ru/ru_50k.txt`, автор Hermit Dave,
https://github.com/hermitdave/FrequencyWords). Источник частот — корпус
OpenSubtitles 2018 (https://opus.nlpl.eu/OpenSubtitles2018.php). Содержимое
списка распространяется по лицензии Creative Commons Attribution-ShareAlike
4.0: https://creativecommons.org/licenses/by-sa/4.0/ . Список используется
без изменений как дополнительный фильтр орфографической автозамены: замена
допускается только на частое словарное слово. Лицензия на код репозитория
FrequencyWords (MIT) не относится к самим данным списка.
