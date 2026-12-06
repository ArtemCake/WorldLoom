# backend/app/modules/worlds/errors.py

"""Предметные ошибки миров без зависимости от HTTP."""


class WorldError(Exception):
	"""Базовая ошибка операций с миром."""


class WorldNotFound(WorldError):
	"""Мир отсутствует или недоступен актору."""


class WorldConflict(WorldError):
	"""Мир нельзя изменить или удалить из-за связанных данных."""


class WorldIncompatible(WorldError):
	"""Мир привязан к другой игровой системе."""
