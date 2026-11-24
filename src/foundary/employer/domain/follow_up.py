"""Контракт работы с работодателем по принятой версии и вакансии."""

from foundary.common import ApplicationError

OPERATION = "employer_follow_up"
CONTRACT = "employer-follow-up-v1"
COVER = "cover_letter"
REJECTION = "rejection_analysis"
MAX_MESSAGE = 20_000
MAX_LETTER = 12_000

TITLES = {COVER: "Сопроводительное письмо", REJECTION: "Анализ отказа"}
INSTRUCTIONS = {
    COVER: (
        "Напиши сопроводительное письмо на русском языке по принятому резюме и вакансии. "
        "Адаптируй аргументы под требования вакансии. Сохрани факты резюме, не добавляй опыт "
        "или сведения о кандидате. В references укажи идентификаторы использованных элементов резюме."
    ),
    REJECTION: (
        "Проанализируй input.message в контексте принятого резюме и вакансии. В quotes верни "
        "дословные непрерывные цитаты, в которых работодатель явно указал причину отказа. "
        "Если причины нет, верни пустой quotes. В gaps опиши конкретные разрывы между резюме и "
        "требованиями вакансии. В hypotheses опиши возможные объяснения с основанием и неопределённостью. "
        "Не выдавай наличие разрыва или предположение за слова работодателя."
    ),
}


def check_rejection_quotes(payload, message):
    if any(not quote.strip() or quote not in message for quote in payload["quotes"]):
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Цитата причины отсутствует в исходном сообщении.")
