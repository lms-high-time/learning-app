# Copyright (c) 2026, NikoMusaev and Contributors
# See license.txt

"""Обложка курса (learning-services#918): проверка файла, запись в поле
`image` курса и метод конвейера `set_course_cover`."""

import base64
import io
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from PIL import Image

from lms_frappe_app.agent_learning import course_cover as обложка
from lms_frappe_app.agent_learning import write_limits
from lms_frappe_app.agent_learning.errors import ЗАНЯТО, КУРС_НЕ_НАЙДЕН, Отказ
from lms_frappe_app.api import authoring
from lms_frappe_app.tests.sample_data import создать_курс, создать_пользователя, создать_ученика


def jpeg(цвет: str = "red", exif: bool = False, размер: tuple[int, int] = (8, 8)) -> bytes:
	"""Маленький настоящий JPEG; с `exif` — с описанием в EXIF."""
	картинка = Image.new("RGB", размер, цвет)
	буфер = io.BytesIO()
	if exif:
		метаданные = Image.Exif()
		метаданные[0x010E] = "cover"  # ImageDescription
		картинка.save(буфер, "JPEG", exif=метаданные.tobytes())
	else:
		картинка.save(буфер, "JPEG")
	return буфер.getvalue()


def в_base64(данные: bytes) -> str:
	return base64.b64encode(данные).decode()


class UnitTestПроверкаОбложки(UnitTestCase):
	def test_принимает_jpeg(self):
		данные = jpeg()
		for имя, содержимое, ожидаемое_имя in (
			("cover.jpg", в_base64(данные), "cover.jpg"),
			(" Cover.JPEG ", "data:image/jpeg;base64," + в_base64(данные), "Cover.JPEG"),
			("courses/hiring/cover.jpg", в_base64(данные), "cover.jpg"),
			("C:\\covers\\cover.jpg", в_base64(данные), "cover.jpg"),
			("Cover #1?.jpg", в_base64(данные), "Cover _1_.jpg"),
		):
			with self.subTest(имя):
				self.assertEqual(обложка.проверенная(имя, содержимое), (ожидаемое_имя, данные))

	def test_отказы(self):
		большая = b"\xff\xd8\xff\xe0" + b"\0" * обложка.ПРЕДЕЛ_БАЙТ
		целая = jpeg(размер=(64, 64))
		for случай, имя, содержимое, код in (
			("обрезанный JPEG", "cover.jpg", в_base64(целая[: len(целая) // 2]), обложка.НЕ_JPEG),
			(
				"подпись и конец JPEG, внутри мусор",
				"cover.jpg",
				в_base64(b"\xff\xd8\xff\xe0garbage\xff\xd9"),
				обложка.НЕ_JPEG,
			),
			("пусто", "cover.jpg", "", обложка.НЕ_JPEG),
			("битый base64", "cover.jpg", "не base64", обложка.НЕ_JPEG),
			("PNG под именем jpg", "cover.jpg", в_base64(b"\x89PNG\r\n\x1a\n" + b"\0" * 8), обложка.НЕ_JPEG),
			("JPEG под именем png", "cover.png", в_base64(jpeg()), обложка.НЕ_JPEG),
			("имя без расширения", "cover", в_base64(jpeg()), обложка.НЕ_JPEG),
			("больше предела", "cover.jpg", в_base64(большая), обложка.СЛИШКОМ_БОЛЬШАЯ),
		):
			with self.subTest(случай), self.assertRaises(Отказ) as отказ:
				обложка.проверенная(имя, содержимое)
			self.assertEqual(отказ.exception.код, код, случай)
		self.assertEqual(
			отказ.exception.подробности, {"limit": обложка.ПРЕДЕЛ_БАЙТ, "size": обложка.ПРЕДЕЛ_БАЙТ + 4}
		)

	def test_основа_имени(self):
		длинное = "к" * 150
		self.assertEqual(обложка.основа_имени("hiring#1"), "hiring_1")
		self.assertEqual(len(обложка.основа_имени(длинное)), обложка.ДЛИНА_ОСНОВЫ)
		self.assertNotEqual(обложка.основа_имени(длинное), обложка.основа_имени(длинное + "а"))

	def test_сторона_больше_предела(self):
		with self.assertRaises(Отказ) as отказ:
			обложка.проверенная("cover.jpg", в_base64(jpeg(размер=(обложка.ПРЕДЕЛ_СТОРОНЫ + 1, 2))))
		self.assertEqual(отказ.exception.код, обложка.СЛИШКОМ_БОЛЬШАЯ)
		self.assertEqual(
			отказ.exception.подробности,
			{"max_side": обложка.ПРЕДЕЛ_СТОРОНЫ, "width": обложка.ПРЕДЕЛ_СТОРОНЫ + 1, "height": 2},
		)


class IntegrationTestОбложкаКурса(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		self.суффикс = frappe.generate_hash(length=6)
		self.курс = создать_курс(f"Курс с обложкой {self.суффикс}")

	def файлы(self) -> list[dict]:
		return frappe.get_all(
			"File",
			filters={"attached_to_doctype": "LMS Course", "attached_to_name": self.курс},
			fields=["file_url", "is_private", "attached_to_field"],
		)

	def test_ставит_и_повтор_ничего_не_пишет(self):
		# Цвет — свой на прогон: такое же содержимое на сайте Frappe отдал бы
		# прежним файлом, и имени по курсу было бы не увидеть.
		цвет = tuple(int(self.суффикс[i : i + 2], 16) for i in (0, 2, 4))
		данные = jpeg(цвет)
		ответ = обложка.поставить(self.курс, "cover.jpg", данные)

		self.assertTrue(ответ["changed"])
		self.assertEqual(frappe.db.get_value("LMS Course", self.курс, "image"), ответ["image"])
		self.assertRegex(ответ["image"], rf"^/files/{self.курс}-[0-9a-f]{{10}}\.jpg$")
		self.assertEqual(
			self.файлы(), [{"file_url": ответ["image"], "is_private": 0, "attached_to_field": "image"}]
		)
		with self.subTest("тот же файл"):
			повтор = обложка.поставить(self.курс, "other-name.jpg", данные)
			self.assertEqual(повтор, {"course": self.курс, "image": ответ["image"], "changed": False})
			self.assertEqual(len(self.файлы()), 1)
		with self.subTest("файла на диске нет — пишется заново"):
			with patch("frappe.core.doctype.file.file.File.exists_on_disk", return_value=False):
				заново = обложка.поставить(self.курс, "cover.jpg", данные)
			self.assertTrue(заново["changed"])
		with self.subTest("другой файл"):
			замена = обложка.поставить(self.курс, "cover.jpg", jpeg("blue"))
			self.assertTrue(замена["changed"])
			self.assertNotEqual(замена["image"], ответ["image"])
			self.assertEqual(frappe.db.get_value("LMS Course", self.курс, "image"), замена["image"])

	def test_нет_строки_курса(self):
		"""`frappe.db.exists` отвечает «есть» на имя, равное названию доктайпа."""
		with self.assertRaises(Отказ) as отказ:
			обложка.поставить("LMS Course", "cover.jpg", jpeg())
		self.assertEqual(отказ.exception.код, КУРС_НЕ_НАЙДЕН)
		self.assertFalse(frappe.db.exists("File", {"attached_to_name": "LMS Course"}))

	def test_тот_же_файл_с_exif_при_снятии_exif(self):
		"""С настройкой сайта Frappe снимает EXIF, и отпечаток `File` — от снятого."""
		настройка = frappe.get_system_settings

		def снимать_exif(ключ):
			return 1 if ключ == "strip_exif_metadata_from_uploaded_images" else настройка(ключ)

		with patch("frappe.get_system_settings", снимать_exif):
			первый = обложка.поставить(self.курс, "cover.jpg", jpeg(exif=True))
			повтор = обложка.поставить(self.курс, "cover.jpg", jpeg(exif=True))

		self.assertTrue(первый["changed"])
		self.assertFalse(повтор["changed"])
		with (
			self.subTest("пересжатая тяжелее предела"),
			patch("frappe.get_system_settings", снимать_exif),
			patch.object(
				обложка, "strip_exif_data", return_value=b"\xff\xd8\xff" + b"\0" * обложка.ПРЕДЕЛ_БАЙТ
			),
			self.assertRaises(Отказ) as отказ,
		):
			обложка.поставить(self.курс, "cover.jpg", jpeg("green", exif=True))
		self.assertEqual(отказ.exception.код, обложка.СЛИШКОМ_БОЛЬШАЯ)
		self.assertEqual(frappe.db.get_value("LMS Course", self.курс, "image"), первый["image"])

	def test_метод_публикатора(self):
		frappe.set_user(
			создать_пользователя(f"cover-bot-{self.суффикс}@example.com", authoring.РОЛЬ_ПУБЛИКАТОРА)
		)

		# Квота места ученическая: обложку конвейера она не считает.
		with patch.object(write_limits, "проверить_квоту", side_effect=AssertionError("квота посчитана")):
			ответ = authoring.set_course_cover(
				course=self.курс, file_name="cover.jpg", content=в_base64(jpeg())
			)

		self.assertTrue(ответ["ok"], ответ)
		self.assertEqual(ответ["data"]["course"], self.курс)
		self.assertTrue(ответ["data"]["changed"])
		for случай, вызов, код in (
			(
				"нет курса",
				lambda: authoring.set_course_cover(
					course=f"нет-{self.суффикс}", file_name="cover.jpg", content=в_base64(jpeg())
				),
				КУРС_НЕ_НАЙДЕН,
			),
			(
				"курс меняет другой запрос",
				lambda: self.при_гонке(
					lambda: authoring.set_course_cover(
						course=self.курс, file_name="cover.jpg", content=в_base64(jpeg("blue"))
					)
				),
				ЗАНЯТО,
			),
			(
				"отказ проверки — кодом контракта",
				lambda: authoring.set_course_cover(course=self.курс, file_name="cover.jpg", content=""),
				обложка.НЕ_JPEG,
			),
		):
			with self.subTest(случай):
				отказ = вызов()
				self.assertFalse(отказ["ok"], отказ)
				self.assertEqual(отказ["error"]["code"], код, отказ)

	def при_гонке(self, вызов):
		with (
			patch.object(обложка, "поставить", side_effect=frappe.QueryDeadlockError("1213")),
			patch.object(frappe.db, "rollback") as откат,
		):
			ответ = вызов()
		откат.assert_called_once_with()
		return ответ

	def test_ученику_нельзя(self):
		frappe.set_user(создать_ученика(f"cover-pupil-{self.суффикс}@example.com"))
		with self.assertRaises(frappe.PermissionError):
			authoring.set_course_cover(course=self.курс, file_name="cover.jpg", content=в_base64(jpeg()))
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.get_value("LMS Course", self.курс, "image"))
