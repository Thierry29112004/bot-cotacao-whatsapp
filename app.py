import os
import json
import sqlite3
import logging
from logging.handlers import RotatingFileHandler
from contextlib import closing

import requests
from dotenv import load_dotenv
from flask import Flask, request, jsonify, abort

load_dotenv()

app = Flask(__name__)

# =========================================================
# CONFIGURAÇÕES
# =========================================================
DATABASE = "clientes.db"

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID", "")
VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "")
APP_SECRET = os.getenv("APP_SECRET", "")
PORT = int(os.getenv("PORT", "5000"))

GRAPH_VERSION = "v23.0"

SERVICOS = {
    "1": "instalacao",
    "2": "manutencao",
    "3": "suporte",
    "4": "outro"
}

NOMES_SERVICOS = {
    "instalacao": "Instalação",
    "manutencao": "Manutenção",
    "suporte": "Suporte técnico",
    "outro": "Outro"
}

URGENCIAS = {
    "1": "hoje",
    "2": "amanha",
    "3": "essa semana",
    "4": "sem urgencia"
}

NOMES_URGENCIAS = {
    "hoje": "Hoje",
    "amanha": "Amanhã",
    "essa semana": "Essa semana",
    "sem urgencia": "Sem urgência"
}


# =========================================================
# LOGS
# =========================================================
def configurar_logs():
    if not app.logger.handlers:
        handler = RotatingFileHandler(
            "app.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8"
        )
        formatter = logging.Formatter(
            "[%(asctime)s] %(levelname)s in %(module)s: %(message)s"
        )
        handler.setFormatter(formatter)
        handler.setLevel(logging.INFO)
        app.logger.addHandler(handler)

    app.logger.setLevel(logging.INFO)
    app.logger.info("Logs configurados com sucesso.")


# =========================================================
# BANCO DE DADOS
# =========================================================
def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with closing(get_db()) as conn:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS clientes (
                    telefone TEXT PRIMARY KEY,
                    etapa TEXT NOT NULL,
                    servico TEXT DEFAULT '',
                    cidade_bairro TEXT DEFAULT '',
                    quantidade INTEGER DEFAULT 0,
                    urgencia TEXT DEFAULT '',
                    detalhes TEXT DEFAULT '',
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS mensagens_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telefone TEXT NOT NULL,
                    direcao TEXT NOT NULL,
                    conteudo TEXT NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            """)
    app.logger.info("Banco inicializado com sucesso.")


def buscar_cliente(telefone):
    with closing(get_db()) as conn:
        row = conn.execute(
            "SELECT * FROM clientes WHERE telefone = ?",
            (telefone,)
        ).fetchone()
        return dict(row) if row else None


def criar_cliente(telefone):
    with closing(get_db()) as conn:
        with conn:
            conn.execute("""
                INSERT OR REPLACE INTO clientes
                (telefone, etapa, servico, cidade_bairro, quantidade, urgencia, detalhes)
                VALUES (?, ?, '', '', 0, '', '')
            """, (telefone, "aguardando_inicio"))

    return buscar_cliente(telefone)


def atualizar_cliente(
    telefone,
    etapa=None,
    servico=None,
    cidade_bairro=None,
    quantidade=None,
    urgencia=None,
    detalhes=None
):
    cliente = buscar_cliente(telefone)
    if not cliente:
        cliente = criar_cliente(telefone)

    etapa_final = etapa if etapa is not None else cliente["etapa"]
    servico_final = servico if servico is not None else cliente["servico"]
    cidade_final = cidade_bairro if cidade_bairro is not None else cliente["cidade_bairro"]
    quantidade_final = quantidade if quantidade is not None else cliente["quantidade"]
    urgencia_final = urgencia if urgencia is not None else cliente["urgencia"]
    detalhes_final = detalhes if detalhes is not None else cliente["detalhes"]

    with closing(get_db()) as conn:
        with conn:
            conn.execute("""
                UPDATE clientes
                SET etapa = ?,
                    servico = ?,
                    cidade_bairro = ?,
                    quantidade = ?,
                    urgencia = ?,
                    detalhes = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE telefone = ?
            """, (
                etapa_final,
                servico_final,
                cidade_final,
                quantidade_final,
                urgencia_final,
                detalhes_final,
                telefone
            ))


def resetar_cliente(telefone):
    atualizar_cliente(
        telefone=telefone,
        etapa="aguardando_inicio",
        servico="",
        cidade_bairro="",
        quantidade=0,
        urgencia="",
        detalhes=""
    )


def registrar_log_mensagem(telefone, direcao, conteudo):
    with closing(get_db()) as conn:
        with conn:
            conn.execute("""
                INSERT INTO mensagens_log (telefone, direcao, conteudo)
                VALUES (?, ?, ?)
            """, (telefone, direcao, conteudo))


# =========================================================
# UTILITÁRIOS
# =========================================================
def normalizar_texto(texto):
    return (texto or "").strip().lower()


def mensagem_parece_cotacao(msg):
    msg = normalizar_texto(msg)
    palavras = [
        "cotacao", "cotação", "orcamento", "orçamento",
        "quanto fica", "qual valor", "preco", "preço",
        "quero orçamento", "preciso de orçamento",
        "quero cotação", "preciso de cotação",
        "orcar", "orçar"
    ]
    return any(p in msg for p in palavras)


def identificar_servico_por_texto(msg):
    msg = normalizar_texto(msg)

    if any(p in msg for p in ["instala", "instalar", "instalação"]):
        return "instalacao"

    if any(p in msg for p in ["manuten", "conserto", "reparo"]):
        return "manutencao"

    if any(p in msg for p in ["suporte", "ajuda técnica", "suporte técnico"]):
        return "suporte"

    return None


def menu_servicos():
    return (
        "Olá! Tudo bem?\n"
        "Vou te ajudar com sua cotação.\n\n"
        "Qual serviço você precisa?\n"
        "1. Instalação\n"
        "2. Manutenção\n"
        "3. Suporte técnico\n"
        "4. Outro\n\n"
        "Se preferir, também pode escrever o nome do serviço."
    )


def perguntar_local():
    return "Perfeito. Me informe a cidade e, se possível, o bairro onde será realizado o serviço."


def perguntar_quantidade():
    return "Quantos equipamentos, pontos ou unidades precisam desse serviço?"


def perguntar_urgencia():
    return (
        "Qual a urgência?\n"
        "1. Hoje\n"
        "2. Amanhã\n"
        "3. Essa semana\n"
        "4. Sem urgência"
    )


def perguntar_detalhes():
    return (
        "Agora me envie mais detalhes do serviço.\n"
        "Se quiser, também pode mandar foto, vídeo ou documento."
    )


def tentar_converter_quantidade(texto):
    texto = normalizar_texto(texto)

    mapa = {
        "um": 1, "uma": 1,
        "dois": 2, "duas": 2,
        "tres": 3, "três": 3,
        "quatro": 4, "cinco": 5,
        "seis": 6, "sete": 7,
        "oito": 8, "nove": 9,
        "dez": 10
    }

    if texto.isdigit():
        return int(texto)

    return mapa.get(texto)


def calcular_cotacao(servico, quantidade, urgencia):
    if servico == "instalacao":
        total = 120 * quantidade
    elif servico == "manutencao":
        total = 100 * quantidade
    elif servico == "suporte":
        total = 80
    else:
        return None

    if urgencia == "hoje":
        total += 50
    elif urgencia == "amanha":
        total += 30

    return total


def montar_resumo(cliente, valor=None):
    servico_nome = NOMES_SERVICOS.get(cliente["servico"], cliente["servico"])
    urgencia_nome = NOMES_URGENCIAS.get(cliente["urgencia"], cliente["urgencia"])

    resposta = (
        "Perfeito. Segue o resumo da sua solicitação:\n"
        f"- Serviço: {servico_nome}\n"
        f"- Local: {cliente['cidade_bairro']}\n"
        f"- Quantidade: {cliente['quantidade']}\n"
        f"- Urgência: {urgencia_nome}\n"
        f"- Detalhes: {cliente['detalhes']}\n"
    )

    if valor is not None:
        resposta += f"\nValor estimado: R$ {valor:.2f}\n"
        resposta += "Se desejar, posso seguir com o atendimento para confirmação final."
    else:
        resposta += "\nRecebi suas informações e sua solicitação será analisada para envio da cotação final."

    return resposta


# =========================================================
# FLUXO DA CONVERSA
# =========================================================
def processar_mensagem(telefone, mensagem):
    cliente = buscar_cliente(telefone)
    if not cliente:
        cliente = criar_cliente(telefone)

    msg = normalizar_texto(mensagem)
    registrar_log_mensagem(telefone, "entrada", mensagem)

    comandos_reiniciar = ["reiniciar", "menu", "começar", "comecar", "inicio", "início"]
    if msg in comandos_reiniciar:
        atualizar_cliente(telefone, etapa="aguardando_servico")
        resposta = menu_servicos()
        registrar_log_mensagem(telefone, "saida", resposta)
        return resposta

    if cliente["etapa"] == "aguardando_inicio":
        servico_detectado = identificar_servico_por_texto(msg)

        if mensagem_parece_cotacao(msg):
            if servico_detectado:
                atualizar_cliente(
                    telefone,
                    etapa="aguardando_local",
                    servico=servico_detectado
                )
                resposta = (
                    f"Perfeito. Serviço identificado: {NOMES_SERVICOS[servico_detectado]}.\n"
                    + perguntar_local()
                )
            else:
                atualizar_cliente(telefone, etapa="aguardando_servico")
                resposta = menu_servicos()

            registrar_log_mensagem(telefone, "saida", resposta)
            return resposta

        resposta = (
            "Olá! Para fazer uma cotação, me envie uma mensagem como:\n"
            "- Quero cotação\n"
            "- Preciso de orçamento\n"
            "- Qual o valor do serviço?"
        )
        registrar_log_mensagem(telefone, "saida", resposta)
        return resposta

    if cliente["etapa"] == "aguardando_servico":
        servico_detectado = None

        if msg in SERVICOS:
            servico_detectado = SERVICOS[msg]
        else:
            servico_detectado = identificar_servico_por_texto(msg)

        if servico_detectado:
            atualizar_cliente(
                telefone,
                etapa="aguardando_local",
                servico=servico_detectado
            )
            resposta = perguntar_local()
        else:
            resposta = (
                "Por favor, escolha uma opção válida:\n"
                "1. Instalação\n"
                "2. Manutenção\n"
                "3. Suporte técnico\n"
                "4. Outro"
            )

        registrar_log_mensagem(telefone, "saida", resposta)
        return resposta

    if cliente["etapa"] == "aguardando_local":
        atualizar_cliente(
            telefone,
            etapa="aguardando_quantidade",
            cidade_bairro=mensagem.strip()
        )
        resposta = perguntar_quantidade()
        registrar_log_mensagem(telefone, "saida", resposta)
        return resposta

    if cliente["etapa"] == "aguardando_quantidade":
        quantidade = tentar_converter_quantidade(msg)

        if quantidade is None or quantidade <= 0:
            resposta = "Por favor, informe uma quantidade válida. Exemplo: 1, 2, 3..."
            registrar_log_mensagem(telefone, "saida", resposta)
            return resposta

        atualizar_cliente(
            telefone,
            etapa="aguardando_urgencia",
            quantidade=quantidade
        )
        resposta = perguntar_urgencia()
        registrar_log_mensagem(telefone, "saida", resposta)
        return resposta

    if cliente["etapa"] == "aguardando_urgencia":
        if msg in URGENCIAS:
            atualizar_cliente(
                telefone,
                etapa="aguardando_detalhes",
                urgencia=URGENCIAS[msg]
            )
            resposta = perguntar_detalhes()
        else:
            resposta = (
                "Por favor, escolha uma opção válida:\n"
                "1. Hoje\n"
                "2. Amanhã\n"
                "3. Essa semana\n"
                "4. Sem urgência"
            )

        registrar_log_mensagem(telefone, "saida", resposta)
        return resposta

    if cliente["etapa"] == "aguardando_detalhes":
        atualizar_cliente(telefone, detalhes=mensagem.strip())
        cliente_atualizado = buscar_cliente(telefone)

        valor = calcular_cotacao(
            cliente_atualizado["servico"],
            cliente_atualizado["quantidade"],
            cliente_atualizado["urgencia"]
        )

        resposta = montar_resumo(cliente_atualizado, valor)
        resetar_cliente(telefone)

        registrar_log_mensagem(telefone, "saida", resposta)
        return resposta

    resposta = "Não consegui entender. Digite 'menu' para iniciar novamente."
    registrar_log_mensagem(telefone, "saida", resposta)
    return resposta


# =========================================================
# WHATSAPP CLOUD API
# =========================================================
def enviar_texto_whatsapp(destino, texto):
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        app.logger.error("WHATSAPP_TOKEN ou PHONE_NUMBER_ID não configurados.")
        return None

    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": destino,
        "type": "text",
        "text": {"body": texto}
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        app.logger.info("Envio WhatsApp status=%s body=%s", response.status_code, response.text)

        if not response.ok:
            app.logger.error("Falha ao enviar mensagem para %s", destino)

        return response
    except requests.RequestException as exc:
        app.logger.exception("Erro ao enviar mensagem ao WhatsApp: %s", exc)
        return None


def extrair_mensagem_whatsapp(payload):
    try:
        entry = payload["entry"][0]
        changes = entry["changes"][0]
        value = changes["value"]

        if "messages" not in value or "contacts" not in value:
            return None, None

        mensagem = value["messages"][0]
        contato = value["contacts"][0]
        telefone = contato["wa_id"]

        if mensagem["type"] == "text":
            return telefone, mensagem["text"]["body"]

        if mensagem["type"] == "interactive":
            interactive = mensagem.get("interactive", {})
            if interactive.get("type") == "button_reply":
                return telefone, interactive["button_reply"].get("title", "")
            if interactive.get("type") == "list_reply":
                return telefone, interactive["list_reply"].get("title", "")

        return telefone, "[mensagem não textual]"
    except (KeyError, IndexError, TypeError):
        app.logger.exception("Não foi possível extrair mensagem do payload.")
        return None, None


# =========================================================
# ROTAS
# =========================================================
@app.route("/", methods=["GET"])
def home():
    return jsonify({"status": "ok", "mensagem": "API de cotação no WhatsApp funcionando."})


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "healthy"}), 200


@app.route("/webhook", methods=["GET"])
def verificar_webhook():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        app.logger.info("Webhook validado com sucesso.")
        return challenge, 200

    app.logger.warning("Falha na validação do webhook.")
    return "Token de verificação inválido.", 403


@app.route("/webhook", methods=["POST"])
def receber_webhook():
    payload = request.get_json(silent=True) or {}
    app.logger.info("Webhook recebido: %s", json.dumps(payload, ensure_ascii=False))

    telefone, mensagem = extrair_mensagem_whatsapp(payload)

    if telefone and mensagem:
        resposta = processar_mensagem(telefone, mensagem)
        enviar_texto_whatsapp(telefone, resposta)

    return jsonify({"status": "ok"}), 200


@app.route("/teste", methods=["POST"])
def teste_local():
    token = request.headers.get("X-App-Secret", "")
    if APP_SECRET and token != APP_SECRET:
        abort(401)

    data = request.get_json(silent=True) or {}
    telefone = str(data.get("telefone", "")).strip()
    mensagem = str(data.get("mensagem", "")).strip()

    if not telefone or not mensagem:
        return jsonify({"erro": "Campos 'telefone' e 'mensagem' são obrigatórios."}), 400

    resposta = processar_mensagem(telefone, mensagem)
    return jsonify({
        "telefone": telefone,
        "mensagem_recebida": mensagem,
        "resposta": resposta
    })


# =========================================================
# INICIALIZAÇÃO
# =========================================================
configurar_logs()
init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, debug=False)