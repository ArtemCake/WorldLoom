# backend/app/modules/rules/services/books/book_draft_commands.py

"""Преобразования общего книжного черновика без записи в БД."""

from copy import deepcopy
from backend.app.modules.rules.schemas.books import book_draft_content as contracts
from backend.app.modules.rules.schemas.books.books import BookContent

def read_book_draft_content(value: BookContent | dict) -> contracts.BookDraftContent:
	"""Прочитать новый формат либо явно преобразовать содержание прежнего формата."""

	if isinstance(value, BookContent):
		payload = value.model_dump(mode="python")
	elif isinstance(value, dict):
		payload = deepcopy(value)
	else:
		raise TypeError("Передано неподдерживаемое содержание книги")

	version = payload.get("schema_version")

	if type(version) is not int:
		raise ValueError("Версия содержания должна быть указана целым числом")

	if version == 1:
		previous = BookContent.model_validate(payload)
		payload = previous.model_dump(mode="python")
		payload["schema_version"] = 2
	elif version != 2:
		raise ValueError("Неподдерживаемая версия содержания книги")

	return contracts.BookDraftContent.model_validate(payload)