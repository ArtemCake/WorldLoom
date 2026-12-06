# backend/app/modules/game_systems/errors.py

"""Предметные ошибки игровых систем без зависимости от HTTP."""

MAX_VALIDATION_REASON_LENGTH = 300


def validation_reason(error: Exception) -> str:
	"""Свернуть причину проверки правил в одну строку для ответа автору.

	Движок правил перечисляет спорные коды прямо в тексте ValueError
	(цикл зависимостей, неизвестный ресурс, недопустимый макcимум), и эти
	коды принадлежат самому автору, поэтому причина безопасна для показа
	и без неё отказ публикации неразбираем.
	"""
	lines = [line.strip() for line in str(error).splitlines() if line.strip()]
	reason = "; ".join(lines) if lines else "причина не указана"

	if len(reason) > MAX_VALIDATION_REASON_LENGTH:
		reason = reason[:MAX_VALIDATION_REASON_LENGTH - 1].rstrip() + "…"

	return reason

class GameSystemError(Exception):
	"""Базовая ошибка операций с игровой системой."""

class GameSystemNotFound(GameSystemError):
	"""Система или запрошенная публикация недоступна."""

class GameSystemAccessDenied(GameSystemError):
	"""Система видима актору, но запрошенная операция ей не разрешена."""

class GameSystemAccessGrantError(GameSystemError):
	"""Нельзя выдать или снять делегированную роль."""

class GameSystemRulesConflict(GameSystemError):
	"""Состояние системы не соответствует ожидаемому."""

class GameSystemDeletionBlocked(GameSystemRulesConflict):
	"""Удаление блокируют связанные данные; содержат перечень связей."""

	def __init__(self, message: str, blockers: tuple[str, ...]) -> None:
		super().__init__(message)
		self.blockers = blockers

class InvalidGameSystemRules(GameSystemError):
	"""Переданный профиль правил недопустим."""

class GameSystemRulesStorageError(GameSystemError):
	"""Сохранённые правила не соответствуют поддерживаемому формату."""