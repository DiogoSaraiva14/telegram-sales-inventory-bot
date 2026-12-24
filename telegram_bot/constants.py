"""Static labels and message templates shown to Telegram users."""

MENSAGENS_NOTIFICACAO = {
    'pagamento_confirmado': (  # sent when the Stripe webhook confirms the payment
        "✅ *Pagamento confirmado!*\n\n"
        "📦 Encomenda #{id}\n"
        "💶 Total: {total:.2f}€\n\n"
        "O teu pagamento foi recebido. Estamos a preparar o teu pedido! 🙏"
    ),
    'alerta_admin': (  # to every Telegram admin when an order is paid
        "🛎️ *Nova encomenda paga!*\n\n"
        "📦 Encomenda #{id}\n"
        "💶 Total: {total:.2f}€\n\n"
        "Abre /admin para a preparar."
    ),
    'confirmada': (
        "✅ *A tua encomenda foi confirmada!*\n\n"
        "📦 Encomenda #{id}\n"
        "💶 Total: {total:.2f}€\n\n"
        "Estamos a preparar o teu pedido. Receberás uma notificação quando for enviado."
    ),
    'enviada': (
        "🚚 *A tua encomenda foi enviada!*\n\n"
        "📦 Encomenda #{id}\n"
        "💶 Total: {total:.2f}€\n\n"
        "O teu pedido está a caminho. Aguarda a entrega em breve."
    ),
    'entregue': (
        "📬 *A tua encomenda foi entregue!*\n\n"
        "📦 Encomenda #{id}\n"
        "💶 Total: {total:.2f}€\n\n"
        "Obrigado pela tua compra! Esperamos que fiques satisfeito. 🙏"
    ),
    'cancelada': (
        "❌ *A tua encomenda foi cancelada.*\n\n"
        "📦 Encomenda #{id}\n"
        "💶 Total: {total:.2f}€\n\n"
        "Se não solicitaste este cancelamento, contacta o suporte."
    ),
    'reembolsada': (
        "❌ *A tua encomenda foi cancelada.*\n\n"
        "📦 Encomenda #{id}\n"
        "💶 Total: {total:.2f}€\n\n"
        "O valor pago foi reembolsado na totalidade. Pode demorar alguns dias a aparecer na tua conta."
    ),
}

# Audit actions as admins read them; an unknown code is shown as it is stored.
ROTULO_AUDITORIA = {
    'CRIAR_ENCOMENDA': "🛒 Encomenda criada",
    'PAGAMENTO_CONFIRMADO': "💳 Pagamento confirmado",
    'PAGAMENTO_EXPIRADO': "⌛ Pagamento expirado",
    'PAGAMENTO_REEMBOLSADO': "↩️ Pagamento reembolsado",
    'CANCELAR_ENCOMENDA': "❌ Encomenda cancelada",
    'CANCELAR_ENCOMENDA_EXPIRADA': "⌛ Encomenda cancelada (prazo de pagamento)",
    'ENCOMENDA_ENVIADA': "🚚 Encomenda enviada",
    'ENCOMENDA_ENTREGUE': "📬 Encomenda entregue",
    'ADMIN_ENVIAR_ENCOMENDA': "🚚 Encomenda enviada (painel Telegram)",
    'ADMIN_ENTREGAR_ENCOMENDA': "📬 Encomenda entregue (painel Telegram)",
    'ADMIN_CANCELAR_ENCOMENDA': "❌ Encomenda cancelada (painel Telegram)",
    'AJUSTE_STOCK': "📊 Ajuste de stock",
    'ATIVAR_PRODUTO': "✅ Produto ativado",
    'DESATIVAR_PRODUTO': "🚫 Produto desativado",
    'BLOQUEAR_UTILIZADOR': "🚫 Utilizador bloqueado",
    'NOTIFICACAO_FALHADA': "📵 Notificação falhada",
    'ANONIMIZAR_UTILIZADOR': "🗑️ Cliente anonimizado",
    'DESBLOQUEAR_UTILIZADOR': "✅ Utilizador desbloqueado",
}

ESTADO_EMOJI = {
    'pendente': '🕐',
    'confirmada': '✅',
    'enviada': '🚚',
    'entregue': '📬',
    'cancelada': '❌',
}

# ── Checkout (SEC-13; owner decisions D7, D8, D14, D21) ───────────────────

MENSAGEM_MENU_EXPIRADO = "Este menu já não está disponível. Abre o catálogo novamente."
MENSAGEM_ECRA_EXPIRADO = "Este ecrã expirou. Abre o carrinho para continuar."
MENSAGEM_PEDIDO_INVALIDO = "❌ Pedido inválido."
MENSAGEM_ENCOMENDA_PENDENTE = (
    "Já tens uma encomenda por pagar (#{id}). "
    "Abre-a para pagar, ou espera que o prazo de pagamento termine."
)
MENSAGEM_PRAZO_TERMINADO = "O prazo de pagamento desta encomenda terminou."
MENSAGEM_ALTERADO = "⚠️ Algo mudou desde que abriste este ecrã. Nada foi encomendado."
MENSAGEM_MINIMO = "O pagamento com cartão exige um total de pelo menos 0,50€. Junta mais produtos ao carrinho."
ROTULO_ALTERACAO = {
    'preco': "⚠️ preço alterado: {antes:.2f}€ → {depois:.2f}€",
    'stock': "⚠️ sem stock suficiente",
    'inativo': "⚠️ indisponível",
    'removido': "⚠️ indisponível",
    'carrinho': "⚠️ o carrinho mudou depois de abrires este ecrã",
}

# ── Carrinho (cart design, Stage 3) ───────────────────────────────────────

MENSAGEM_CARRINHO_VAZIO = "🛒 O teu carrinho está vazio."
RESULTADO_CARRINHO = {
    'adicionado': "🛒 Adicionado ao carrinho ({quantidade}).",
    'removido': "🗑 Removido do carrinho.",
    'limite_stock': "Não há mais stock deste produto.",
    'limite_quantidade': "Máximo de 99 unidades por produto.",
    'limite_linhas': "O carrinho já tem 20 produtos diferentes.",
    'indisponivel': "❌ Este produto não está disponível.",
    'inexistente': "Este produto já não está no carrinho.",
}
MENSAGEM_REPETIDA = "🔁 Os produtos da encomenda foram juntos ao carrinho, aos preços atuais. Nada foi encomendado."
MENSAGEM_REPETIDA_REDUZIDOS = "Com menos unidades (stock ou limite): {nomes}"
MENSAGEM_REPETIDA_IGNORADOS = "Não adicionados (indisponíveis ou limite de 20 produtos): {nomes}"
MENSAGEM_FALHA_REGISTO = "❌ Não foi possível registar a encomenda. Tenta novamente."
MENSAGEM_JA_REGISTADA = "Esta encomenda já foi registada."
MENSAGEM_PAGAMENTO_A_CONFIRMAR = (
    "⏳ O pagamento da encomenda #{id} está a ser confirmado. "
    "Não voltes a pagar. Receberás uma mensagem quando a confirmação chegar."
)
