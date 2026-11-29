# backend/app/core/errors.py

"""Общие прикладные исключения.

Модуль не зависит от FastAPI, SQLAlchemy, настроек или журналирования.

Сообщения предназначены для описания ожидаемых отказов.
В них нельзя включать пароли, токены, SQL и другие внутренние данные.
"""
from typing import ClassVar


class AppError(Exception):
	"""Базовый класс ожидаемых прикладных ошибок.

	code — стабильное обозначение категории ошибки.
	message — понятное описание конкретного отказа.

	Преобразование в HTTP-ответ выполняется отдельно, в веб-слое.
	"""

	code: ClassVar[str] = "application_error"
	default_message: ClassVar[str] = "Не удалось выполнить операцию."

	def __init__(self, message: str | None = None) -> None:
		self.message = (
			self.default_message
			if message is None
			else message
		)

		super().__init__(self.message)
