"""Callback routing checks. Run with: python manage.py test telegram_bot"""
import inspect
import os
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import SimpleTestCase
from telegram.error import BadRequest, TimedOut

from security.sanitization import ALLOWED_EXACT, ALLOWED_PREFIXES, validar_callback
from telegram_bot import confirmacao, keyboards
from telegram_bot.constants import (
    MENSAGEM_ECRA_EXPIRADO, MENSAGEM_ENCOMENDA_PENDENTE, MENSAGEM_FALHA_REGISTO, MENSAGEM_JA_REGISTADA,
    MENSAGEM_MENU_EXPIRADO, MENSAGEM_PAGAMENTO_A_CONFIRMAR, MENSAGEM_PEDIDO_INVALIDO, MENSAGEM_PRAZO_TERMINADO,
)
from telegram_bot.handlers import admin, callbacks, customer
from telegram_bot.handlers.callbacks import encontrar_rota

# Allowed by the validator but never handled, same as the original bot.py.
UNROUTED_PREFIXES = {"cancelar_encomenda_"}


_sem_idioma_guardado = patch("core.services.idioma_guardado", AsyncMock(return_value=""))


def setUpModule():
    # Mock-only suite: no saved language, so screens follow the (mock) Telegram user, i.e. Portuguese.
    _sem_idioma_guardado.start()


def tearDownModule():
    _sem_idioma_guardado.stop()


class StartupConfigTests(SimpleTestCase):
    def test_bot_refuses_to_start_with_missing_settings(self):
        from telegram_bot import app
        self.assertEqual(app.variaveis_em_falta({"TELEGRAM_TOKEN": "x", "STRIPE_SECRET_KEY": ""}),
                         ["STRIPE_SECRET_KEY", "STRIPE_SUCCESS_URL", "STRIPE_CANCEL_URL"])
        completo = {nome: "x" for nome in app.VARIAVEIS_OBRIGATORIAS}
        self.assertEqual(app.variaveis_em_falta(completo), [])
        self.assertEqual(app.variaveis_em_falta({**completo, "TELEGRAM_TOKEN": "   "}), ["TELEGRAM_TOKEN"])
        with patch.object(app, "variaveis_em_falta", return_value=["TELEGRAM_TOKEN"]), \
             self.assertRaisesMessage(SystemExit, "TELEGRAM_TOKEN"):
            app.main()


class RoutingTests(SimpleTestCase):
    def test_every_allowed_callback_has_one_route(self):
        for data in ALLOWED_EXACT:
            handler, _ = encontrar_rota(data)
            self.assertIsNotNone(handler, data)
        for prefix in ALLOWED_PREFIXES:
            handler, _ = encontrar_rota(prefix + "1_1")
            if prefix in UNROUTED_PREFIXES:
                self.assertIsNone(handler, prefix)
            else:
                self.assertIsNotNone(handler, prefix)

    def test_admin_flag_matches_callback_namespace(self):
        for data in list(ALLOWED_EXACT) + [p + "1_1" for p in ALLOWED_PREFIXES]:
            handler, admin_only = encontrar_rota(data)
            if handler is not None:
                self.assertEqual(admin_only, data.startswith("admin_"), data)

    def test_specific_routes(self):
        self.assertIs(encontrar_rota("admin_utilizadores")[0], admin.utilizadores)
        self.assertIs(encontrar_rota("admin_utilizador_42")[0], admin.utilizador_toggle)
        self.assertIs(encontrar_rota("admin_stock")[0], admin.stock)
        self.assertIs(encontrar_rota("admin_stock_adj_3_-5")[0], admin.stock_ajuste)
        self.assertIs(encontrar_rota("produto_7")[0], customer.produto_detalhe)
        self.assertIs(encontrar_rota("confirmar_encomenda_7")[0], customer.confirmar_encomenda)


class CallbackAnswerTests(SimpleTestCase):
    """Telegram accepts one answer per callback query; every path must send exactly one."""

    def setUp(self):
        self.query = MagicMock()
        self.query.from_user.id = 99
        self.query.answer = AsyncMock()

    async def _dispatch(self, data, *, admin_user=False, route=(None, False)):
        query = self.query
        query.data = data
        update = MagicMock(callback_query=query)
        raw = inspect.unwrap(callbacks.callback_handler)  # skip rate/session/block decorators
        with patch.object(callbacks.services, "e_admin", AsyncMock(return_value=admin_user)),              patch.object(callbacks, "encontrar_rota", return_value=route):
            await raw(update, MagicMock())
        return query

    async def test_invalid_callback_shows_alert_once(self):
        query = await self._dispatch("not_a_route")
        query.answer.assert_awaited_once_with("❌ Pedido inválido.", show_alert=True)

    async def test_non_admin_is_denied_with_one_alert(self):
        handler = AsyncMock()
        query = await self._dispatch("admin_menu", admin_user=False, route=(handler, True))
        handler.assert_not_awaited()
        query.answer.assert_awaited_once_with("⛔ Acesso negado.", show_alert=True)

    async def test_admin_reaches_handler_and_gets_plain_answer(self):
        handler = AsyncMock()
        query = await self._dispatch("admin_menu", admin_user=True, route=(handler, True))
        handler.assert_awaited_once()
        query.answer.assert_awaited_once_with()

    async def test_handler_alert_is_the_only_answer(self):
        async def handler(q, context, data, user_id):
            await q.answer("❌ Este produto não tem stock disponível.", show_alert=True)
        query = await self._dispatch("sem_stock", route=(handler, False))
        query.answer.assert_awaited_once_with("❌ Este produto não tem stock disponível.", show_alert=True)

    async def test_handler_error_still_answers_once(self):
        handler = AsyncMock(side_effect=RuntimeError("boom"))
        with self.assertRaises(RuntimeError):
            await self._dispatch("menu_inicio", route=(handler, False))
        self.query.answer.assert_awaited_once_with()


class OrderDetailTests(SimpleTestCase):
    """SEC-12: the order list's buttons must pass validation and reach the detail screen."""

    def test_order_list_buttons_pass_validation_and_route(self):
        encomenda = SimpleNamespace(id=1, total=Decimal("9.99"), estado="pendente")
        for row in keyboards.teclado_minhas_encomendas([encomenda]).inline_keyboard:
            for button in row:
                self.assertIsNotNone(encontrar_rota(validar_callback(button.callback_data))[0])
        self.assertIs(encontrar_rota("ver_encomenda_1")[0], customer.encomenda_detalhe)

    async def _detalhe(self, dono):
        encomenda = SimpleNamespace(
            id=1, estado="pendente", total=Decimal("9.99"), utilizador=SimpleNamespace(telegram_id=dono),
            data_encomenda=datetime(2026, 7, 1, 23, 30, tzinfo=timezone.utc),
        )
        query = MagicMock()
        query.answer = AsyncMock()
        responder = AsyncMock()
        with patch.object(customer.services, "get_encomenda_detalhe", AsyncMock(return_value=encomenda)), \
             patch.object(customer.services, "get_linhas_encomenda", AsyncMock(return_value=[
                 SimpleNamespace(produto=SimpleNamespace(nome="Renomeado"), nome_produto="SSD", quantidade=1, subtotal=Decimal("9.99"))])), \
             patch.object(customer, "responder", responder):
            wrapped = callbacks._RespostaUnica(query)
            await customer.encomenda_detalhe(wrapped, MagicMock(), "ver_encomenda_1", 99)
            await wrapped.answer()
        return query, responder

    async def test_owner_sees_order_detail(self):
        query, responder = await self._detalhe("99")
        texto = responder.await_args.args[2]
        self.assertIn("Encomenda #1", texto)
        self.assertIn("02/07/2026 00:30", texto)  # shop time, not UTC
        self.assertIn("1× SSD", texto)  # the name when it was ordered
        self.assertIn(("💳 Pagar Agora", "pagar_encomenda_1"), _botoes(responder.await_args.args[3]))
        query.answer.assert_awaited_once_with()

    async def test_other_user_is_denied(self):
        query, responder = await self._detalhe("123")
        responder.assert_not_awaited()
        query.answer.assert_awaited_once_with("⛔ Acesso negado.", show_alert=True)


NONCE = "21489ae5df01141f"
URL = "https://checkout.example/cs_test_1"


def _botoes(teclado):
    return [(b.text, b.callback_data or b.url) for row in teclado.inline_keyboard for b in row]


class CheckoutHandlerTests(SimpleTestCase):
    """Stage 2 Confirm branches: snapshot tokens, old tokens and every result. Mock-only: no database."""

    def setUp(self):
        self.calls = []
        self.query = MagicMock()
        self.query.from_user.id = 99
        self.query.answer = AsyncMock(side_effect=lambda *a, **k: self.calls.append("answer"))
        self.responder = AsyncMock(side_effect=lambda *a, **k: self.calls.append("responder"))
        self.encomenda = SimpleNamespace(id=5, total=Decimal("50.00"), utilizador=SimpleNamespace(telegram_id="99"))
        self.linhas = [SimpleNamespace(nome_produto="SSD", quantidade=1, subtotal=Decimal("50.00"), produto=None)]
        self.data = confirmacao.callback_confirmar(NONCE)

    async def _run(self, data, *, criar=None, existente=None, garantir=("aberta", URL)):
        self.criar = AsyncMock(side_effect=lambda *a: self.calls.append("criar") or (
            _raise(criar) if isinstance(criar, Exception) else criar or ("criada", self.encomenda)))
        self.garantir = AsyncMock(side_effect=lambda *a: self.calls.append("garantir") or (
            _raise(garantir) if isinstance(garantir, Exception) else garantir))
        self.lookup = AsyncMock(return_value=existente)
        wrapped = callbacks._RespostaUnica(self.query)
        with patch.object(customer.services, "get_encomenda_por_chave", self.lookup), \
             patch.object(customer.services, "criar_encomenda_de_confirmacao_async", self.criar), \
             patch.object(customer.services, "garantir_sessao_pagamento_async", self.garantir), \
             patch.object(customer.services, "get_linhas_encomenda", AsyncMock(return_value=self.linhas)), \
             patch.object(customer, "responder", self.responder):
            await customer.confirmar_encomenda(wrapped, MagicMock(), data, 99)
            await wrapped.answer()  # the router's fallback must never send a second answer

    def _ecra(self):
        args, kwargs = self.responder.await_args
        return args[2], _botoes(args[3]), kwargs.get("parse_mode", "Markdown")

    def test_snapshot_token_is_short_validated_and_routed(self):
        self.assertEqual(self.data, f"confirmar_encomenda_{NONCE}")
        self.assertEqual(len(self.data.encode("utf-8")), 36)
        self.assertEqual(validar_callback(self.data), self.data)
        self.assertEqual(confirmacao.ler_callback(self.data), ("snapshot", NONCE))
        self.assertIs(encontrar_rota(self.data)[0], customer.confirmar_encomenda)
        for nonce in (NONCE.upper(), NONCE[:-1], NONCE + "0"):
            with self.assertRaises(ValueError):
                confirmacao.callback_confirmar(nonce)

    def test_old_and_malformed_tokens_are_parsed_strictly(self):
        self.assertEqual(confirmacao.ler_callback(f"confirmar_encomenda_{NONCE}_0towlsj_7"), ("antigo", NONCE))
        for data in (f"confirmar_encomenda_{NONCE}_towlsj_7", f"confirmar_encomenda_{NONCE}_0TOWLSJ_7",
                     f"confirmar_encomenda_{NONCE}_0towlsj_7_8", f"confirmar_encomenda_{NONCE.upper()}",
                     "confirmar_encomenda_7", "confirmar_encomenda_abc"):
            self.assertEqual(confirmacao.ler_callback(data), ("invalido", None), data)

    async def test_pre_token_and_malformed_buttons_get_the_expired_screen_without_services(self):
        for data in ("confirmar_encomenda_7", f"confirmar_encomenda_{NONCE}_0towlsj_7_8"):
            await self._run(data)
            texto, botoes, parse_mode = self._ecra()
            self.assertEqual((texto, parse_mode), (MENSAGEM_ECRA_EXPIRADO, None))
            self.assertEqual(botoes, [("🛒 Ver carrinho", "carrinho_ver"), ("🔙 Menu Principal", "menu_inicio")])
            self.criar.assert_not_awaited()
            self.lookup.assert_not_awaited()

    async def test_old_token_only_reopens_its_existing_order(self):
        antigo = f"confirmar_encomenda_{NONCE}_0towlsj_7"
        await self._run(antigo)
        self.assertEqual(self._ecra()[0], MENSAGEM_ECRA_EXPIRADO)
        self.lookup.assert_awaited_once_with(NONCE)
        self.criar.assert_not_awaited()

        self.query.answer.reset_mock()
        await self._run(antigo, existente=self.encomenda)
        self.query.answer.assert_awaited_once_with(MENSAGEM_JA_REGISTADA, show_alert=True)
        self.assertEqual(self._ecra()[1][0], ("💳 Pagar Agora", URL))

        self.query.answer.reset_mock()
        self.responder.reset_mock()
        alheia = SimpleNamespace(id=6, total=Decimal("1"), utilizador=SimpleNamespace(telegram_id="123"))
        await self._run(antigo, existente=alheia)
        self.query.answer.assert_awaited_once_with(MENSAGEM_PEDIDO_INVALIDO, show_alert=True)
        self.responder.assert_not_awaited()
        self.garantir.assert_not_awaited()

    async def test_new_order_answers_then_shows_every_line_and_the_link(self):
        self.linhas = [SimpleNamespace(nome_produto="SSD *1TB*", quantidade=2, subtotal=Decimal("100.00"), produto=None),
                       SimpleNamespace(nome_produto=None, quantidade=1, subtotal=Decimal("9.99"),
                                       produto=SimpleNamespace(nome="RAM"))]
        self.encomenda.total = Decimal("109.99")
        await self._run(self.data)
        self.assertEqual(self.calls, ["criar", "answer", "garantir", "responder"])
        self.query.answer.assert_awaited_once_with()
        texto, botoes, _ = self._ecra()
        self.assertIn("• 2× SSD \\*1TB\\* — 100.00€\n• 1× RAM — 9.99€\n\nTotal: *109.99€*", texto)
        self.assertEqual(botoes[0], ("💳 Pagar Agora", URL))

    async def test_existing_paid_order_gets_one_alert_and_no_edit(self):
        await self._run(self.data, criar=("existente", self.encomenda), garantir=("paga", None))
        self.query.answer.assert_awaited_once_with(MENSAGEM_JA_REGISTADA, show_alert=True)
        self.responder.assert_not_awaited()

    async def test_existing_unpaid_order_redraws_payment_screen(self):
        await self._run(self.data, criar=("existente", self.encomenda))
        self.query.answer.assert_awaited_once_with(MENSAGEM_JA_REGISTADA, show_alert=True)
        texto, botoes, _ = self._ecra()
        self.assertIn("Encomenda #5", texto)
        self.assertEqual(botoes[0], ("💳 Pagar Agora", URL))

    async def test_changed_screen_lists_the_changes_and_orders_nothing(self):
        alteracoes = [customer.services.Alteracao(7, "SSD", "preco", Decimal("49.99"), Decimal("54.99")),
                      customer.services.Alteracao(8, "RAM", "stock", 2, 0)]
        alteracoes.insert(0, customer.services.Alteracao(0, "", "carrinho"))
        with patch.object(customer.services, "ver_carrinho_async", AsyncMock(return_value=([], Decimal("0")))):
            await self._run(self.data, criar=("alterado", alteracoes))
        texto, botoes, parse_mode = self._ecra()
        self.assertIsNone(parse_mode)
        self.assertIn("• ⚠️ o carrinho mudou depois de abrires este ecrã\n"
                      "• SSD: ⚠️ preço alterado: 49.99€ → 54.99€\n• RAM: ⚠️ sem stock suficiente", texto)
        self.assertEqual(botoes, [("🛍️ Continuar a comprar", "menu_catalogo"), ("🔙 Menu Principal", "menu_inicio")])
        self.garantir.assert_not_awaited()
        self.query.answer.assert_awaited_once_with()

    async def test_pending_order_screen_points_to_that_order(self):
        await self._run(self.data, criar=("pendente", self.encomenda))
        texto, botoes, _ = self._ecra()
        self.assertEqual(texto, MENSAGEM_ENCOMENDA_PENDENTE.format(id=5))
        self.assertEqual(botoes, [("📋 Ver encomenda", "ver_encomenda_5"), ("🔙 Menu Principal", "menu_inicio")])
        self.garantir.assert_not_awaited()

    async def test_expired_screen_and_invalid_results(self):
        await self._run(self.data, criar=("expirada", None))
        self.assertEqual(self._ecra()[0], MENSAGEM_ECRA_EXPIRADO)
        for resultado in ("de_outro_utilizador", "invalida"):
            await self._run(self.data, criar=(resultado, None))
            texto, botoes, _ = self._ecra()
            self.assertEqual((texto, botoes), (MENSAGEM_PEDIDO_INVALIDO, [("🔙 Menu Principal", "menu_inicio")]))
        self.garantir.assert_not_awaited()

    async def test_order_creation_failure_shows_retry_screen(self):
        with self.assertLogs("telegram_bot.handlers.customer", level="ERROR") as logs:
            await self._run(self.data, criar=RuntimeError("segredo interno"))
        texto, botoes, parse_mode = self._ecra()
        self.assertEqual((texto, parse_mode), (MENSAGEM_FALHA_REGISTO, None))
        self.assertEqual(botoes, [("🔄 Tentar novamente", self.data), ("🔙 Menu Principal", "menu_inicio")])
        self.assertNotIn("segredo", texto)
        self.assertIn("segredo interno", "\n".join(logs.output))
        self.garantir.assert_not_awaited()
        self.query.answer.assert_awaited_once_with()

    async def test_payment_link_failure_offers_retry(self):
        with self.assertLogs("telegram_bot.handlers.customer", level="ERROR"):
            await self._run(self.data, garantir=RuntimeError("stripe down"))
        texto, botoes, _ = self._ecra()
        self.assertIn("Não foi possível gerar o link de pagamento", texto)
        self.assertEqual(botoes, [("🔄 Tentar novamente", self.data), ("🛒 Ver Encomendas", "menu_encomendas")])
        self.query.answer.assert_awaited_once_with()

    async def test_payment_deadline_passed_screen(self):
        await self._run(self.data, criar=("existente", self.encomenda), garantir=("expirada", None))
        texto, botoes, parse_mode = self._ecra()
        self.assertEqual((texto, parse_mode), (MENSAGEM_PRAZO_TERMINADO, None))
        self.assertEqual(botoes, [("📋 Ver encomenda", "ver_encomenda_5"), ("🔙 Menu Principal", "menu_inicio")])

    async def test_completed_session_shows_dont_pay_again_screen(self):
        await self._run(self.data, criar=("existente", self.encomenda), garantir=("a_confirmar", None))
        texto, botoes, parse_mode = self._ecra()
        self.assertEqual(texto, MENSAGEM_PAGAMENTO_A_CONFIRMAR.format(id=5))
        self.assertEqual(botoes, [("🛒 Ver Encomendas", "menu_encomendas")])
        self.assertIsNone(parse_mode)

    async def test_message_not_modified_counts_as_success(self):
        self.responder.side_effect = BadRequest("Message is not modified: specified new message content is the same")
        await self._run(self.data, criar=("existente", self.encomenda), garantir=("a_confirmar", None))
        self.query.answer.assert_awaited_once()

    async def test_payment_screen_fits_telegram_at_20_long_lines(self):
        self.linhas = [SimpleNamespace(nome_produto="_*[" * 70, quantidade=99, subtotal=Decimal("99999.99"), produto=None)
                       for _ in range(20)]
        self.encomenda.total = Decimal("1999999.80")
        await self._run(self.data)
        self.assertLess(len(self._ecra()[0]), 4096)


class PhotoFallbackTests(SimpleTestCase):
    """Change 1: a missing or failed photo still leaves a product screen with buttons."""

    def setUp(self):
        self.calls = []
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
        tmp.write(b"not really a jpeg")
        tmp.close()
        self.addCleanup(os.remove, tmp.name)
        self.existing_path = tmp.name

    async def _show(self, image_path, send_photo_error=None, delete_error=None):
        produto = SimpleNamespace(
            id=7, nome="SSD", preco=Decimal("50.00"), stock_atual=3, descricao=None,
            categoria_id=1, imagem=SimpleNamespace(open=lambda mode: open(image_path, mode)),
        )
        query = MagicMock()
        query.answer = AsyncMock()
        query.message.photo = None
        query.message.document = None
        query.message.delete = AsyncMock(
            side_effect=lambda: self.calls.append("delete") or (_raise(delete_error) if delete_error else None))
        context = MagicMock()
        context.bot.send_photo = AsyncMock(
            side_effect=lambda **k: self.calls.append("send_photo") or (_raise(send_photo_error) if send_photo_error else None))
        responder = AsyncMock(side_effect=lambda *a, **k: self.calls.append("responder"))
        with patch.object(customer.services, "get_produto", AsyncMock(return_value=produto)), \
             patch.object(customer, "responder", responder):
            await customer.produto_detalhe(callbacks._RespostaUnica(query), context, "produto_7", 99)
        return query, context, responder

    def _assert_text_fallback(self, responder):
        texto, keyboard = responder.await_args.args[2], responder.await_args.args[3]
        self.assertIn("(Imagem indisponível)", texto)
        callback_data = [b.callback_data for row in keyboard.inline_keyboard for b in row]
        self.assertEqual(callback_data, ["carrinho_add_7", "carrinho_ver", "cat_1"])

    async def test_missing_file_edits_old_message_to_text(self):
        query, context, responder = await self._show(os.path.join(self.existing_path + "_missing"))
        self.assertEqual(self.calls, ["responder"])
        self._assert_text_fallback(responder)
        query.answer.assert_awaited_once_with()

    async def test_upload_error_keeps_old_message_and_shows_text(self):
        query, _, responder = await self._show(self.existing_path, send_photo_error=BadRequest("bad photo"))
        self.assertEqual(self.calls, ["send_photo", "responder"])
        self._assert_text_fallback(responder)

    async def test_upload_timeout_also_falls_back_to_text(self):
        _, _, responder = await self._show(self.existing_path, send_photo_error=TimedOut())
        self.assertEqual(self.calls, ["send_photo", "responder"])
        self._assert_text_fallback(responder)

    async def test_success_sends_photo_before_deleting_old_message(self):
        query, _, responder = await self._show(self.existing_path)
        self.assertEqual(self.calls, ["send_photo", "delete"])
        responder.assert_not_awaited()
        query.answer.assert_awaited_once_with()

    async def test_failed_delete_after_photo_is_ignored(self):
        _, _, responder = await self._show(self.existing_path, delete_error=BadRequest("too old to delete"))
        self.assertEqual(self.calls, ["send_photo", "delete"])
        responder.assert_not_awaited()


def _raise(exc):
    raise exc


class AdminCancelHandlerTests(SimpleTestCase):
    """SEC-06: the Telegram admin cancel goes through the shared operation and reports Stripe outcomes."""

    async def _cancelar(self, **servico):
        query = MagicMock()
        query.answer = AsyncMock()
        responder, notificar = AsyncMock(), MagicMock(return_value=True)
        with patch.object(admin.services, "cancelar_encomenda_db", AsyncMock(**servico)), \
             patch.object(admin.services, "registar_auditoria", AsyncMock()), \
             patch.object(admin, "responder", responder), patch.object(admin, "enviar_da_encomenda", notificar):
            await admin._mudar_estado_e_notificar(query, MagicMock(), 1, 7, "cancelada", "CANCELAR")
        return responder.await_args.args[2], notificar

    async def test_refunded_cancel_sends_the_refund_message(self):
        encomenda = SimpleNamespace(id=7, total=Decimal("9.99"), utilizador=SimpleNamespace(nome="Ana"))
        texto, notificar = await self._cancelar(return_value=("reembolsada", encomenda))
        self.assertEqual(notificar.call_args.args[0], 7)
        self.assertIn("marcada como *cancelada*", texto)

    async def test_payment_just_received_is_not_cancelled(self):
        from core.services import PagamentoRecebido
        texto, notificar = await self._cancelar(side_effect=PagamentoRecebido(7))
        self.assertIn("acabou de pagar", texto)
        notificar.assert_not_called()

    async def test_stripe_error_changes_nothing(self):
        import stripe
        with self.assertLogs("telegram_bot.handlers.admin", level="ERROR"):
            texto, notificar = await self._cancelar(side_effect=stripe.error.APIConnectionError("sem rede"))
        self.assertIn("Não foi possível contactar a Stripe", texto)
        notificar.assert_not_called()

    async def test_order_that_cannot_be_cancelled(self):
        texto, notificar = await self._cancelar(return_value=("invalida", None))
        self.assertIn("não encontrada ou estado inválido", texto)
        notificar.assert_not_called()


class MarkdownEscapingTests(SimpleTestCase):
    """SEC-07: names and descriptions cannot break or inject legacy-Markdown formatting."""

    def test_inside_entity_matches_the_bot_api_examples(self):
        from telegram_bot.ui import md
        self.assertEqual("*" + md("2*2=4", "*") + "*", "*2*\\**2=4*")
        self.assertEqual("_" + md("snake_case", "_") + "_", "_snake_\\__case_")
        self.assertEqual(md("a_b[c`d", "*"), "a_b[c`d")  # entities do not nest: literal

    def test_outside_entity_escapes_every_markdown_character(self):
        from telegram_bot.ui import md
        self.assertEqual(md("x_[y]*`z"), "x\\_\\[y]\\*\\`z")
        self.assertEqual(md(42), "42")

    async def test_start_greets_a_name_with_markdown_characters(self):
        from telegram_bot.handlers import commands
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        utilizador = SimpleNamespace(nome="Ana*_[x](y)", idioma="")
        loja = SimpleNamespace(nome="Loja", texto_boas_vindas="Olá", imagem_boas_vindas=None)
        with patch.object(commands.services, "get_or_create_utilizador", AsyncMock(return_value=(utilizador, False))), \
             patch.object(commands.services, "obter_loja_async", AsyncMock(return_value=loja)), \
             patch.object(commands.services, "e_admin", AsyncMock(return_value=False)):
            await inspect.unwrap(commands.start)(update, MagicMock())
        texto = update.message.reply_text.await_args.args[0]
        self.assertTrue(texto.startswith("Olá, *Ana*\\**_[x](y)*! "))


class LogPrivacyTests(SimpleTestCase):
    """SEC-08: logs carry no raw Telegram ids, usernames or bot token."""

    def test_pseudonym_is_stable_keyed_and_hides_the_id(self):
        from django.test import override_settings
        from security.sanitization import pseudonimo
        rotulo = pseudonimo(123456789)
        self.assertRegex(rotulo, r"^[0-9a-f]{12}$")
        self.assertEqual(rotulo, pseudonimo("123456789"))
        self.assertNotEqual(rotulo, pseudonimo(123456780))
        with override_settings(SECRET_KEY="outra-chave"):
            self.assertNotEqual(rotulo, pseudonimo(123456789))

    async def test_action_log_has_pseudonym_not_id_or_username(self):
        from security.decorators import log_acao
        from security.sanitization import pseudonimo
        update = MagicMock(effective_user=SimpleNamespace(id=123456789, username="ana_secreta"))
        with self.assertLogs("security.decorators", level="INFO") as logs:
            await log_acao("START")(AsyncMock())(update, MagicMock())
        texto = "\n".join(logs.output)
        self.assertIn(pseudonimo(123456789), texto)
        self.assertNotIn("123456789", texto)
        self.assertNotIn("ana_secreta", texto)

    def test_customer_notification_log_has_no_telegram_id(self):
        from django.test import override_settings
        from core import notificacoes
        with override_settings(TELEGRAM_TOKEN="123:SEGREDO"), \
             patch.object(notificacoes.httpx, "post", return_value=MagicMock(status_code=200)), \
             self.assertLogs("core.notificacoes", level="INFO") as logs:
            self.assertEqual(notificacoes._enviar_telegram("5551234", "olá", 7)[0], notificacoes.ENVIADA)
        self.assertNotIn("5551234", "\n".join(logs.output))

    def test_webhook_notification_error_does_not_log_the_token_url(self):
        from django.test import override_settings
        from core import notificacoes
        erro = RuntimeError("POST https://api.telegram.org/bot123:SEGREDO/sendMessage")
        with override_settings(TELEGRAM_TOKEN="123:SEGREDO"), \
             patch.object(notificacoes.httpx, "post", side_effect=erro), \
             self.assertLogs("core.notificacoes", level="INFO") as logs:
            self.assertEqual(notificacoes._enviar_telegram("5551234", "olá", 7)[0], notificacoes.TEMPORARIA)
        texto = "\n".join(logs.output)
        self.assertIn("RuntimeError", texto)
        self.assertNotIn("SEGREDO", texto)
        self.assertNotIn("5551234", texto)


class InProcessStateTests(SimpleTestCase):
    """SEC-09: rate-limit and session state stay bounded; limits and expiry behave as before."""

    async def test_rate_limiter_still_limits_and_forgets_idle_users(self):
        from security import decorators
        agora = [1000.0]
        alvo = AsyncMock()
        protegido = decorators.rate_limit(alvo)

        def pedido(uid):
            return MagicMock(effective_user=SimpleNamespace(id=uid), message=MagicMock(reply_text=AsyncMock()))

        with patch.dict(decorators._rate_data, clear=True), patch.object(decorators, "_ultima_limpeza", 0.0), \
             patch.object(decorators, "time", SimpleNamespace(monotonic=lambda: agora[0])):
            for _ in range(decorators.RATE_LIMIT + 1):
                bloqueado = pedido(1)
                await protegido(bloqueado, MagicMock())
            self.assertEqual(alvo.await_count, decorators.RATE_LIMIT)
            bloqueado.message.reply_text.assert_awaited_once()
            for uid in range(2, 52):
                await protegido(pedido(uid), MagicMock())
            self.assertEqual(len(decorators._rate_data), 51)
            agora[0] += decorators.LIMPEZA_INTERVALO
            await protegido(pedido(999), MagicMock())
            self.assertEqual(set(decorators._rate_data), {999})

    def test_session_store_drops_expired_users_without_changing_expiry(self):
        from telegram_bot import guards
        agora = [1000.0]
        with patch.dict(guards._ultima_atividade, clear=True), patch.object(guards, "_ultima_limpeza", 0.0), \
             patch.object(guards, "time", SimpleNamespace(monotonic=lambda: agora[0])):
            for uid in range(50):
                guards._registar_atividade(uid)
            agora[0] += guards.SESSION_TIMEOUT + 1
            self.assertTrue(guards._sessao_expirada(1))  # expired before any cleanup
            guards._registar_atividade(999)
            self.assertEqual(set(guards._ultima_atividade), {999})
            self.assertTrue(guards._sessao_expirada(1))
            self.assertFalse(guards._sessao_expirada(999))


class AdminStatusHandlerTests(SimpleTestCase):
    """SEC-10: no manual confirm button, and refused status steps are reported."""

    def test_pending_order_has_no_confirm_button_and_old_buttons_are_rejected(self):
        from security.sanitization import EntradaInvalida
        botoes = _botoes(keyboards.teclado_acoes_encomenda(SimpleNamespace(id=5, estado="pendente")))
        self.assertNotIn("admin_enc_confirmar_5", [dados for _, dados in botoes])
        self.assertIn("admin_enc_pedir_cancelar_5", [dados for _, dados in botoes])  # cancelling asks first
        with self.assertRaises(EntradaInvalida):
            validar_callback("admin_enc_confirmar_5")

    async def test_refused_step_reports_invalid_state(self):
        query = MagicMock()
        query.answer = AsyncMock()
        responder, notificar = AsyncMock(), MagicMock()
        with patch.object(admin.services, "atualizar_estado_encomenda", AsyncMock(return_value=None)), \
             patch.object(admin, "responder", responder), patch.object(admin, "enviar_da_encomenda", notificar):
            await admin._mudar_estado_e_notificar(query, MagicMock(), 1, 5, "enviada", "ENVIAR")
        self.assertIn("não encontrada ou estado inválido", responder.await_args.args[2])
        notificar.assert_not_called()


class LogRetentionTests(SimpleTestCase):
    """SEC-08: bot logs rotate daily and keep 14 days; httpx stays quiet."""

    def test_bot_logs_rotate_daily_and_keep_14_days(self):
        import logging
        import shutil
        from logging.handlers import TimedRotatingFileHandler
        from pathlib import Path
        from telegram_bot.app import configurar_logs
        raiz, httpx_log = logging.getLogger(), logging.getLogger("httpx")
        antes = (raiz.handlers[:], raiz.level, httpx_log.level)
        pasta = Path(tempfile.mkdtemp()) / "logs"
        self.addCleanup(shutil.rmtree, pasta.parent, ignore_errors=True)
        try:
            configurar_logs(pasta)
            ficheiros = [h for h in raiz.handlers if isinstance(h, TimedRotatingFileHandler)]
            self.assertEqual(len(ficheiros), 1)
            self.assertEqual((ficheiros[0].when, ficheiros[0].backupCount), ("MIDNIGHT", 14))
            self.assertEqual(Path(ficheiros[0].baseFilename), pasta / "bot.log")
            self.assertEqual(httpx_log.level, logging.WARNING)
        finally:
            for handler in raiz.handlers:
                if handler not in antes[0]:
                    handler.close()
            raiz.handlers[:] = antes[0]
            raiz.setLevel(antes[1])
            httpx_log.setLevel(antes[2])


class AdminUserToggleTests(SimpleTestCase):
    """The block/unblock reply is plain text, so the name is shown exactly as stored."""

    async def test_name_with_markdown_characters_is_shown_as_is(self):
        responder = AsyncMock()
        utilizador = SimpleNamespace(nome="Ana *Silva*_x")
        with patch.object(admin.services, "alternar_utilizador_ativo_async", AsyncMock(return_value=(utilizador, False))), \
             patch.object(admin.services, "e_admin", AsyncMock(return_value=False)), \
             patch.object(admin, "responder", responder):
            await admin.utilizador_toggle(MagicMock(), MagicMock(), "admin_utilizador_123", 1)
        texto = responder.await_args.args[2]
        self.assertTrue(texto.startswith("👤 Ana *Silva*_x\n"))
        self.assertIsNone(responder.await_args.kwargs["parse_mode"])


class CategoriaHandlerTests(SimpleTestCase):
    """Stage 1: category buttons carry database ids; old or inactive ones expire gracefully."""

    async def _categoria(self, data, categoria=None, produtos=(), ha_mais=False):
        responder = AsyncMock()
        with patch.object(customer.services, "get_categoria_ativa", AsyncMock(return_value=categoria)) as ativa, \
             patch.object(customer.services, "get_produtos_por_categoria", AsyncMock(return_value=(list(produtos), ha_mais))), \
             patch.object(customer, "responder", responder):
            await customer.categoria(MagicMock(), MagicMock(), data, 1)
        return responder.await_args, ativa

    async def test_old_code_button_shows_expired_menu(self):
        for data in ("cat_ssd", "cat_", "cat_0", "cat_-1", "cat_01"):
            chamada, ativa = await self._categoria(data)
            self.assertEqual(chamada.args[2], MENSAGEM_MENU_EXPIRADO, data)
            self.assertEqual(self._dados(chamada.args[3]), ["menu_catalogo"])
            ativa.assert_not_awaited()

    async def test_unknown_or_inactive_id_shows_expired_menu(self):
        chamada, ativa = await self._categoria("cat_999", categoria=None)
        self.assertEqual(chamada.args[2], MENSAGEM_MENU_EXPIRADO)
        ativa.assert_awaited_once_with(999)

    async def test_active_category_lists_its_products(self):
        cat = SimpleNamespace(id=3, nome="Discos")
        produto = SimpleNamespace(id=7, nome="SSD", preco=Decimal("50.00"))
        chamada, _ = await self._categoria("cat_3", categoria=cat, produtos=[produto])
        self.assertEqual(chamada.args[2], "Discos\nEscolhe um produto:")
        self.assertEqual(self._dados(chamada.args[3]), ["produto_7", "menu_catalogo"])
        chamada, _ = await self._categoria("cat_3_1", categoria=cat, produtos=[produto], ha_mais=True)
        self.assertEqual(self._dados(chamada.args[3]), ["produto_7", "cat_3_0", "cat_3_2", "menu_catalogo"])

    async def test_category_name_is_escaped_in_markdown(self):
        cat = SimpleNamespace(id=3, nome="Promo *_[")
        chamada, _ = await self._categoria("cat_3", categoria=cat)
        self.assertEqual(chamada.args[2], "😔 Sem produtos disponíveis em *Promo *\\**_[*.")

    def test_admin_product_text_escapes_category_name(self):
        produto = SimpleNamespace(nome="SSD", preco=Decimal("50.00"), stock_atual=3, ativo=True,
                                  categoria=SimpleNamespace(nome="a_b*c[d"))
        self.assertIn("📁 Categoria: a\\_b\\*c\\[d\n", admin._texto_produto(produto))

    def test_catalog_has_one_button_per_category_in_order(self):
        categorias = [SimpleNamespace(id=4, nome="Discos"), SimpleNamespace(id=2, nome="Memória")]
        teclado = keyboards.teclado_catalogo(categorias)
        botoes = [(b.text, b.callback_data) for row in teclado.inline_keyboard for b in row]
        self.assertEqual(botoes, [("Discos", "cat_4"), ("Memória", "cat_2"), ("🔙 Menu Principal", "menu_inicio")])

    @staticmethod
    def _dados(teclado):
        return [b.callback_data for row in teclado.inline_keyboard for b in row]


class CarrinhoHandlerTests(SimpleTestCase):
    """Stage 3 cart screens. Mock-only: no database."""

    def setUp(self):
        self.query = MagicMock()
        self.query.from_user.id = 99
        self.query.answer = AsyncMock()
        self.responder = AsyncMock()

    def linha(self, nome="SSD", quantidade=1, preco="50.00", antes=None, stock=5, ativo=True, pid=7):
        preco = Decimal(preco)
        return customer.services.LinhaVista(pid, nome, quantidade, preco, Decimal(antes) if antes else preco,
                                           stock, ativo)

    async def _run(self, handler, data, **mocks):
        wrapped = callbacks._RespostaUnica(self.query)
        patches = [patch.object(customer.services, nome, AsyncMock(**valor)) for nome, valor in mocks.items()]
        patches.append(patch.object(customer, "responder", self.responder))
        for p in patches:
            p.start()
        try:
            await handler(wrapped, MagicMock(), data, 99)
            await wrapped.answer()
        finally:
            for p in patches:
                p.stop()

    def _ecra(self):
        args, kwargs = self.responder.await_args
        return args[2], _botoes(args[3]), kwargs.get("parse_mode", "Markdown")

    async def test_add_button_answers_with_a_toast_and_keeps_the_screen(self):
        for data in ("carrinho_add_7", "encomendar_7"):  # old product buttons add to the cart too
            self.query.answer.reset_mock()
            handler, _ = encontrar_rota(data)
            self.assertIs(handler, customer.carrinho_add)
            await self._run(handler, data, adicionar_ao_carrinho_async={"return_value": ("adicionado", 2)})
            self.query.answer.assert_awaited_once_with("🛒 Adicionado ao carrinho (2).", show_alert=False)
        self.responder.assert_not_awaited()

    async def test_add_limit_and_bad_id_get_an_alert(self):
        await self._run(customer.carrinho_add, "carrinho_add_7",
                        adicionar_ao_carrinho_async={"return_value": ("limite_stock", 3)})
        self.query.answer.assert_awaited_once_with("Não há mais stock deste produto.", show_alert=True)
        self.query.answer.reset_mock()
        await self._run(customer.carrinho_add, "carrinho_add_abc", adicionar_ao_carrinho_async={})
        self.query.answer.assert_awaited_once_with(MENSAGEM_PEDIDO_INVALIDO, show_alert=True)

    async def test_cart_screen_marks_lines_and_hides_checkout_when_blocked(self):
        linhas = [self.linha("SSD", 2, "54.99", antes="49.99"), self.linha("RAM", 3, "10.00", stock=1, pid=8)]
        await self._run(customer.carrinho_ver, "carrinho_ver",
                        ver_carrinho_async={"return_value": (linhas, Decimal("139.98"))})
        texto, botoes, parse_mode = self._ecra()
        self.assertIsNone(parse_mode)
        self.assertIn("• 2× SSD — 109.98€ ⚠️ preço alterado: 49.99€ → 54.99€", texto)
        self.assertIn("• 3× RAM — 30.00€ ⚠️ só há 1 em stock", texto)
        self.assertIn("Total: 139.98€", texto)
        dados = [d for _, d in botoes]
        self.assertEqual(dados[:3], ["carrinho_menos_7", "carrinho_mais_7", "carrinho_remover_7"])
        self.assertNotIn("carrinho_finalizar", dados)
        self.assertEqual(dados[-2:], ["menu_catalogo", "menu_inicio"])

    async def test_price_change_alone_still_allows_checkout(self):
        await self._run(customer.carrinho_ver, "carrinho_ver",
                        ver_carrinho_async={"return_value": ([self.linha(preco="54.99", antes="49.99")], Decimal("54.99"))})
        self.assertIn(("✅ Finalizar compra", "carrinho_finalizar"), self._ecra()[1])

    async def test_empty_cart(self):
        await self._run(customer.carrinho_ver, "carrinho_ver", ver_carrinho_async={"return_value": ([], Decimal("0"))})
        texto, botoes, _ = self._ecra()
        self.assertEqual(texto, "🛒 O teu carrinho está vazio.")
        self.assertEqual([d for _, d in botoes], ["menu_catalogo", "menu_inicio"])

    async def test_plus_at_a_limit_says_why_and_redraws(self):
        await self._run(customer.carrinho_mais, "carrinho_mais_7",
                        alterar_quantidade_async={"return_value": ("limite_quantidade", 99)},
                        ver_carrinho_async={"return_value": ([self.linha(quantidade=99)], Decimal("4950.00"))})
        self.query.answer.assert_awaited_once_with("Máximo de 99 unidades por produto.")
        self.assertIn("99× SSD", self._ecra()[0])

    async def test_checkout_shows_the_saved_screen_with_new_prices_marked(self):
        snap = SimpleNamespace(nonce=NONCE, total_centimos=6498, linhas=[
            {"produto_id": 7, "nome": "SSD", "quantidade": 1, "preco_unitario_centimos": 5499},
            {"produto_id": 8, "nome": "RAM", "quantidade": 1, "preco_unitario_centimos": 999}])
        await self._run(customer.carrinho_finalizar, "carrinho_finalizar",
                        preparar_confirmacao_carrinho_async={"return_value": ("ok", snap, {7})})
        texto, botoes, parse_mode = self._ecra()
        self.assertIsNone(parse_mode)
        self.assertIn("• 1× SSD — 54.99€ ⚠️ preço alterado\n• 1× RAM — 9.99€\n\nTotal: 64.98€", texto)
        self.assertEqual(botoes, [("✅ Confirmar", f"confirmar_encomenda_{NONCE}"),
                                  ("🔙 Voltar ao carrinho", "carrinho_ver")])

    async def test_checkout_of_an_empty_or_blocked_cart_shows_the_cart(self):
        for resultado in (("vazio", None, set()), ("bloqueado", [], set())):
            await self._run(customer.carrinho_finalizar, "carrinho_finalizar",
                            preparar_confirmacao_carrinho_async={"return_value": resultado},
                            ver_carrinho_async={"return_value": ([], Decimal("0"))})
            self.assertEqual(self._ecra()[0], "🛒 O teu carrinho está vazio.")

    async def test_repeat_order_reports_what_was_reduced_or_skipped(self):
        await self._run(customer.repetir_encomenda, "repetir_encomenda_5",
                        repetir_encomenda_async={"return_value": (["SSD"], ["RAM"], ["GPU"])},
                        ver_carrinho_async={"return_value": ([self.linha()], Decimal("50.00"))})
        texto = self._ecra()[0]
        self.assertIn("Nada foi encomendado", texto)
        self.assertIn("Com menos unidades (stock ou limite): RAM", texto)
        self.assertIn("Não adicionados (indisponíveis ou limite de 20 produtos): GPU", texto)
        self.query.answer.reset_mock()
        await self._run(customer.repetir_encomenda, "repetir_encomenda_5", repetir_encomenda_async={"return_value": None})
        self.query.answer.assert_awaited_once_with(MENSAGEM_PEDIDO_INVALIDO, show_alert=True)

    async def test_cart_screen_fits_telegram_at_20_long_lines(self):
        linhas = [self.linha("x" * 200, 99, "99999.99", antes="1.00", stock=1, pid=i) for i in range(1, 21)]
        await self._run(customer.carrinho_ver, "carrinho_ver",
                        ver_carrinho_async={"return_value": (linhas, Decimal("197999980.20"))})
        self.assertLess(len(self._ecra()[0]), 4096)

    def test_new_callbacks_are_allowed_and_routed(self):
        rotas = {
            "carrinho_ver": customer.carrinho_ver, "carrinho_finalizar": customer.carrinho_finalizar,
            "carrinho_add_7": customer.carrinho_add, "carrinho_mais_7": customer.carrinho_mais,
            "carrinho_menos_7": customer.carrinho_menos, "carrinho_remover_7": customer.carrinho_remover,
            "repetir_encomenda_5": customer.repetir_encomenda, "encomendar_7": customer.carrinho_add,
        }
        for data, handler in rotas.items():
            self.assertEqual(validar_callback(data), data)
            self.assertEqual(encontrar_rota(data), (handler, False), data)

    def test_main_menu_and_product_screen_lead_to_the_cart(self):
        menu = [d for _, d in _botoes(keyboards.teclado_menu_principal())]
        self.assertIn("carrinho_ver", menu)
        produto = SimpleNamespace(id=7, stock_atual=1, categoria_id=1)
        self.assertEqual([d for _, d in _botoes(keyboards.teclado_produto(produto))],
                         ["carrinho_add_7", "carrinho_ver", "cat_1"])


class LojaHandlerTests(SimpleTestCase):
    """Stage 4: the shop's own name and welcome text, and the admin menu from the database flag."""

    async def test_start_shows_the_shop_name_and_welcome_text_escaped(self):
        from telegram_bot.handlers import commands
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        loja = SimpleNamespace(nome="Loja *Top*", texto_boas_vindas="Promo_de [verão]", imagem_boas_vindas=None)
        with patch.object(commands.services, "get_or_create_utilizador",
                          AsyncMock(return_value=(SimpleNamespace(nome="Ana", idioma=""), True))), \
             patch.object(commands.services, "obter_loja_async", AsyncMock(return_value=loja)), \
             patch.object(commands.services, "e_admin", AsyncMock(return_value=True)):
            await inspect.unwrap(commands.start)(update, MagicMock())
        args, kwargs = update.message.reply_text.await_args
        self.assertEqual(args[0], "Olá, *Ana*! Bem-vindo! 👋\n\n*Loja *\\**Top*\\***\nPromo\\_de \\[verão]")
        self.assertIn(("🔐 Painel Admin", "admin_menu"), _botoes(kwargs["reply_markup"]))

    async def test_admin_command_uses_the_database_check_and_shop_name(self):
        from telegram_bot.handlers import commands
        update = MagicMock()
        update.message.reply_text = AsyncMock()
        update.effective_user.id = 42
        loja = SimpleNamespace(nome="Jarvis PCs", texto_boas_vindas="")
        with patch.object(commands.services, "e_admin", AsyncMock(return_value=False)) as e_admin:
            await inspect.unwrap(commands.admin_command)(update, MagicMock())
        e_admin.assert_awaited_once_with(42)
        update.message.reply_text.assert_awaited_once_with("⛔ Acesso negado.")
        update.message.reply_text.reset_mock()
        with patch.object(commands.services, "e_admin", AsyncMock(return_value=True)), \
             patch.object(commands.services, "obter_loja_async", AsyncMock(return_value=loja)):
            await inspect.unwrap(commands.admin_command)(update, MagicMock())
        self.assertTrue(update.message.reply_text.await_args.args[0].startswith("🔐 *Painel Admin — Jarvis PCs*"))

    async def _start_com_imagem(self, imagem):
        from telegram_bot.handlers import commands
        ordem = []
        update = MagicMock()
        update.message.reply_photo = AsyncMock(side_effect=lambda **k: ordem.append("foto"))
        update.message.reply_text = AsyncMock(side_effect=lambda *a, **k: ordem.append("texto"))
        loja = SimpleNamespace(nome="Loja", texto_boas_vindas="Olá", imagem_boas_vindas=imagem)
        with patch.object(commands.services, "get_or_create_utilizador",
                          AsyncMock(return_value=(SimpleNamespace(nome="Ana", idioma=""), False))), \
             patch.object(commands.services, "obter_loja_async", AsyncMock(return_value=loja)), \
             patch.object(commands.services, "e_admin", AsyncMock(return_value=False)):
            await inspect.unwrap(commands.start)(update, MagicMock())
        return ordem, update

    async def test_start_sends_the_shop_welcome_photo_above_the_menu(self):
        imagem = MagicMock()
        imagem.open.return_value.__enter__.return_value = "ficheiro"
        ordem, update = await self._start_com_imagem(imagem)
        self.assertEqual(ordem, ["foto", "texto"])
        update.message.reply_photo.assert_awaited_once_with(photo="ficheiro")

    async def test_a_missing_welcome_photo_still_shows_the_menu(self):
        imagem = MagicMock()
        imagem.open.side_effect = FileNotFoundError("apagada")
        with self.assertLogs("telegram_bot.handlers.commands", "WARNING"):
            ordem, _ = await self._start_com_imagem(imagem)
        self.assertEqual(ordem, ["texto"])

    def test_main_menu_shows_the_admin_button_only_for_admins(self):
        self.assertNotIn("admin_menu", [d for _, d in _botoes(keyboards.teclado_menu_principal(False))])
        self.assertIn("admin_menu", [d for _, d in _botoes(keyboards.teclado_menu_principal(True))])


class RateLimitTests(SimpleTestCase):
    """20 actions per 10 s: normal tapping never blocks; a flood gets a toast, not a pop-up."""

    def setUp(self):
        from security import decorators
        self.decorators = decorators
        self.agora = [1000.0]
        self.alvo = AsyncMock()
        self.protegido = decorators.rate_limit(self.alvo)
        for p in (patch.dict(decorators._rate_data, clear=True), patch.object(decorators, "_ultima_limpeza", 0.0),
                  patch.object(decorators, "time", SimpleNamespace(monotonic=lambda: self.agora[0]))):
            p.start()
            self.addCleanup(p.stop)

    def toque(self):
        query = MagicMock(answer=AsyncMock())
        return MagicMock(effective_user=SimpleNamespace(id=7), message=None, callback_query=query)

    async def test_two_taps_a_second_for_a_minute_are_never_blocked(self):
        for _ in range(120):
            await self.protegido(self.toque(), MagicMock())
            self.agora[0] += 0.5
        self.assertEqual(self.alvo.await_count, 120)

    async def test_a_flood_is_stopped_with_a_toast(self):
        for _ in range(self.decorators.RATE_LIMIT):
            await self.protegido(self.toque(), MagicMock())
        bloqueado = self.toque()
        await self.protegido(bloqueado, MagicMock())
        self.assertEqual(self.alvo.await_count, 20)
        bloqueado.callback_query.answer.assert_awaited_once_with("⚠️ Demasiados pedidos. Aguarda um momento.")
        self.agora[0] += self.decorators.RATE_WINDOW
        await self.protegido(self.toque(), MagicMock())
        self.assertEqual(self.alvo.await_count, 21)


class AuditoriaHandlerTests(SimpleTestCase):
    """The Telegram audit screen: readable, local time, who and what, 10 per page."""

    def registo(self, acao="CANCELAR_ENCOMENDA", nome="Cliente Ana", descricao="#3 cancelada; stock devolvido"):
        from datetime import datetime, timezone as tz
        utilizador = SimpleNamespace(nome=nome) if nome else None
        return SimpleNamespace(data_hora=datetime(2026, 7, 1, 12, 0, tzinfo=tz.utc), acao=acao,
                               utilizador_id=1 if nome else None, utilizador=utilizador, descricao=descricao)

    async def _abrir(self, data, registos, ha_mais):
        responder, pedido = AsyncMock(), AsyncMock(return_value=(registos, ha_mais))
        with patch.object(admin.services, "get_registos_auditoria", pedido), patch.object(admin, "responder", responder):
            await admin.auditoria(MagicMock(), MagicMock(), data, 1)
        args, kwargs = responder.await_args
        return pedido.await_args.args[0], args[2], _botoes(args[3]), kwargs.get("parse_mode")

    async def test_entries_are_readable_in_shop_time(self):
        registos = [self.registo(), self.registo("AJUSTE_STOCK", None, "x" * 300), self.registo("CODIGO_NOVO", None, "")]
        pagina, texto, botoes, parse_mode = await self._abrir("admin_auditoria", registos, True)
        self.assertEqual((pagina, parse_mode), (0, None))
        self.assertIn("01/07/2026 13:00 · ❌ Encomenda cancelada\n👤 Cliente Ana\n#3 cancelada; stock devolvido", texto)
        self.assertIn("📊 Ajuste de stock\n" + "x" * 199 + "…", texto)
        self.assertIn("· CODIGO_NOVO", texto)  # an unknown code is shown as stored
        self.assertEqual(botoes, [("Mais antigos ➡️", "admin_auditoria_p_1"), ("🔙 Painel Admin", "admin_menu")])

    async def test_pages_move_both_ways_and_bad_pages_fall_back_to_the_first(self):
        pagina, texto, botoes, _ = await self._abrir("admin_auditoria_p_2", [self.registo()], False)
        self.assertEqual(pagina, 2)
        self.assertTrue(texto.startswith("📜 Registos de auditoria · página 3"))
        self.assertEqual(botoes[0], ("⬅️ Mais recentes", "admin_auditoria_p_1"))
        for data in ("admin_auditoria_p_x", "admin_auditoria_p_99999", "admin_auditoria_p_-1"):
            self.assertEqual((await self._abrir(data, [self.registo()], False))[0], 0, data)
        self.assertEqual(encontrar_rota("admin_auditoria_p_3"), (admin.auditoria, True))
        self.assertEqual(validar_callback("admin_auditoria_p_3"), "admin_auditoria_p_3")

    async def test_empty_log(self):
        _, texto, botoes, _ = await self._abrir("admin_auditoria", [], False)
        self.assertEqual((texto, botoes), ("📜 Sem registos de auditoria.", [("🔙 Painel Admin", "admin_menu")]))


class ListasAdminPaginadasTests(SimpleTestCase):
    """Products, stock, orders and customers: 10 per page, with page buttons."""

    LISTAS = (
        ("admin_produtos", "admin_produtos_p_", "produtos", "get_todos_produtos"),
        ("admin_stock", "admin_stock_p_", "stock", "get_todos_produtos"),
        ("admin_encomendas", "admin_encomendas_p_", "encomendas", "get_encomendas_ativas"),
        ("admin_utilizadores", "admin_utilizadores_p_", "utilizadores", "get_todos_utilizadores"),
    )

    def linha(self):
        return SimpleNamespace(id=4, nome="Linha", preco=Decimal("1.00"), stock_atual=2, ativo=True,
                               username=None, telegram_id="99", estado="pendente", total=Decimal("1.00"),
                               utilizador=SimpleNamespace(nome="Ana"))

    async def _abrir(self, handler, servico, data, paginas):
        """paginas: {page: (rows, has_more)}; returns the pages asked, the text and the buttons."""
        responder = AsyncMock()
        pedido = AsyncMock(side_effect=lambda p: paginas.get(p, ([], False)))
        with patch.object(admin.services, servico, pedido), patch.object(admin, "responder", responder):
            await getattr(admin, handler)(MagicMock(), MagicMock(), data, 1)
        args = responder.await_args.args
        return [c.args[0] for c in pedido.await_args_list], args[2], _botoes(args[3])

    async def test_a_middle_page_has_both_page_buttons(self):
        for exato, prefixo, handler, servico in self.LISTAS:
            with self.subTest(handler):
                pedidas, texto, botoes = await self._abrir(handler, servico, f"{prefixo}2", {2: ([self.linha()], True)})
                self.assertEqual(pedidas, [2])
                self.assertIn("· página 3", texto.split("\n")[0])
                self.assertEqual(botoes[-3:], [("⬅️ Anterior", f"{prefixo}1"), ("Seguinte ➡️", f"{prefixo}3"),
                                               ("🔙 Painel Admin", "admin_menu")])
                self.assertEqual(encontrar_rota(f"{prefixo}2"), (getattr(admin, handler), True))
                self.assertEqual(validar_callback(f"{prefixo}2"), f"{prefixo}2")

    async def test_a_short_list_has_no_page_buttons_or_number(self):
        for exato, prefixo, handler, servico in self.LISTAS:
            with self.subTest(handler):
                pedidas, texto, botoes = await self._abrir(handler, servico, exato, {0: ([self.linha()], False)})
                self.assertEqual(pedidas, [0])
                self.assertNotIn("página", texto)
                self.assertEqual(len(botoes), 2)
                self.assertEqual(botoes[-1], ("🔙 Painel Admin", "admin_menu"))

    async def test_a_page_past_the_end_or_a_bad_page_shows_the_first(self):
        _, prefixo, handler, servico = self.LISTAS[0]
        pedidas, texto, _ = await self._abrir(handler, servico, f"{prefixo}7", {0: ([self.linha()], True)})
        self.assertEqual((pedidas, "· página 1" in texto), ([7, 0], True))
        for data in (f"{prefixo}x", f"{prefixo}-1", f"{prefixo}99999"):
            self.assertEqual((await self._abrir(handler, servico, data, {0: ([self.linha()], False)}))[0], [0], data)

    async def test_an_empty_list_says_so(self):
        _, prefixo, handler, servico = self.LISTAS[2]
        _, texto, botoes = await self._abrir(handler, servico, "admin_encomendas", {})
        self.assertEqual((texto, botoes), ("📋 Sem encomendas activas de momento.", [("🔙 Painel Admin", "admin_menu")]))


class TesteAoVivoTests(SimpleTestCase):
    """Fixes from the 2026-11-27 live run: order lines, cancel confirmation, no admin lockout, logging."""

    async def test_order_screen_lists_what_to_ship_and_has_a_way_back(self):
        from datetime import datetime, timezone as tz
        encomenda = SimpleNamespace(id=4, estado="confirmada", total=Decimal("169.88"),
                                    morada_entrega="Ana Silva\nRua_A 1",
                                    data_encomenda=datetime(2026, 7, 1, 12, 0, tzinfo=tz.utc),
                                    utilizador=SimpleNamespace(nome="Ana", telegram_id="7"))
        linhas = [SimpleNamespace(quantidade=2, nome_produto="RAM 16GB", produto=None, preco_unitario=Decimal("49.99"))]
        responder = AsyncMock()
        with patch.object(admin.services, "get_encomenda_detalhe", AsyncMock(return_value=encomenda)), \
             patch.object(admin.services, "get_linhas_encomenda", AsyncMock(return_value=linhas)), \
             patch.object(admin, "responder", responder):
            await admin.encomenda_detalhe(MagicMock(), MagicMock(), "admin_ver_encomenda_4", 1)
        texto, teclado = responder.await_args.args[2], responder.await_args.args[3]
        self.assertIn("• 2× RAM 16GB — 99.98€", texto)
        self.assertIn("*Morada de entrega:*\nAna Silva\nRua\\_A 1", texto)
        self.assertIn("01/07/2026 13:00", texto)  # shop time: Europe/Lisbon is UTC+1 in July
        self.assertEqual(_botoes(teclado)[-1], ("🔙 Lista de Encomendas", "admin_encomendas"))

    async def test_cancelling_a_paid_order_asks_first_and_mentions_the_refund(self):
        encomenda = SimpleNamespace(id=4, estado="confirmada", total=Decimal("169.88"))
        responder = AsyncMock()
        with patch.object(admin.services, "get_encomenda_detalhe", AsyncMock(return_value=encomenda)), \
             patch.object(admin.services, "cancelar_encomenda_db", AsyncMock()) as cancelar, \
             patch.object(admin, "responder", responder):
            await admin.encomenda_pedir_cancelamento(MagicMock(), MagicMock(), "admin_enc_pedir_cancelar_4", 1)
        cancelar.assert_not_awaited()
        self.assertIn("reembolsado na totalidade", responder.await_args.args[2])
        self.assertEqual(_botoes(responder.await_args.args[3]),
                         [("✅ Sim, cancelar", "admin_enc_cancelar_4"), ("🔙 Não, voltar", "admin_ver_encomenda_4")])
        self.assertEqual(encontrar_rota("admin_enc_pedir_cancelar_4"), (admin.encomenda_pedir_cancelamento, True))
        self.assertEqual(validar_callback("admin_enc_pedir_cancelar_4"), "admin_enc_pedir_cancelar_4")

    async def test_an_admin_cannot_block_themselves_or_another_admin(self):
        for alvo, e_admin in (("1", False), ("55", True)):
            responder, alternar = AsyncMock(), AsyncMock()
            with patch.object(admin.services, "e_admin", AsyncMock(return_value=e_admin)), \
                 patch.object(admin.services, "alternar_utilizador_ativo_async", alternar), \
                 patch.object(admin, "responder", responder):
                await admin.utilizador_toggle(MagicMock(), MagicMock(), f"admin_utilizador_{alvo}", 1)
            alternar.assert_not_awaited()
            self.assertIn("Não é possível bloquear um administrador", responder.await_args.args[2])

    def test_customer_list_shows_a_missing_username_plainly(self):
        teclado = keyboards.teclado_utilizadores_admin([SimpleNamespace(ativo=True, nome="Ana", username=None, telegram_id="7")])
        self.assertEqual(_botoes(teclado)[0][0], "✅ Ana (sem username)")

    def test_web_process_logs_the_app_at_info_but_never_httpx_urls(self):
        import logging
        self.assertEqual(logging.getLogger("core.views").getEffectiveLevel(), logging.INFO)
        self.assertGreaterEqual(logging.getLogger("httpx").getEffectiveLevel(), logging.WARNING)


class LanguageTests(SimpleTestCase):
    """Customer texts in Portuguese or English; the admin panel stays Portuguese."""

    def test_every_bot_text_has_an_english_version(self):
        import ast
        from pathlib import Path
        from telegram_bot import constants
        from telegram_bot.traducoes import EN
        textos = [constants.MENSAGEM_MENU_EXPIRADO, constants.MENSAGEM_ECRA_EXPIRADO, constants.MENSAGEM_PEDIDO_INVALIDO,
                  constants.MENSAGEM_ENCOMENDA_PENDENTE, constants.MENSAGEM_PRAZO_TERMINADO, constants.MENSAGEM_ALTERADO, constants.MENSAGEM_MINIMO,
                  constants.MENSAGEM_CARRINHO_VAZIO, constants.MENSAGEM_REPETIDA, constants.MENSAGEM_REPETIDA_REDUZIDOS,
                  constants.MENSAGEM_REPETIDA_IGNORADOS, constants.MENSAGEM_FALHA_REGISTO, constants.MENSAGEM_JA_REGISTADA,
                  constants.MENSAGEM_PAGAMENTO_A_CONFIRMAR, *constants.ROTULO_ALTERACAO.values(),
                  *constants.RESULTADO_CARRINHO.values(), *constants.MENSAGENS_NOTIFICACAO.values(),
                  *constants.ROTULO_AUDITORIA.values()]
        raiz = Path(__file__).resolve().parent.parent
        for ficheiro in ("telegram_bot/handlers/customer.py", "telegram_bot/handlers/admin.py",
                         "telegram_bot/handlers/commands.py",
                         "telegram_bot/handlers/callbacks.py", "telegram_bot/keyboards.py",
                         "telegram_bot/guards.py", "security/decorators.py"):
            for no in ast.walk(ast.parse((raiz / ficheiro).read_text(encoding="utf-8"))):
                if isinstance(no, ast.Call) and getattr(no.func, "id", None) in ("tr", "_botao") and len(no.args) > 1:
                    arg = no.args[1]  # a literal, or a choice between two (not a dict key like ROTULO["preco"])
                    for valor in (arg.body, arg.orelse) if isinstance(arg, ast.IfExp) else (arg,):
                        if isinstance(valor, ast.Constant) and isinstance(valor.value, str):
                            textos.append(valor.value)
                if isinstance(no, ast.Call) and getattr(no.func, "id", None) == "_lista":  # title, legend, empty
                    textos += [a.value for a in no.args[6:9]]
                if isinstance(no, ast.Assign) and getattr(no.targets[0], "id", None) in ("adicionar_label", "toggle_label"):
                    textos += [no.value.body.value, no.value.orelse.value]
        self.assertGreater(len(textos), 170)
        self.assertEqual([t for t in textos if t not in EN], [])

    def test_language_comes_from_the_telegram_code(self):
        from telegram_bot.traducoes import idioma_de_codigo
        for codigo, esperado in (("pt-br", "pt"), ("pt", "pt"), ("en", "en"), ("de", "en"), (None, "pt"), ("", "pt")):
            self.assertEqual(idioma_de_codigo(codigo), esperado, codigo)

    def test_main_menu_offers_the_other_language(self):
        pt = [b.callback_data for linha in keyboards.teclado_menu_principal(False).inline_keyboard for b in linha]
        en = keyboards.teclado_menu_principal(True, "en").inline_keyboard
        self.assertIn("idioma_en", pt)
        self.assertEqual([b.text for linha in en for b in linha],
                         ["🛍️ Catalogue", "🛒 Cart", "📦 My Orders", "ℹ️ Help", "🌐 Português", "🔐 Admin Panel"])
        for data in ("idioma_pt", "idioma_en"):
            self.assertEqual(validar_callback(data), data)
            self.assertIs(encontrar_rota(data)[0], customer.mudar_idioma)

    async def test_switching_saves_the_choice_and_redraws_the_menu(self):
        query, context = MagicMock(), MagicMock(user_data={})
        query.from_user.id = 7
        responder = AsyncMock()
        with patch.object(customer.services, "definir_idioma", AsyncMock()) as definir, \
             patch.object(customer.services, "e_admin", AsyncMock(return_value=False)), \
             patch.object(customer, "responder", responder):
            await customer.mudar_idioma(query, context, "idioma_en", 7)
        definir.assert_awaited_once_with(7, "en")
        self.assertEqual(context.user_data["idioma"], "en")
        self.assertEqual(responder.await_args.args[2], "What would you like to do?")

    async def test_cached_language_needs_no_database(self):
        from telegram_bot.ui import idioma
        context = MagicMock(user_data={"idioma": "en"})
        with patch("core.services.idioma_guardado", AsyncMock()) as guardado:
            self.assertEqual(await idioma(context, SimpleNamespace(id=1, language_code="pt")), "en")
        guardado.assert_not_awaited()

    def test_english_cart_and_order_texts(self):
        linha = SimpleNamespace(indisponivel=False, stock_insuficiente=True, stock=2, preco_alterado=False,
                                quantidade=3, nome="SSD", subtotal=Decimal("150.00"))
        self.assertEqual(customer._texto_carrinho([linha], Decimal("150.00"), i="en"),
                         "🛒 Cart\n\n• 3× SSD — 150.00€ ⚠️ only 2 in stock\n\nTotal: 150.00€")
        from telegram_bot.traducoes import estado
        self.assertEqual((estado("en", "enviada"), estado("pt", "enviada")), ("shipped", "enviada"))

    def test_admin_panel_in_english(self):
        menu = [b.text for linha in keyboards.teclado_admin_menu("en").inline_keyboard for b in linha]
        self.assertEqual(menu, ["📦 Products", "📊 Stock", "📋 Orders", "👥 Users", "📜 Audit log", "🔙 Main Menu"])
        enc = SimpleNamespace(id=3, estado="confirmada")
        self.assertEqual([b.text for linha in keyboards.teclado_acoes_encomenda(enc, "en").inline_keyboard for b in linha],
                         ["🚚 Mark shipped", "❌ Cancel", "🔙 Order list"])
        from django.utils import timezone
        registo = SimpleNamespace(data_hora=timezone.now(),
                                  acao="AJUSTE_STOCK", utilizador_id=None, descricao="SSD: +5")
        self.assertIn("📊 Stock adjustment\nSSD: +5", admin._texto_registo(registo, "en"))


class ProjectScanTests(SimpleTestCase):
    """Problems found in the 2026-12-24 project scan."""

    def setUp(self):
        self.query = MagicMock()
        self.query.answer = AsyncMock()
        self.query.from_user.id = 99

    async def _pagar(self, estado, dono="99"):
        encomenda = SimpleNamespace(id=5, estado=estado, utilizador=SimpleNamespace(telegram_id=dono))
        with patch.object(customer.services, "get_encomenda_detalhe", AsyncMock(return_value=encomenda)), \
             patch.object(customer, "_mostrar_pagamento", AsyncMock()) as pagamento, \
             patch.object(customer, "encomenda_detalhe", AsyncMock()) as detalhe:
            await customer.pagar_encomenda(self.query, MagicMock(), "pagar_encomenda_5", 99)
        return pagamento.await_count, detalhe.await_count

    async def test_pay_button_reopens_only_the_customers_own_pending_order(self):
        self.assertEqual(await self._pagar("pendente"), (1, 0))
        self.assertEqual(await self._pagar("confirmada"), (0, 1))
        self.query.answer.reset_mock()
        self.assertEqual(await self._pagar("pendente", dono="123"), (0, 0))
        self.query.answer.assert_awaited_once_with(MENSAGEM_PEDIDO_INVALIDO, show_alert=True)

    async def test_total_under_the_stripe_minimum_orders_nothing(self):
        from telegram_bot.constants import MENSAGEM_MINIMO
        for total, ecras in ((49, 0), (50, 1)):
            snap = SimpleNamespace(total_centimos=total, nonce=NONCE, linhas=[
                {"produto_id": 1, "nome": "Autocolante", "quantidade": 1, "preco_unitario_centimos": total}])
            self.query.answer.reset_mock()
            with patch.object(customer.services, "preparar_confirmacao_carrinho_async",
                              AsyncMock(return_value=("ok", snap, set()))), \
                 patch.object(customer, "_mostrar", AsyncMock()) as mostrar:
                await customer.carrinho_finalizar(self.query, MagicMock(), "carrinho_finalizar", 99)
            self.assertEqual(mostrar.await_count, ecras)
        with self.subTest("alert"):
            self.assertIn("0,50€", MENSAGEM_MINIMO)

    async def test_screens_still_open_from_very_old_messages(self):
        from telegram import Chat, InaccessibleMessage
        from telegram_bot import ui
        foto = MagicMock(photo=["x"])
        foto.delete = AsyncMock(side_effect=BadRequest("Message can't be deleted for everyone"))
        for mensagem in (foto, InaccessibleMessage(chat=Chat(99, "private"), message_id=1)):
            context = MagicMock()
            context.bot.send_message = AsyncMock()
            await ui.responder(SimpleNamespace(message=mensagem), context, "Olá", None)
            context.bot.send_message.assert_awaited_once()

    async def test_admin_command_opens_a_session(self):
        from telegram_bot import guards
        update = MagicMock()
        update.effective_user.id = 987654
        update.message.text = "/admin"
        self.addCleanup(guards._ultima_atividade.pop, 987654, None)
        self.assertTrue(guards._sessao_expirada(987654))
        await guards.verificar_sessao(AsyncMock())(update, MagicMock())
        self.assertFalse(guards._sessao_expirada(987654))

    def test_commands_answer_only_in_private_chats(self):
        from telegram import Chat, Message, MessageEntity, Update, User
        from telegram.ext import CommandHandler
        from telegram_bot.app import criar_app
        app = criar_app("1:x")
        comandos = [h for h in app.handlers[0] if isinstance(h, CommandHandler)]
        self.assertEqual(len(comandos), 2)
        for tipo, aceita in (("private", True), ("group", False), ("supergroup", False)):
            for h in comandos:
                texto = "/" + next(iter(h.commands))
                m = Message(1, datetime.now(timezone.utc), Chat(5, tipo), from_user=User(5, "Ana", False), text=texto,
                            entities=[MessageEntity("bot_command", 0, len(texto))])
                m.set_bot(MagicMock(username="loja_bot"))
                self.assertEqual(bool(h.check_update(Update(1, message=m))), aceita, (tipo, texto))

    async def test_long_description_fits_a_photo_caption(self):
        produto = SimpleNamespace(id=1, nome="N" * 200, descricao="d" * 5000, preco=Decimal("9.99"), stock_atual=1,
                                  categoria_id=1, imagem=None)
        with patch.object(customer.services, "get_produto", AsyncMock(return_value=produto)), \
             patch.object(customer, "responder", AsyncMock()) as responder:
            await customer.produto_detalhe(self.query, MagicMock(), "produto_1", 99)
        self.assertLessEqual(len(responder.await_args.args[2].encode("utf-16-le")) // 2, 1024)
