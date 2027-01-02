# backend/app/modules/auth/errors.py

"""Прикладные ошибки авторизации без привязки к HTTP."""

from backend.app.core.errors import AppError


class AuthError(AppError):
	"""Базовая ошибка операции авторизации."""

	code = "auth_error"
	default_message = "Не удалось выполнить авторизацию."

class AccountNotFound(AuthError):
	"""Аккаунт с указанным адресом не найден."""

	code = "account_not_found"
	default_message = "Аккаунт не найден."

class InvalidCredentials(AuthError):
	"""Пароль неверен либо вход в аккаунт недоступен."""

	code = "invalid_credentials"
	default_message = "Неверный пароль."

class AccountLocked(AuthError):
	"""Вход временно заблокирован из-за неудачных попыток."""

	code = "account_locked"
	default_message = "Аккаунт временно заблокирован из-за множества неверных попыток входа."

	def __init__(self, retry_after_seconds: int) -> None:
		self.retry_after_seconds = max(1, retry_after_seconds)
		super().__init__()

class InvalidSession(AuthError):
	"""Токен недействителен либо сессия уже завершена."""

	code = "invalid_session"
	default_message = "Сессия завершена, войдите снова."

class RegistrationConflict(AuthError):
	"""Email или никнейм уже занят."""

	code = "registration_conflict"
	default_message = "Пользователь с такими данными уже существует."

class MailDeliveryError(AuthError):
	"""Почтовый транспорт не подтвердил отправку."""

	code = "mail_delivery_error"
	default_message = "Не удалось отправить письмо. Попробуйте позже."

class OAuthError(AuthError):
	"""Базовая ошибка внешнего провайдера авторизации."""

	code = "oauth_error"
	default_message = "Не удалось выполнить вход через внешнего провайдера."

class OAuthProviderError(OAuthError):
	"""Провайдер отклонил запрос или вернул некорректный ответ."""

	code = "oauth_provider_error"
	default_message = "Внешний провайдер отклонил запрос. Попробуйте ещё раз."

class OAuthProfileError(OAuthError):
	"""Провайдер не передал обязательные данные профиля."""

	code = "oauth_profile_error"
	default_message = "Провайдер не передал необходимые данные профиля."

class OAuthAccountConflict(OAuthError):
	"""Email провайдера занят другим аккаунтом без подтверждения."""

	code = "oauth_account_conflict"
	default_message = "Аккаунт с таким email уже существует. Войдите по паролю."

class OAuthAccountUnavailable(OAuthError):
	"""Связанный аккаунт удалён или заблокирован."""

	code = "oauth_account_unavailable"
	default_message = "Связанный аккаунт недоступен."

class OAuthLinkConflict(OAuthError):
	"""Отвязать провайдера нельзя: это единственный способ входа."""

	code = "oauth_link_conflict"
	default_message = "Нельзя отвязать единственный способ входа в аккаунт."
