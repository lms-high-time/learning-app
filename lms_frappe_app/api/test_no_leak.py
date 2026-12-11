# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Регрессия на утечку эталонов.

Прогоняет **все** методы контракта и ищет в ответах то, чего там быть не
может. Дёшево и ловит самый дорогой класс ошибок: утечка эталона обесценивает
серверный квиз целиком, а с ним и устойчивость схемы к пересказу директивы
агентом.

Проверка намеренно тупая — поиск подстрок по всему JSON. Умная проверка
пропустит поле, добавленное завтра.
"""

import json

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from lms_frappe_app.agent_learning import release_quiz
from lms_frappe_app.agent_learning.leak_guards import проверить_ответ
from lms_frappe_app.agent_learning.releases import service as релизы
from lms_frappe_app.agent_learning.runs import service as прохождения
from lms_frappe_app.tests.release_sample import пример_релиза, с_каталогом_компетенций
from lms_frappe_app.tests.sample_data import (
	добавить_в_организацию,
	зачислить,
	отметить_все_пункты,
	создать_домашку,
	создать_занятие,
	создать_курс,
	создать_менеджера,
	создать_организацию,
	создать_ученика,
	создать_урок,
	раздел,
	схема_документа,
)
from lms_frappe_app.api import manager, public, review, student


class TestLeakGuard(UnitTestCase):
	"""Проверка проверки: поля эталона релиза ловятся ключами на любой глубине."""

	def утечка(self, ответ, **параметры) -> bool:
		try:
			проверить_ответ(self, ответ, "проба", **параметры)
		except AssertionError:
			return True
		return False

	def test_эталон_ловится(self):
		for ответ, параметры in (
			({"data": {"question": {"correct": "V2"}}}, {}),
			({"data": [{"answers": {}}]}, {}),
			({"verdict": {"explanation": "Почему так"}}, {}),
			('[{"key": "S1", "correct": "V1"}]', {}),
			# Метка верного варианта булевым или числом — рядом с ключом, текстом, вариантами.
			({"options": [{"key": "V2", "correct": True}]}, {}),
			({"question": {"text": "Вопрос", "correct": 1, "total": 2}}, {}),
			({"verdict": {"key": "V1", "correct": True}}, {}),
			({"verdict": {"id": "V1", "correct": True}}, {}),
			({"next_question": {"id": "S2", "index": 2, "total": 5, "correct": 1}}, {}),
			# Число без `total` — не счёт, а номер варианта.
			({"correct": 2}, {}),
			({"verdict": {"correct": 2}}, {}),
			# Булево вне вердикта.
			({"next_question": {"correct": False}}, {}),
			# JSON, закодированный дважды.
			(json.dumps(json.dumps([{"key": "S1", "correct": "V1"}])), {}),
			({"state": json.dumps(json.dumps({"answers": {"S1": "V1"}}))}, {}),
			# Пояснение законно только у верного вердикта и в итоге сданной попытки.
			({"verdict": {"correct": False, "explanation": "Почему так"}}, {"кроме": ("explanation",)}),
			({"next_question": {"id": "S2", "explanation": "Почему так"}}, {"кроме": ("explanation",)}),
			(
				{"result": {"passed": False, "explanations": [{"id": "S1", "explanation": "Почему так"}]}},
				{"кроме": ("explanation",)},
			),
			({"explanations": [{"id": "S1", "explanation": "Почему так"}]}, {"кроме": ("explanation",)}),
		):
			with self.subTest(ответ=ответ, **параметры):
				self.assertTrue(self.утечка(ответ, **параметры))

	def test_вердикт_и_счёт_не_эталон(self):
		self.assertFalse(
			self.утечка(
				{
					"verdict": {"correct": False},
					"result": {
						"correct": 3,
						"total": 4,
						"objective_results": {"l-1-D1": {"correct": 1, "total": 2}},
					},
				}
			)
		)

	def test_законное_пояснение(self):
		for ответ in (
			{"verdict": {"correct": True, "explanation": "Почему так"}},
			{
				"result": {
					"passed": True,
					"explanations": [{"id": "S1", "text": "Вопрос", "explanation": "Почему так"}],
				}
			},
		):
			with self.subTest(ответ=ответ):
				self.assertFalse(self.утечка(ответ, кроме=("explanation",)))
				self.assertTrue(self.утечка(ответ), "без `кроме` пояснение — утечка")


	def test_формы_квиза_из_контракта_не_утечка(self):
		"""Примеры ответов `request_quiz` и `submit_answer` в CONTRACT.md — законные
		формы `correct` и пояснений: сторож их пропускает."""
		from lms_frappe_app.api.test_contract import КОНТРАКТ

		примеры = []
		метод = None
		блок: list[str] | None = None
		for строка in КОНТРАКТ.read_text(encoding="utf-8").splitlines():
			if строка.startswith("## "):
				квиз = ("request_quiz", "submit_answer")
				метод = next((м for м in квиз if f"student.{м}`" in строка), None)
			elif метод and строка.strip() == "```json":
				блок = []
			elif блок is not None and строка.strip() == "```":
				if '"ok": true' in (текст := "\n".join(блок)):
					примеры.append((метод, json.loads(текст)))
				блок = None
			elif блок is not None:
				блок.append(строка)
		self.assertEqual({м for м, _ in примеры}, {"request_quiz", "submit_answer"})
		for метод, ответ in примеры:
			with self.subTest(метод=метод, ответ=ответ):
				self.assertFalse(self.утечка(ответ, кроме=("explanation",)))


class IntegrationTestNoLeakOutsideQuiz(IntegrationTestCase):
	"""Методы вне квиза — ученика, руководителя, куратора — на курсе без
	релиза: ни структур Frappe, ни полей эталона. Квиз и закрытое из релиза —
	`IntegrationTestNoLeakRelease`."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)

		self.ученик = создать_ученика(f"leak-{суффикс}@example.com")
		self.урок = создать_урок(f"Урок {суффикс}")
		self.курс = frappe.db.get_value(
			"Course Chapter", frappe.db.get_value("Course Lesson", self.урок, "chapter"), "course"
		)

		self.организация = создать_организацию(f"Компания {суффикс}")
		добавить_в_организацию(self.ученик, self.организация)
		frappe.get_doc(
			{
				"doctype": "Course Allocation",
				"organization": self.организация,
				"course": self.курс,
				"deadline": "2026-12-31",
			}
		).insert(ignore_permissions=True)
		self.менеджер = создать_менеджера(f"leakmg-{суффикс}@example.com", self.организация)
		схема_документа(self.курс, "summary", "Резюме проекта", [раздел("goal", "Цель")])

	def проверить(self, что: str, ответ) -> str:
		"""Ответ без полей эталона и внутренностей Frappe."""
		return проверить_ответ(self, ответ, что)

	def test_методы_ученика_не_протекают(self):
		frappe.set_user(self.ученик)

		self.проверить("list_my_courses", student.list_my_courses())
		self.проверить("get_my_progress", student.get_my_progress())

		# Методы агента по уроку проверяет класс курса из релиза.
		занятие = создать_занятие(self.ученик, self.урок)
		self.проверить(
			"remember",
			student.remember(kind="fact", key="role", text="Руководитель отдела"),
		)
		self.проверить("my_notes", student.my_notes())
		self.проверить("my_profile", student.my_profile())
		self.проверить("my_profile", student.my_profile(summary=1))
		self.проверить("forget", student.forget(key="role"))
		self.проверить(
			"update_artifact",
			student.update_artifact(self.курс, "summary", "goal", fields={"goal": "Открыть кофейню"}),
		)
		self.проверить("artifact", student.artifact(self.курс))
		self.проверить("artifact", student.artifact(self.курс, "summary"))
		self.проверить("artifact_seen", student.artifact_seen(self.курс, "summary"))
		self.проверить(
			"save_chat_state",
			student.save_chat_state(занятие, json.dumps({"messages": []}), "1"),
		)
		self.проверить("chat_state", student.chat_state(занятие))
		self.проверить("count_lesson_turn", student.count_lesson_turn(занятие))
		self.проверить(
			"save_scenario_state",
			student.save_scenario_state("profile", json.dumps({"messages": []}), "1"),
		)
		self.проверить("scenario_state", student.scenario_state("profile"))
		self.проверить("count_scenario_turn", student.count_scenario_turn("profile"))
		self.проверить("reset_scenario_state", student.reset_scenario_state("profile"))

	def test_методы_руководителя_не_протекают(self):
		frappe.set_user(self.ученик)
		создать_занятие(self.ученик, self.урок)

		frappe.set_user(self.менеджер)

		self.проверить("org_report", manager.org_report())
		self.проверить("student_detail", manager.student_detail(self.ученик))

	def test_методы_куратора_не_протекают(self):
		"""Очередь и карточка домашки (learning-services#452): сдача, задание и
		журнал — без эталонов и структур Frappe."""
		создать_домашку(self.урок)
		frappe.set_user(self.ученик)
		сдача = student.submit_homework(lesson=self.урок, answer="Сделал")["data"]["submission"]["id"]

		frappe.set_user(self.менеджер)
		self.проверить("review.queue", review.queue())
		self.проверить("review.pending_count", review.pending_count())
		self.проверить("review.submission", review.submission(submission=сдача))
		self.проверить("review.send_back", review.send_back(submission=сдача, version=1, comment="Доделай"))


#: Тексты релиза, которых ученик и руководитель не видят: пояснения верных
#: ответов, пакет агента и карта курса (learning-services#500). Пояснение
#: приходит только к верному ответу и в итоге сданной попытки (F2,
#: learning-services#504) — их проверяют тесты квиза ниже.
ПОЯСНЕНИЕ_РЕЛИЗА = "Пояснение верного варианта из релиза"
ПОЯСНЕНИЕ_ВТОРОГО = "Пояснение второго вопроса из релиза"
ПАКЕТ_АГЕНТА = "Текст пакета агента из релиза"
#: Подсказка агенту по разделу документа — тоже пакет агента; отдаёт её только `start_lesson`.
ПОДСКАЗКА_РАЗДЕЛА = "Подсказка агенту по разделу из релиза"
КАРТА_КУРСА = "Текст карты курса из релиза"
#: Свидетельство агента к пункту прохождения: пункты — инструмент агента,
#: ученику и руководителю они не показываются (learning-services#504).
СВИДЕТЕЛЬСТВО = "Свидетельство агента к пункту прохождения"
СЛОВА_УЧЕНИКА = "Слова ученика в ответ на вопрос из релиза"
#: Подробности пункта из пакета агента — отдаёт только `lesson_item`.
ТЕКСТ_ПУНКТА = "Подробности пункта из пакета агента"
#: Схема урока (learning-services#644): описание — старту урока и
#: `lesson_diagram`, HTML — только `lesson_diagram`.
ОПИСАНИЕ_СХЕМЫ = "Описание схемы из пакета агента"
HTML_СХЕМЫ = "<p>HTML схемы из пакета агента</p>"
#: Признаки уровней компетенции (learning-services#807) — пакет агента, отдаёт только `start_lesson`.
ПРИЗНАКИ_КОМПЕТЕНЦИИ = "Признаки уровней компетенции из пакета агента"
#: Свидетельство карты компетенций (learning-services#810): тексты и исход — ученику в основании,
#: руководителю — никогда (только уровни); поля переноса не уходят и ученику.
ТЕКСТ_СВИДЕТЕЛЬСТВА_КОМПЕТЕНЦИИ = "Оценка свидетельства компетенции"
ПЕРЕНОС_КОМПЕТЕНЦИИ = "Чем новы условия переноса"
#: Всё закрытое из релиза и прохождения — одним списком на все проверки класса.
ЗАКРЫТОЕ_РЕЛИЗА = (
	ПОЯСНЕНИЕ_РЕЛИЗА,
	ПОЯСНЕНИЕ_ВТОРОГО,
	ПАКЕТ_АГЕНТА,
	ПОДСКАЗКА_РАЗДЕЛА,
	ТЕКСТ_ПУНКТА,
	ОПИСАНИЕ_СХЕМЫ,
	HTML_СХЕМЫ,
	ПРИЗНАКИ_КОМПЕТЕНЦИИ,
	КАРТА_КУРСА,
	СВИДЕТЕЛЬСТВО,
)
#: Пункты целей агента — ключи и названия: методы уровня целей урока (дерево
#: курса, карта, занятие урока, прогресс в заметке и документе, отчёт
#: руководителя) отдают цели без пунктов (learning-services#506).
ПУНКТЫ_РЕЛИЗА = (
	"term:T1",
	"l-1-D1/V1",
	"refute:M1",
	"Термин «пример»",
	"Выбор: «первый»",
	"Если проявится",
)
ВОПРОС_1, ВОПРОС_2 = "S1/l-1-D1", "S2/l-1-D1"
ПОПЫТКА = "Agent Quiz Attempt"
ОТВЕТ = "Agent Quiz Answer"
ПРОХОЖДЕНИЕ = "Agent Lesson Run"


class IntegrationTestNoLeakRelease(IntegrationTestCase):
	"""Курс из релиза: ответы квиза из индекса, пакет агента, карта и пункты
	прохождения не уходят ни в один ответ ученику и руководителю."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		суффикс = frappe.generate_hash(length=6)
		релиз = с_каталогом_компетенций(пример_релиза(f"leak-{суффикс}"))
		# Цели по компетенциям — у второго урока: в первом проверяется квиз, а урок с
		# картой квиза не открывает (learning-services#809).
		релиз["lessons"][1]["competencies"] = релиз["lessons"][0].pop("competencies")
		for урок in релиз["lessons"]:
			for ответ in урок["quiz"]["answers"].values():
				ответ["explanation"] = ПОЯСНЕНИЕ_РЕЛИЗА
		# Второй вопрос первого урока и порог 50: один неверный ответ из двух
		# сдаёт попытку — так видно, что пояснение к нему приходит в итоге.
		квиз = релиз["lessons"][0]["quiz"]
		квиз["pass_percentage"] = 50
		квиз["questions"].append(
			{
				"key": ВОПРОС_2,
				"objective": "l-1-D1",
				"text": "Второй вопрос",
				"options": [{"key": "V1", "text": "Первый"}, {"key": "V2", "text": "Второй"}],
			}
		)
		квиз["answers"][ВОПРОС_2] = {"correct": "V2", "explanation": ПОЯСНЕНИЕ_ВТОРОГО}
		релиз["agent"] = {
			"lessons": {
				"l-1": {
					"directive": ПАКЕТ_АГЕНТА,
					"items": {"term:T1": ТЕКСТ_ПУНКТА},
					"sections": {"log": ПОДСКАЗКА_РАЗДЕЛА},
					"diagrams": [
						{"key": "flow", "title": "Схема", "description": ОПИСАНИЕ_СХЕМЫ, "html": HTML_СХЕМЫ}
					],
				},
				"l-2": {"competencies": {"base-1": ПРИЗНАКИ_КОМПЕТЕНЦИИ}},
			}
		}
		релиз["map"] = {"nodes": [{"text": КАРТА_КУРСА}]}
		frappe.set_user("Administrator")
		self.релиз = релиз
		данные = релизы.опубликовать(релиз, None, "Administrator")
		self.курс = данные["course"]
		self.урок = frappe.db.get_value("Course Lesson", {"course": self.курс, "title": "Урок первый"})
		self.ученик = создать_ученика(f"leak-rel-{суффикс}@example.com")
		зачислить(self.ученик, self.урок)
		self.организация = создать_организацию(f"Релиз {суффикс}")
		добавить_в_организацию(self.ученик, self.организация)
		frappe.get_doc(
			{"doctype": "Course Allocation", "organization": self.организация, "course": self.курс}
		).insert(ignore_permissions=True)
		self.менеджер = создать_менеджера(f"leak-rel-mg-{суффикс}@example.com", self.организация)
		# Прохождение с отметкой: свидетельство не должно уйти ни в один ответ.
		self.run = прохождения.прохождение(self.ученик, self.курс, "l-1")
		прохождения.отметить(self.run.name, "term:T1", "done", СВИДЕТЕЛЬСТВО)
		# Затруднение по компетенции с текстами: руководителю — ни текстов, ни исхода.
		frappe.get_doc(
			{
				"doctype": "Agent Competency Event",
				"kind": "Evidence",
				"student": self.ученик,
				"course": self.курс,
				"lesson_key": "l-1",
				"competency": "base-1",
				"competency_version": 1,
				"outcome": "difficulty",
				"level": 2,
				"task": "Задание свидетельства компетенции",
				"student_action": "Действие ученика по компетенции",
				"assessment": ТЕКСТ_СВИДЕТЕЛЬСТВА_КОМПЕТЕНЦИИ,
				"transfer_difference": ПЕРЕНОС_КОМПЕТЕНЦИИ,
				"request_key": f"leak-{суффикс}",
			}
		).insert(ignore_permissions=True)

	def проверить(self, что: str, ответ, *ещё: str) -> str:
		return проверить_ответ(self, ответ, что, запрещённые_тексты=(*ЗАКРЫТОЕ_РЕЛИЗА, *ещё))

	def ответить(self, попытка: str, вопрос: str, вариант: str) -> dict:
		return release_quiz.ответить(попытка, вопрос, вариант, СЛОВА_УЧЕНИКА)

	def попытка(self) -> dict:
		return release_quiz.начать(self.run, создать_занятие(self.ученик, self.урок))

	def test_ученик_и_руководитель_не_видят_закрытого_из_релиза(self):
		frappe.set_user(self.ученик)
		self.проверить("list_my_courses", student.list_my_courses())
		self.проверить("get_my_progress", student.get_my_progress())
		self.проверить("course_outline", student.course_outline(self.курс), *ПУНКТЫ_РЕЛИЗА)
		self.проверить("course_map", public.course_map(course=self.курс), *ПУНКТЫ_РЕЛИЗА)
		self.проверить("lesson_session", student.lesson_session(self.урок), *ПУНКТЫ_РЕЛИЗА)
		урок = student.start_lesson(lesson=self.урок)
		self.assertTrue(урок["ok"], урок)
		# Пакет агента — только агентским методам, и старт отдаёт его урок
		# (learning-services#506); ответы, карта и свидетельство — никому.
		законные = (ПАКЕТ_АГЕНТА, ПОДСКАЗКА_РАЗДЕЛА, ОПИСАНИЕ_СХЕМЫ)
		выдано = проверить_ответ(
			self,
			урок,
			"start_lesson",
			запрещённые_тексты=tuple(т for т in ЗАКРЫТОЕ_РЕЛИЗА if т not in законные),
		)
		self.assertIn(ПАКЕТ_АГЕНТА, выдано)
		self.assertIn(ПОДСКАЗКА_РАЗДЕЛА, выдано)
		# Признаки уровней — старту урока с целями по компетенциям, и только ему.
		второй = frappe.db.get_value("Course Lesson", {"course": self.курс, "title": "Урок второй"})
		выдано = проверить_ответ(
			self,
			student.start_lesson(lesson=второй),
			"start_lesson второго урока",
			запрещённые_тексты=tuple(т for т in ЗАКРЫТОЕ_РЕЛИЗА if т != ПРИЗНАКИ_КОМПЕТЕНЦИИ),
		)
		self.assertIn(ПРИЗНАКИ_КОМПЕТЕНЦИИ, выдано)
		занятие = урок["data"]["session"]
		# Подробности пункта — тоже пакет агента, но только своего пункта.
		выдано = проверить_ответ(
			self,
			student.lesson_item(занятие, "term:T1"),
			"lesson_item",
			запрещённые_тексты=tuple(т for т in ЗАКРЫТОЕ_РЕЛИЗА if т != ТЕКСТ_ПУНКТА),
		)
		self.assertIn(ТЕКСТ_ПУНКТА, выдано)
		# Схема с HTML — только по ключу, своему окну.
		выдано = проверить_ответ(
			self,
			student.lesson_diagram(занятие, "flow"),
			"lesson_diagram",
			запрещённые_тексты=tuple(т for т in ЗАКРЫТОЕ_РЕЛИЗА if т not in (ОПИСАНИЕ_СХЕМЫ, HTML_СХЕМЫ)),
		)
		self.assertIn(HTML_СХЕМЫ, выдано)
		self.проверить("lesson_item", student.lesson_item(занятие, "l-1-D1/V1"))
		self.проверить(
			"mark_goal",
			student.mark_goal(занятие, "l-1-D1/V1", "done", СВИДЕТЕЛЬСТВО, resume_from="С примера ученика"),
		)
		# Посреди занятия: прогресс — цели урока, без пунктов.
		заметка = self.проверить(
			"remember", student.remember("observation", "pace", "Торопится", session=занятие), *ПУНКТЫ_РЕЛИЗА
		)
		self.assertIn("objectives_progress", заметка)
		документ = self.проверить(
			"update_artifact",
			student.update_artifact(self.курс, "notebook", "log", rows=[{"topic": "Встреча"}]),
			*ПУНКТЫ_РЕЛИЗА,
		)
		self.assertIn("objectives_progress", документ)
		self.проверить("lesson_session", student.lesson_session(self.урок), *ПУНКТЫ_РЕЛИЗА)
		квиз = student.request_quiz(занятие)
		self.assertNotIn("correct", self.проверить("request_quiz", квиз))
		попытка = квиз["data"]["attempt"]
		первый = student.submit_answer(попытка, ВОПРОС_1, "Второй", СЛОВА_УЧЕНИКА)
		self.assertEqual(первый["data"]["verdict"], {"correct": False})
		self.проверить("submit_answer", первый, СЛОВА_УЧЕНИКА)
		итог = student.submit_answer(попытка, ВОПРОС_2, "Первый", СЛОВА_УЧЕНИКА)
		self.assertFalse(итог["data"]["result"]["passed"])
		self.проверить("submit_answer", итог, СЛОВА_УЧЕНИКА)
		self.проверить(
			"update_artifact",
			student.update_artifact(self.курс, "notebook", "log", rows=[{"topic": "Первая встреча"}]),
		)
		self.проверить("artifact", student.artifact(self.курс))
		проверить_ответ(self, student.artifact(self.курс, "notebook"), "artifact", запрещённые_тексты=ЗАКРЫТОЕ_РЕЛИЗА)

		# Ученику — основание своими словами, но без полей переноса.
		self.проверить("my_competencies", student.my_competencies(course=self.курс), ПЕРЕНОС_КОМПЕТЕНЦИИ)

		frappe.set_user(self.менеджер)
		свидетельство = (ТЕКСТ_СВИДЕТЕЛЬСТВА_КОМПЕТЕНЦИИ, ПЕРЕНОС_КОМПЕТЕНЦИИ, "Действие ученика по компетенции", "difficulty")
		self.проверить("org_report", manager.org_report(), *свидетельство)
		отчёт = self.проверить(
			"student_detail", manager.student_detail(self.ученик), *ПУНКТЫ_РЕЛИЗА, *свидетельство
		)
		self.assertIn("Цель урока «Урок первый»", отчёт)

	def test_репорты_ученику_без_занятия_вопроса_и_владельца(self):
		"""Ученик видит свои репорты и их итог, но не внутреннюю привязку:
		занятие — устройство платформы, ключ вопроса квиза ученику ни о чём не
		говорит, а `owner` у перенесённого репорта — сотрудник."""
		frappe.set_user(self.ученик)
		занятие = создать_занятие(self.ученик, self.урок)
		репорт = student.report_issue(
			занятие, kind="quiz_question_issue", text="Вопрос двусмысленный", question=ВОПРОС_1
		)["data"]["report"]
		frappe.set_user("Administrator")
		frappe.get_doc("Agent Course Report", репорт).update(
			{"status": "Fixed", "resolution": "Переписали вопрос"}
		).save(ignore_permissions=True)
		frappe.set_user(self.ученик)
		запрещённые = (*ЗАКРЫТОЕ_РЕЛИЗА, ВОПРОС_1, занятие, "Administrator")

		мои = student.my_reports()
		проверить_ответ(self, мои, "my_reports", запрещённые_тексты=запрещённые)
		итоги = student.start_lesson(lesson=self.урок)["data"]["closed_reports"]
		проверить_ответ(self, итоги, "closed_reports", запрещённые_тексты=запрещённые)

		self.assertEqual([р["id"] for р in мои["data"]["reports"]], [репорт])
		self.assertEqual([р["id"] for р in итоги], [репорт])

	def test_снимок_и_ответ_не_называют_верного(self):
		"""Снимок попытки — без `correct`; неверный ответ — только `correct: false`,
		несданная попытка — без пояснений (F2)."""
		начало = self.попытка()
		попытка = начало["attempt"]

		снимок = frappe.db.get_value(ПОПЫТКА, попытка, "questions")
		self.assertNotIn("correct", снимок)
		self.проверить("снимок попытки", снимок)
		выдано = self.проверить("начало попытки", начало)
		self.assertNotIn("correct", выдано)

		первый = self.ответить(попытка, ВОПРОС_1, "Второй")
		self.assertEqual(первый["verdict"], {"correct": False})
		self.assertNotIn("correct", json.dumps(первый["next_question"], ensure_ascii=False))
		self.проверить("ответ на вопрос", первый)

		второй = self.ответить(попытка, ВОПРОС_2, "Первый")
		self.assertEqual(второй["verdict"], {"correct": False})
		self.assertFalse(второй["result"]["passed"])
		self.assertNotIn("explanations", второй["result"])
		self.проверить("итог несданной попытки", второй)

	def test_пояснение_к_неверному_только_в_итоге_сданной(self):
		"""F2: к верному ответу — сразу, к неверному — только в итоге сданной попытки."""
		попытка = self.попытка()["attempt"]

		неверный = self.ответить(попытка, ВОПРОС_1, "Второй")
		self.assertEqual(неверный["verdict"], {"correct": False})
		self.проверить("неверный ответ", неверный)

		верный = self.ответить(попытка, ВОПРОС_2, "Второй")
		self.assertEqual(верный["verdict"], {"correct": True, "explanation": ПОЯСНЕНИЕ_ВТОРОГО})
		итог = верный["result"]
		self.assertTrue(итог["passed"])
		self.assertEqual(
			[(п["id"], п["explanation"]) for п in итог["explanations"]], [(ВОПРОС_1, ПОЯСНЕНИЕ_РЕЛИЗА)]
		)
		# Оба пояснения здесь законны: к верному ответу и в итоге сданной попытки.
		законные = (ПОЯСНЕНИЕ_РЕЛИЗА, ПОЯСНЕНИЕ_ВТОРОГО)
		проверить_ответ(
			self,
			верный,
			"итог сданной попытки",
			запрещённые_тексты=tuple(т for т in ЗАКРЫТОЕ_РЕЛИЗА if т not in законные),
			кроме=("explanation",),
		)

	def test_верный_ответ_посреди_попытки_без_чужих_пояснений(self):
		"""Вердикт верного ответа несёт пояснение своего вопроса, а не других:
		попытка не закончена, итога и `explanations` нет."""
		попытка = self.попытка()["attempt"]

		верный = self.ответить(попытка, ВОПРОС_1, "Первый")

		self.assertEqual(верный["verdict"], {"correct": True, "explanation": ПОЯСНЕНИЕ_РЕЛИЗА})
		self.assertFalse(верный["attempt_finished"])
		self.assertNotIn("result", верный)
		проверить_ответ(
			self,
			верный,
			"верный ответ посреди попытки",
			запрещённые_тексты=tuple(т for т in ЗАКРЫТОЕ_РЕЛИЗА if т != ПОЯСНЕНИЕ_РЕЛИЗА),
			кроме=("explanation",),
		)

	def test_аннулированная_в_гонке_попытка_без_эталона(self):
		"""Попытка, заведённая в гонке с публикацией: новый `request_quiz` с
		`previous_attempt_cancelled` и ответ в аннулированную — без верного
		варианта и пояснений."""
		занятие = создать_занятие(self.ученик, self.урок, run=self.run.name)
		отметить_все_пункты(self.run.name, занятие)
		frappe.set_user(self.ученик)
		прежняя = student.request_quiz(занятие)["data"]["attempt"]
		frappe.set_user("Administrator")
		действовал = frappe.db.get_value("LMS Course", self.курс, "active_release")
		self.релиз["course"]["title"] = "Курс, второе издание"
		релизы.опубликовать(self.релиз, None, "Administrator")
		frappe.db.set_value(ПОПЫТКА, прежняя, "release", действовал)
		frappe.set_user(self.ученик)

		новая = student.request_quiz(занятие)
		отказ = student.submit_answer(прежняя, ВОПРОС_1, "Первый", СЛОВА_УЧЕНИКА)

		self.assertEqual(новая["data"]["previous_attempt_cancelled"]["attempt"], прежняя)
		self.assertNotIn("correct", self.проверить("request_quiz после гонки", новая))
		self.assertEqual(отказ["error"]["code"], "quiz_attempt_cancelled")
		self.проверить("ответ в аннулированную попытку", отказ, СЛОВА_УЧЕНИКА)

	def test_прохождение_не_читают_ученик_и_руководитель(self):
		for кто in (self.ученик, self.менеджер):
			frappe.set_user(кто)
			self.assertFalse(frappe.has_permission(ПРОХОЖДЕНИЕ, "read", doc=self.run.name), кто)
			with self.assertRaises(frappe.PermissionError, msg=кто):
				frappe.get_list(ПРОХОЖДЕНИЕ, fields=["name"])
			for строки in ("Agent Lesson Run Goal", "Agent Lesson Run Objective"):
				with self.assertRaises(frappe.PermissionError, msg=f"{кто}: {строки}"):
					frappe.get_list(строки, parent_doctype=ПРОХОЖДЕНИЕ, fields=["name"])

	def test_источник_засчёта_не_видит_руководитель(self):
		"""Засчёт цели из личного курса (learning-services#827): событие журнала занятия своего
		пространства руководитель читает, а курс и уровень засчитанного свидетельства — ни
		ссылочными полями списка, ни через `/api/resource`. Frappe поля ссылки на доктайп без
		права чтения из выборки молча убирает; отказ правами тоже годится."""
		личный = создать_курс(f"Личный {frappe.generate_hash(length=6)}")
		источник = frappe.get_doc(
			{
				"doctype": "Agent Competency Event",
				"kind": "Evidence",
				"student": self.ученик,
				"course": личный,
				"lesson_key": "l-1",
				"competency": "base-1",
				"competency_version": 1,
				"outcome": "confirmed",
				"level": 3,
				"task": "Задание",
				"student_action": "Сделал",
				"assessment": "Следует",
				"request_key": f"leak-src-{frappe.generate_hash(length=6)}",
			}
		).insert(ignore_permissions=True)
		занятие = создать_занятие(self.ученик, self.урок)
		frappe.db.set_value("Agent Learning Session", занятие, "organization", self.организация)
		событие = frappe.get_doc(
			{
				"doctype": "Agent Session Event",
				"session": занятие,
				"kind": "Goal Credited",
				"note": "base-1 не ниже 2: засчитано ранее",
				"credited_by": источник.name,
				"competency": "base-1",
				"target": 2,
			}
		).insert(ignore_permissions=True)

		frappe.set_user(self.менеджер)
		self.assertTrue(frappe.has_permission("Agent Session Event", "read", doc=событие.name))
		self.assertFalse(frappe.has_permission("Agent Competency Event", "read", doc=источник.name))
		поля = ["name", "credited_by.course", "credited_by.level"]
		for путь, список in (
			("get_list", lambda: frappe.get_list("Agent Session Event", filters={"session": занятие}, fields=поля)),
			(
				"/api/resource",
				lambda: frappe.client.get_list(
					"Agent Session Event", filters={"session": занятие}, fields=поля
				),
			),
		):
			with self.subTest(путь):
				try:
					строки = список()
				except frappe.PermissionError:
					continue
				текст = json.dumps(строки, default=str)
				self.assertNotIn(личный, текст)
				self.assertFalse(
					any(с.get("level") or с.get("credited_by.level") for с in строки), строки
				)

	def test_ответы_попытки_по_релизу_не_читает_руководитель(self):
		"""Итог попытки руководителю виден, ответы — нет: в записи ответа лежит эталон."""
		попытка = self.попытка()["attempt"]
		self.ответить(попытка, ВОПРОС_1, "Первый")
		[ответ] = frappe.get_all(ОТВЕТ, filters={"attempt": попытка}, pluck="name")

		frappe.set_user(self.менеджер)
		self.assertTrue(frappe.has_permission(ПОПЫТКА, "read", doc=попытка), "попытка сотрудника видна")
		self.assertFalse(frappe.has_permission(ОТВЕТ, "read", doc=ответ))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_list(ОТВЕТ, filters={"attempt": попытка}, fields=["question_key", "is_correct"])
		self.проверить("student_detail", manager.student_detail(self.ученик), СЛОВА_УЧЕНИКА)
		self.проверить("org_report", manager.org_report(), СЛОВА_УЧЕНИКА)
