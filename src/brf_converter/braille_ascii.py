from __future__ import annotations

"""Каноническая таблица Braille ASCII (North American Braille Computer Code).

Индекс символа в строке равен маске шеститочечной клетки: бит 0 — точка 1,
бит 1 — точка 2 и так далее до бита 5 — точки 6. Таблица совпадает с
``en-us-brf.dis`` из liblouis и с таблицей Braille ASCII, используемой
для BRF. Строчные латинские буквы в канонический набор не входят: некоторые
программы пишут их как синонимы, но при записи файла используются заглавные.
"""

BRAILLE_ASCII = " A1B'K2L@CIF/MSP\"E3H9O6R^DJG>NTQ,*5<-U8V.%[$+X!&;:4\\0Z7(_?W]#Y)="
BRAILLE_ASCII_CHARACTERS = frozenset(BRAILLE_ASCII)

if len(BRAILLE_ASCII) != 64 or len(BRAILLE_ASCII_CHARACTERS) != 64:
    raise RuntimeError("таблица Braille ASCII должна содержать 64 уникальных символа")
