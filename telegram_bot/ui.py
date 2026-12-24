"""Shared helpers for replying to a callback query, for Markdown text and for the customer's language."""
from telegram import InaccessibleMessage
from telegram.error import TelegramError
from telegram.helpers import escape_markdown

from core import services
from telegram_bot.traducoes import IDIOMAS, idioma_de_codigo

_CHAVE_IDIOMA = "idioma"


def idioma_rapido(context, user) -> str:
    """The cached language, else Telegram's; no database read (for the rate limiter and guards)."""
    dados = getattr(context, "user_data", None)
    valor = dados.get(_CHAVE_IDIOMA) if isinstance(dados, dict) else None
    return valor if valor in IDIOMAS else idioma_de_codigo(getattr(user, "language_code", None))


async def idioma(context, user) -> str:
    """The customer's bot language: cached per user, else saved in the database, else Telegram's."""
    dados = getattr(context, "user_data", None)
    valor = dados.get(_CHAVE_IDIOMA) if isinstance(dados, dict) else None
    if valor not in IDIOMAS:
        valor = await services.idioma_guardado(user.id) or idioma_de_codigo(getattr(user, "language_code", None))
        guardar_idioma(context, valor)
    return valor


def guardar_idioma(context, valor) -> None:
    dados = getattr(context, "user_data", None)
    if isinstance(dados, dict):
        dados[_CHAVE_IDIOMA] = valor


def md(valor, entidade=None):
    """Dynamic text for a legacy-Markdown message (SEC-07).

    Outside an entity, Markdown characters are escaped. Inside a *bold* or _italic_
    entity, Telegram allows no escaping: the delimiter closes the entity, is escaped and
    reopens it (the Bot API's own example: *2*\\**2=4*). Entities do not nest, so other
    characters are literal there.
    """
    texto = str(valor)
    if entidade:
        return texto.replace(entidade, f"{entidade}\\{entidade}{entidade}")
    return escape_markdown(texto, version=1)


def numero_pagina(data, prefixo):
    """Page number from <prefixo><n>; 0 for the plain list button or anything malformed."""
    valor = data[len(prefixo):] if data.startswith(prefixo) else "0"
    return int(valor) if valor.isdecimal() and len(valor) <= 4 else 0


async def apagar(mensagem):
    """Delete a bot message; Telegram refuses when it is over 48 hours old or already gone, which is fine."""
    if isinstance(mensagem, InaccessibleMessage):
        return
    try:
        await mensagem.delete()
    except TelegramError:
        pass


async def responder(query, context, texto, reply_markup, parse_mode="Markdown"):
    """Edit the current message, or replace it when it is a photo/document."""
    if isinstance(query.message, InaccessibleMessage) or query.message.photo or query.message.document:
        await apagar(query.message)
        await context.bot.send_message(
            chat_id=query.message.chat.id,
            text=texto,
            parse_mode=parse_mode,
            reply_markup=reply_markup
        )
    else:
        await query.edit_message_text(
            text=texto,
            parse_mode=parse_mode,
            reply_markup=reply_markup
        )
