# Copyright (c) 2026, NikoMusaev and contributors
# For license information, please see license.txt

"""Документ наружу: markdown раздела и документа, книга Excel, лист для
предпросмотра и PDF.

Подписи выгрузки — «Не заполнено», лист «Поля» и его шапка, пометки листа —
на языке того, кто выгрузку получит (learning-services#767): страница
выгрузки — язык запроса, письмо ушедшему из команды — язык получателя
(`язык`). Названия документа, разделов и колонок — из схемы курса, как есть.
"""

from __future__ import annotations

import base64
import functools
import re
from datetime import date
from html import escape
from pathlib import Path

import frappe
from frappe import _

from lms_frappe_app import languages
from lms_frappe_app.agent_learning.artifacts.data import поля, строки
from lms_frappe_app.agent_learning.artifacts.fill import заполнен, непустые_строки
from lms_frappe_app.agent_learning.artifacts.schema import МНОГО

#: Контекст переводов шапки листа полей. `Why:` у `Fields`, `Section`, `Field`
#: и `Value` есть переводы Frappe и Learning, и общий ключ переопределил бы их
#: по всей платформе.
КОНТЕКСТ = "Document export"
#: Знаки, которых Excel не принимает в имени листа, и длина имени.
НЕЛЬЗЯ_В_ЛИСТЕ = re.compile(r"[\[\]:*?/\\]")
ДЛИНА_ЛИСТА = 31
#: Имя листа, которое Excel держит за собой: книгу с таким листом он не открывает.
ЗАНЯТОЕ_ИМЯ_ЛИСТА = "history"


def _текст(значение) -> str:
	"""Значение клетки или поля текстом. `Why:` движок пишет только текст, но
	данные, записанные раньше, могут хранить число или флажок."""
	return "" if значение is None else str(значение)


def markdown(раздел: dict, д: dict) -> str:
	"""Раздел текстом: у `many` — таблица с колонкой ID, у `one` — поля
	строками «Название: значение»; пустой раздел — пустая строка."""
	if раздел["rows"] == МНОГО:
		return _таблица(раздел["columns"], строки(раздел, д))
	значения = поля(раздел, д)
	return "\n".join(
		f"- {к['title']}: " + _текст(значения[к["key"]]).replace("\n", "\n  ")
		for к in раздел["columns"]
		if к["key"] in значения
	)


def _таблица(колонки: list[dict], ряды: list[dict]) -> str:
	if not ряды:
		return ""

	def клетка(значение) -> str:
		return _текст(значение).replace("|", "\\|").replace("\n", " ")

	шапка = ["ID", *(к["title"] for к in колонки)]
	линии = ["| " + " | ".join(клетка(ш) for ш in шапка) + " |", "|" + " --- |" * len(шапка)]
	for р in ряды:
		линии.append(
			"| " + " | ".join(клетка(р.get(к, "")) for к in ["id", *(к["key"] for к in колонки)]) + " |"
		)
	return "\n".join(линии)


def пустой_раздел(язык: str | None = None) -> str:
	"""Чем markdown документа отмечает пустой раздел — курсивом."""
	return "_{0}_".format(_("Not filled in.", lang=язык))


def лист_полей(язык: str | None = None) -> str:
	"""Лист книги с полями разделов `one`."""
	return _("Fields", lang=язык, context=КОНТЕКСТ)


def собрать_markdown(название: str, разделы: list[dict], д: dict, язык: str | None = None) -> str:
	"""Документ одним файлом: заголовок и разделы в порядке схемы."""
	части = [f"# {название}"]
	for раздел in разделы:
		части.append(f"## {раздел['title']}")
		части.append(markdown(раздел, д) or пустой_раздел(язык))
	return "\n\n".join(части) + "\n"


def книга_xlsx(разделы: list[dict], д: dict, язык: str | None = None) -> bytes:
	"""Документ книгой Excel: лист на раздел `many` и лист «Поля» с полями
	разделов `one` — на месте первого из них. Пустые клетки и поля — тоже в
	книге: её продолжают вести после курса.

	Текст, начатый с `=`, — и в клетке, и в шапке — остаётся текстом. `Why:`
	иначе Excel счёл бы его формулой и посчитал при открытии — текст ученика
	или автора исполнялся бы у того, кому передали книгу.
	"""
	import io

	from openpyxl import Workbook
	from openpyxl.styles import Alignment, Font, PatternFill
	from openpyxl.utils import get_column_letter

	книга = Workbook()
	книга.remove(книга.active)
	заливка = PatternFill("solid", fgColor="EEF2F6")
	занятые: set[str] = set()
	лист_с_полями = None

	def текстом(клетки) -> None:
		for клетка in клетки:
			if isinstance(клетка.value, str) and клетка.value.startswith("="):
				клетка.data_type = "s"

	def шапка(лист, названия: list[str], ширины: list[int]) -> None:
		лист.append(названия)
		текстом(лист[1])
		for клетка in лист[1]:
			клетка.font = Font(bold=True)
			клетка.fill = заливка
			клетка.alignment = Alignment(wrap_text=True, vertical="top")
		for номер, ширина in enumerate(ширины, start=1):
			лист.column_dimensions[get_column_letter(номер)].width = ширина
		лист.freeze_panes = "A2"

	def строка(лист, значения: list) -> None:
		лист.append([None if значение is None else _текст(значение) for значение in значения])
		текстом(лист[лист.max_row])
		for клетка in лист[лист.max_row]:
			клетка.alignment = Alignment(wrap_text=True, vertical="top")

	for раздел in разделы:
		if раздел["rows"] == МНОГО:
			лист = книга.create_sheet(_имя_листа(раздел["title"], занятые, язык))
			шапка(
				лист, ["ID", *(к["title"] for к in раздел["columns"])], [8, *(36 for _ in раздел["columns"])]
			)
			for р in строки(раздел, д):
				строка(лист, [р["id"], *(р.get(к["key"]) for к in раздел["columns"])])
			continue
		if лист_с_полями is None:
			лист_с_полями = книга.create_sheet(_имя_листа(лист_полей(язык), занятые, язык))
			шапка(
				лист_с_полями,
				[
					_("Section", lang=язык, context=КОНТЕКСТ),
					_("Field", lang=язык, context=КОНТЕКСТ),
					_("Value", lang=язык, context=КОНТЕКСТ),
				],
				[30, 36, 60],
			)
		значения = поля(раздел, д)
		for к in раздел["columns"]:
			строка(лист_с_полями, [раздел["title"], к["title"], значения.get(к["key"])])
	if not книга.worksheets:
		книга.create_sheet(лист_полей(язык))

	поток = io.BytesIO()
	книга.save(поток)
	return поток.getvalue()


def _имя_листа(название: str, занятые: set[str], язык: str | None = None) -> str:
	"""Имя листа Excel из названия раздела: без запрещённых знаков, не длиннее
	31 знака, не повторяется в книге (без учёта регистра, как сравнивает Excel)
	и не совпадает с именем, которое Excel держит за собой."""
	основа = НЕЛЬЗЯ_В_ЛИСТЕ.sub(" ", название or "").strip().strip("'") or _(
		"Section", lang=язык, context=КОНТЕКСТ
	)
	имя = основа[:ДЛИНА_ЛИСТА]
	номер = 1
	while имя.lower() in занятые or имя.lower() == ЗАНЯТОЕ_ИМЯ_ЛИСТА:
		номер += 1
		хвост = f" ({номер})"
		имя = основа[: ДЛИНА_ЛИСТА - len(хвост)] + хвост
	занятые.add(имя.lower())
	return имя


#: Поля страницы листа: `@page` — для печати из браузера, правило
#: `.print-format` — для wkhtmltopdf. `Why:` wkhtmltopdf не читает `@page
#: margin`, а поля, переданные `get_pdf` параметром, Frappe перекрывает своими
#: (15 мм сверху и снизу, когда у страницы нет `header-html` и `footer-html`).
#: Правило `.print-format` он читает в параметры wkhtmltopdf последним
#: (`frappe.utils.pdf.get_print_format_styles`); элементов с этим классом в
#: листе нет, браузеру правило ничего не меняет.
ПОЛЯ_СВЕРХУ, ПОЛЯ_СБОКУ = "20mm", "26mm"
#: Параметры wkhtmltopdf. `Why:` без размера Frappe взял бы его из Print
#: Settings сайта, а лист — A4.
ПАРАМЕТРЫ_PDF = {"page-size": "A4"}
#: Начертания Literata на листе: текст — 400, подписи и заголовки — 600.
НАЧЕРТАНИЯ = (400, 600)
#: Знаки файлов шрифта для экрана — наборы `cyrillic` и `latin` пакета
#: `@fontsource/literata`, из `latin-ext` — только знак рубля: браузер
#: скачивает только файл с нужными знаками.
ЗНАКИ_ШРИФТА = {
	"cyrillic": "U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116",
	"latin": "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, "
	"U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD",
	"latin-ext": "U+20BD",
}
#: Шрифты листа на экране: `woff2` из `public/fonts` по адресу ассетов.
#: `Why:` предпросмотр — `<iframe srcdoc>` с `allow-same-origin`: его адреса
#: считаются от страницы платформы, и шрифт приходит с того же сайта и из кэша.
ШРИФТЫ_ЭКРАНА = "".join(
	f'@font-face {{ font-family: "Literata"; font-style: normal; font-weight: {вес}; font-display: swap;\n'
	f"\tsrc: url('/assets/lms_frappe_app/fonts/literata-{набор}-{вес}-normal.woff2') format('woff2');\n"
	f"\tunicode-range: {знаки}; }}\n"
	for вес in НАЧЕРТАНИЯ
	for набор, знаки in ЗНАКИ_ШРИФТА.items()
)


@functools.cache
def шрифты_pdf() -> str:
	"""Шрифты листа для PDF: по файлу `woff` на начертание, внутри страницы
	(`data:`).

	`Why:` wkhtmltopdf — старый QtWebKit: `woff2` он не читает, а
	`unicode-range` не знает — из двух файлов одного начертания берёт один, и
	кириллица уходила в запасной шрифт. Поэтому знаки `ЗНАКИ_ШРИФТА` сведены в
	один файл (`fontTools.subset` по тем же диапазонам и `fontTools.merge` над
	`woff` того же пакета): в PDF Literata набирает те же знаки, что на
	экране. Путём к файлу шрифт
	не дать — `get_pdf` включает wkhtmltopdf `disable-local-file-access`, а
	адресом на сайт — значит ходить за ним по сети при каждой выгрузке.

	`src:` и `url(` — на разных строках. `Why:` `get_pdf` прогоняет HTML через
	`scrub_urls`, и её регулярка дописывает к `:url(…)` `!important`: правило
	`src` стало бы неверным, и шрифт бы молча пропал.
	"""
	каталог = Path(frappe.get_app_path("lms_frappe_app", "public", "fonts"))
	правила = []
	for вес in НАЧЕРТАНИЯ:
		файл = каталог / f"literata-cyrillic-latin-{вес}-normal.woff"
		данные = base64.b64encode(файл.read_bytes()).decode()
		правила.append(
			f'@font-face {{ font-family: "Literata"; font-style: normal; font-weight: {вес};\n'
			f"\tsrc:\n\t\turl(data:font/woff;base64,{данные}) format('woff'); }}\n"
		)
	return "".join(правила)


#: Стили листа — одни для предпросмотра на странице и для PDF (wkhtmltopdf
#: печатает лист с `print-media-type`, то есть по `@media print`). На экране —
#: лист шириной A4 с полями, на узком экране — по ширине. `Why:` движок PDF —
#: старый WebKit: без переменных CSS, grid и `gap`, поэтому стили простые.
#: Длинная ссылка без пробелов переносится (`word-wrap`), иначе её обрезал бы
#: край листа. Шрифт — Literata, как на странице документа; «DejaVu Serif» —
#: запасной, если файл шрифта не загрузится: он есть в образе, где собирается
#: PDF. Начертания шрифта — 400 и 600: у всего полужирного вес 600, иначе
#: браузер дорисовал бы жирный сам. Пометка «Черновик» — в одну строку: wkhtmltopdf
#: мерит ширину строчного блока чуть уже, чем рисует Literata, и переносил её.
#:
#: Колонка текста — 158 мм (A4 без полей `ПОЛЯ_СБОКУ`). Текст — 11,25/17,25 pt,
#: подпись — 9,75/13,5 pt, от подписи до ответа — 2,25 pt. `Why:` wkhtmltopdf
#: округляет кегль и интерлиньяж до целых пикселей (0,75 pt): 11,5/17 pt он
#: рисовал 11,25/16,5, 10 pt — 9,75. Кегль и интерлиньяж текста и подписи
#: кратны пикселю — на экране и в PDF они одни и те же.
#: Подпись (`dt`) и заголовки над первым длинным ответом (`.lead .heads`) —
#: строчные блоки нулевой ширины в начале первой строки ответа, разметку и
#: причину описывает `_пары`. Их `:after` — пустая строка с кеглем и интерлиньяжем
#: текста: по ней блок встаёт на базовую линию ответа, а над ней остаётся
#: подпись. `padding-top` у `:after` заголовков — высота подписи (13,5 pt) и
#: отступ до ответа (2,25 pt): подпись ложится между заголовком и ответом.
#: Отступ до заголовка раздела — у `section`, до заголовка записи — у обёртки
#: `group`: заголовки внутри строчного блока не делят отступ с соседями. На
#: узком экране страниц нет, и `lead` — обычные блоки: подпись в нём там
#: переносится, а не вылезает за край.
СТИЛЬ_ЛИСТА = f"""
@page {{ size: A4; margin: {ПОЛЯ_СВЕРХУ} {ПОЛЯ_СБОКУ}; }}
.print-format {{ margin-top: {ПОЛЯ_СВЕРХУ}; margin-bottom: {ПОЛЯ_СВЕРХУ}; margin-left: {ПОЛЯ_СБОКУ};
	margin-right: {ПОЛЯ_СБОКУ}; }}
html {{ background: #eceef1; }}
body {{ margin: 0; padding: 32px 16px; color: #1d2026;
	font: 11.25pt/17.25pt "Literata", "DejaVu Serif", Georgia, serif; }}
.sheet {{ box-sizing: border-box; width: 210mm; max-width: 100%; min-height: 297mm; margin: 0 auto;
	padding: {ПОЛЯ_СВЕРХУ} {ПОЛЯ_СБОКУ}; background: #fff; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.15);
	word-wrap: break-word; overflow-wrap: break-word; }}
.draft {{ display: inline-block; margin: 0 0 16px; padding: 2px 10px; border: 1px solid #c9a227;
	border-radius: 3px; background: #fdf6dc; color: #5c470d; font-size: 9pt; line-height: 1.5;
	white-space: nowrap; }}
h1, h2, h3 {{ font-weight: 600; }}
h1 {{ margin: 0; font-size: 20pt; line-height: 1.25; }}
.byline {{ margin: 6px 0 0; color: #5a606b; font-size: 10pt; line-height: 1.4; }}
.section {{ margin-top: 20pt; }}
.group {{ margin-top: 16pt; }}
h2 {{ margin: 0 0 8pt; padding-bottom: 3pt; border-bottom: 1px solid #d5d9df; font-size: 14pt;
	line-height: 1.3; }}
h3 {{ margin: 0 0 5pt; font-size: 1em; line-height: 1.35; white-space: pre-wrap; }}
dl {{ margin: 0; }}
.pair, .lead {{ margin-bottom: 9pt; }}
.keep {{ page-break-inside: avoid; }}
dt, .lead .heads {{ display: inline-block; width: 100%; margin-right: -100%; vertical-align: baseline; }}
dt {{ color: #5a606b; font-size: 9.75pt; line-height: 13.5pt; font-weight: 600; }}
dt:after, .lead .heads:after {{ content: "\\00a0"; display: block; font-size: 11.25pt;
	line-height: 17.25pt; font-weight: 400; }}
dt:after {{ padding-top: 2.25pt; }}
.lead .heads:after {{ padding-top: 15.75pt; }}
.lead dl, .lead .pair {{ display: inline; }}
.lead dt {{ white-space: nowrap; }}
dd {{ display: inline; margin: 0; white-space: pre-wrap; }}
.summary {{ margin-top: 18pt; padding: 12px 16px; border-left: 3px solid #9aa3af; background: #f5f6f8; }}
.summary h2 {{ padding: 0; border: 0; font-size: 1em; }}
.summary .pair:last-child {{ margin-bottom: 0; }}
.empty {{ color: #6b7079; font-style: italic; }}
.course {{ margin: 20pt 0 0; padding-top: 8px; border-top: 1px solid #d5d9df; color: #5a606b;
	font-size: 9pt; line-height: 1.4; }}
@media screen and (max-width: 640px) {{
	html {{ background: #fff; }}
	body {{ padding: 0; font-size: 16px; line-height: 24px; }}
	.sheet {{ width: auto; min-height: 0; padding: 18px 16px; box-shadow: none; }}
	dt:after, .lead .heads:after {{ font-size: 16px; line-height: 24px; }}
	.lead dl, .lead .pair, .lead .heads {{ display: block; }}
	.lead .heads {{ width: auto; margin-right: 0; }}
	.lead .heads:after {{ display: none; }}
	.lead dt {{ white-space: normal; }}
}}
@media print {{
	html {{ background: #fff; }}
	body {{ padding: 0; }}
	.sheet {{ width: auto; min-height: 0; padding: 0; box-shadow: none; }}
}}
"""


def _html(текст: str) -> str:
	"""Текст для листа: экранирован, и `=` и `(` — сущностями.

	`Why:` `get_pdf` Frappe прогоняет весь HTML через `scrub_urls`, а её
	регулярка ищет `src=…`, `href=…` и `:url(…)` и в тексте, не только в
	тегах: ответ «src=main.py» в PDF стал бы «src=https://<сайт>/main.py».
	Сущности рисуются теми же знаками, а регулярка их не узнаёт.
	"""
	return escape(текст).replace("=", "&#61;").replace("(", "&#40;")


def короткая_подпись(колонка: dict) -> str:
	"""Подпись ответа на листе: `short` колонки; без него — название до
	первого двоеточия, без двоеточия — название целиком.

	`Why:` на листе нет места вопросу целиком — «Тема: о чём договорились и
	почему» читается подписью «Тема» (дизайн learning-services#913, §5.2).
	"""
	if колонка.get("short"):
		return колонка["short"]
	return колонка["title"].split(":", 1)[0].strip() or колонка["title"]


def готов(разделы: list[dict], д: dict) -> bool:
	"""Готовы ли все разделы документа: раздел готов, когда заполнен
	(`fill.заполнен`) — тот же счёт, что у `filled` блока и `blocks_filled` в
	«Моих документах»."""
	return all(заполнен(р, д) for р in разделы)


def собрать_html(
	название: str,
	разделы: list[dict],
	д: dict,
	*,
	автор: str | None = None,
	дата: date | None = None,
	курс: str | None = None,
	коротко: list[dict] | None = None,
	язык: str | None = None,
	pdf: bool = False,
) -> str:
	"""Документ листом — самостоятельная страница HTML: одна и та же для
	предпросмотра и для PDF, чтобы адресат получил ровно то, что видел ученик.
	Расходится только то, откуда берётся шрифт: для PDF (`pdf`) он внутри
	страницы (`шрифты_pdf`), на экране — файлом с сайта (`ШРИФТЫ_ЭКРАНА`).

	Пока готовы не все разделы — пометка «Черновик», без счёта: адресату важно,
	что документ не окончен, а сколько разделов шаблона заполнено — нет
	(learning-services#963).
	Дальше название, автор и дата, «Коротко» (`коротко` схемы, если задано),
	заполненные разделы — только непустые ответы с короткими подписями
	(`короткая_подпись`) — и курс строкой внизу. Ни чипов, ни уроков: лист
	для того, кому документ пересылают, а не для учёбы.

	Раздела для себя (`private`) на листе нет — ни ответов, ни пунктов «Коротко»
	из него, ни следа в пометке «Черновик». `Why:` лист отправляют другому
	человеку, а в таком разделе то, чего ему видеть нельзя: в курсе о коммерческом
	предложении — цена, ниже которой ученик не уступит (learning-services#969).

	Всё, что пришло извне, — ответы, названия, подписи, имя автора —
	экранируется: лист показывают на странице платформы и печатают в PDF, и
	разметка в ответе осталась бы разметкой. Скриптов в листе нет, из внешних
	ресурсов — только файлы шрифта на экране.
	"""
	показать = [р for р in разделы if not р.get("private")]
	ключи = {р["key"] for р in показать}
	коротко = [п for п in коротко or [] if п["section"] in ключи]
	части = []
	if not готов(показать, д):
		части.append(f'<p class="draft">{_html(_("Draft", lang=язык, context=КОНТЕКСТ))}</p>')
	части.append(f"<header><h1>{_html(название or '')}</h1>")
	подпись = " · ".join(_html(ч) for ч in (автор, languages.дата(дата, язык)) if ч)
	if подпись:
		части.append(f'<p class="byline">{подпись}</p>')
	части.append("</header>")
	if коротко:
		части.append(_коротко_html(коротко, показать, д, язык))
	тело = [т for т in (_раздел_html(раздел, д, язык) for раздел in показать) if т]
	if not тело:
		пусто = (
			_("Not filled in.", lang=язык)
			if len(показать) == len(разделы)
			else _("What goes to the recipient isn't filled in yet.", lang=язык)
		)
		тело = [f'<p class="empty">{_html(пусто)}</p>']
	части += тело
	if курс:
		части.append(
			'<p class="course">{0}</p>'.format(
				_html(_("Course: {0}", lang=язык, context=КОНТЕКСТ).format(курс))
			)
		)
	return (
		"<!doctype html>\n"
		f'<html lang="{_html(languages.основной(язык))}">\n'
		'<head>\n<meta charset="utf-8">\n'
		'<meta name="viewport" content="width=device-width, initial-scale=1">\n'
		f"<title>{_html(название or '')}</title>\n"
		f"<style>{шрифты_pdf() if pdf else ШРИФТЫ_ЭКРАНА}{СТИЛЬ_ЛИСТА}</style>\n"
		"</head>\n<body>\n"
		'<article class="sheet">\n' + "\n".join(части) + "\n</article>\n</body>\n</html>\n"
	)


#: Сколько знаков ответа в строке листа (колонка 158 мм, Literata 11,25 pt) и
#: до скольких строк ответ не разрывается между страницами — оценка, не замер.
ЗНАКОВ_В_СТРОКЕ, СТРОК_ЦЕЛИКОМ = 65, 6
#: Сколько знаков подписи заведомо помещается в строку листа (9,75 pt, 600).
ЗНАКОВ_В_ПОДПИСИ = 60


def _короткий(ответ: str | None) -> bool:
	"""Помещается ли ответ в `СТРОК_ЦЕЛИКОМ` строк листа: строки абзацев по
	`ЗНАКОВ_В_СТРОКЕ` знаков, пустой абзац — строка."""
	if ответ is None:
		return True
	строк = sum(max(1, -(-len(абзац) // ЗНАКОВ_В_СТРОКЕ)) for абзац in ответ.split("\n"))
	return строк <= СТРОК_ЦЕЛИКОМ


def _пары(пары: list[tuple[str, str | None]], пусто: str = "", шапка: str = "") -> str:
	"""Пары «подпись — ответ» разметкой `dl`; ответ `None` — `пусто` тихим
	текстом. `шапка` — заголовки над парами: они держатся на одной странице с
	первым ответом (обёртка `group`).

	Подпись (`dt`) — строчный блок нулевой ширины в начале первой строки
	ответа (`dd` — строчный): строку wkhtmltopdf не разрывает, и подпись
	уходит на следующую страницу вместе с первой строкой ответа. Короткий
	ответ (`_короткий`) не разрывается и сам (`keep`). Длинный переносится по
	строкам: целиком он уезжал на следующую страницу и оставлял внизу
	предыдущей пустоту.

	Заголовки с коротким первым ответом — обёртка `keep`. С длинным —
	строчный блок `heads` в той же первой строке, что подпись (`lead`): иначе
	заголовок держался бы только с подписью, а ответ начинался бы на
	следующей странице. Подпись в `lead` — в одну строку: место под неё в
	`heads` — одна строка подписи. Поэтому подпись длиннее `ЗНАКОВ_В_ПОДПИСИ`
	(схема длину не ограничивает) идёт в обёртку `keep` и переносится: длинный
	первый ответ тогда уходит с заголовком целиком, как было до `lead`.

	`Why:` wkhtmltopdf (QtWebKit) не знает `page-break-after: avoid`,
	`orphans` и `widows`: заголовок и подпись оставались внизу страницы, а
	ответ уходил на следующую. Соблюдает он `page-break-inside: avoid` у
	блока и не рвёт строку.
	"""

	def пара(подпись: str, ответ: str | None) -> str:
		класс = "pair keep" if _короткий(ответ) else "pair"
		dd = f"<dd>{_html(ответ)}</dd>" if ответ is not None else f'<dd class="empty">{_html(пусто)}</dd>'
		return f'<div class="{класс}"><dt>{_html(подпись)}</dt>{dd}</div>'

	куски = [пара(подпись, ответ) for подпись, ответ in пары]
	if not шапка:
		return f"<dl>{''.join(куски)}</dl>" if куски else ""
	if not куски:
		return f'<div class="group keep">{шапка}</div>'
	хвост = f"<dl>{''.join(куски[1:])}</dl>" if len(куски) > 1 else ""
	подпись, ответ = пары[0]
	if _короткий(ответ) or len(подпись) > ЗНАКОВ_В_ПОДПИСИ:
		return f'<div class="group keep">{шапка}<dl>{куски[0]}</dl></div>{хвост}'
	return f'<div class="group lead"><div class="heads">{шапка}</div><dl>{куски[0]}</dl></div>{хвост}'


def _ответ(значение) -> str | None:
	"""Ответ листа текстом; пустой — `None`. Пробелы по краям обрезаются:
	у ответа перенос строк сохраняется (`pre-wrap`), и лишний отступ был бы виден."""
	текст = _текст(значение).strip()
	return текст or None


def _коротко_html(коротко: list[dict], разделы: list[dict], д: dict, язык: str | None) -> str:
	"""Блок «Коротко»: подпись пункта и значение колонки — у раздела `many` из
	первой записи, у раздела `one` его поле; пустое — «ещё не определено»."""
	по_ключам = {р["key"]: р for р in разделы}

	def значение(пункт: dict) -> str | None:
		раздел = по_ключам.get(пункт["section"])
		if раздел is None:
			return None
		if раздел["rows"] == МНОГО:
			записи = непустые_строки(раздел, д)
			return _ответ(записи[0].get(пункт["column"])) if записи else None
		return _ответ(поля(раздел, д).get(пункт["column"]))

	return '<section class="summary"><h2>{0}</h2>{1}</section>'.format(
		_html(_("In short", lang=язык)),
		_пары(
			[(пункт["label"], значение(пункт)) for пункт in коротко],
			_("not decided yet", lang=язык),
		),
	)


def _раздел_html(раздел: dict, д: dict, язык: str | None) -> str:
	"""Раздел листом; без ответов — пустая строка.

	`many` — каждая запись с заголовком `h3` (значение первой колонки, без
	него — «Запись N») и парами остальных непустых ответов; `one` — пары полей.
	"""
	колонки = раздел["columns"]
	h2 = f"<h2>{_html(раздел['title'] or '')}</h2>"
	if раздел["rows"] == МНОГО:
		записи: list[str] = []
		первая = колонки[0]["key"] if колонки else None
		for номер, запись in enumerate(непустые_строки(раздел, д), start=1):
			заголовок = _ответ(запись.get(первая))
			пары = [
				(короткая_подпись(к), _ответ(запись.get(к["key"])))
				for к in колонки
				if not (заголовок and к["key"] == первая)
			]
			h3 = "<h3>{0}</h3>".format(_html(заголовок or _("Record {0}", lang=язык).format(номер)))
			записи.append(_пары([п for п in пары if п[1] is not None], шапка=("" if записи else h2) + h3))
		тело = "".join(записи)
	else:
		значения = поля(раздел, д)
		пары = [(короткая_подпись(к), _ответ(значения.get(к["key"]))) for к in колонки]
		пары = [п for п in пары if п[1] is not None]
		тело = _пары(пары, шапка=h2) if пары else ""
	return f'<section class="section">{тело}</section>' if тело else ""
