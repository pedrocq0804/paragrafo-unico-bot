"""Teste das falhas de publicação: erro de configuração, botões e comandos de nova tentativa,
e tentativa automática em erro passageiro. Rode com: python -m testes.teste_falha"""
from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path

from src import instagram, main, telegram, util

TMP = Path(tempfile.mkdtemp())
util.ESTADO_DIR = TMP / "estado"
main.RAIZ = TMP
os.environ.update(TELEGRAM_BOT_TOKEN="x", TELEGRAM_CHAT_ID="42", IG_ACCESS_TOKEN="EAAy", IG_USER_ID="1",
                  GITHUB_REPOSITORY="pedro/repo")
os.environ.pop("GITHUB_ACTIONS", None)

ENVIADOS: list = []
FILA: list = []


def falso_api(metodo, arquivos=None, **params):
    ENVIADOS.append((metodo, params))
    if metodo == "getUpdates":
        r = list(FILA)
        FILA.clear()
        return r
    return {"message_id": len(ENVIADOS)}


telegram._api = falso_api
MODO = {"erro": "bloqueado"}


def falso_publicar(urls, legenda):
    if MODO["erro"] == "bloqueado":
        raise instagram.ErroInstagram("1/media", {"message": "API access blocked.", "code": 200,
                                                  "type": "OAuthException", "error_subcode": 5258005})
    if MODO["erro"] == "passageiro":
        raise instagram.ErroInstagram("1/media", {"message": "x", "code": 2, "is_transient": True})
    return {"id": "ig1", "permalink": "https://instagram.com/p/ok"}


instagram.publicar_carrossel = falso_publicar
main.config = lambda: {**util.config(), "rotina": {**util.config()["rotina"], "story_apos_post": False}}


def clique(d):
    FILA.append({"update_id": len(ENVIADOS) + 1000,
                 "callback_query": {"id": "cb", "data": d, "message": {"message_id": 9, "chat": {"id": 42}}}})


def texto(t):
    FILA.append({"update_id": len(ENVIADOS) + 2000, "message": {"text": t, "chat": {"id": 42}}})


def post(status="agendado"):
    util.salvar_estado("posts", {"P1": {"status": status, "criado_em": util.agora().isoformat(),
                                        "publicar_em": util.agora().isoformat(), "pauta": {"titulo": "Teste TAF"},
                                        "quadro": "SEU_DIREITO", "legenda": "x", "imagens": ["publicacoes/P1/slide01.png"],
                                        "msg_id": 5}})


def st():
    return util.ler_estado("posts", {})["P1"]


# 1) erro de configuração: vira erro_publicacao e manda botões + dica em português
post()
main.cmd_publicar()
p = st()
assert p["status"] == "erro_publicacao", p
msg = [e for e in ENVIADOS if e[0] == "sendMessage"][-1][1]
assert "bloqueou o acesso do app" in msg["text"] and "t|P1" in str(msg["reply_markup"]), msg
print("1) Erro de configuração: botões e dica enviados")

# 2) botão "Tentar de novo agora" -> publica na próxima volta
MODO["erro"] = None
clique("t|P1")
main.cmd_ciclo()
assert st()["status"] == "agendado"
main.cmd_publicar()
assert st()["status"] == "publicado", st()
print("2) Tentar de novo agora: publicado")

# 3) botão "Reagendar" -> vai para o próximo horário livre
MODO["erro"] = "bloqueado"
post()
main.cmd_publicar()
clique("g|P1")
main.cmd_ciclo()
p = st()
assert p["status"] == "agendado" and datetime.fromisoformat(p["publicar_em"]) > util.agora(), p
print("3) Reagendar:", datetime.fromisoformat(p["publicar_em"]).strftime("%d/%m %H:%M"))

# 4) comandos /fila, /reagendar e /tentar
post()
main.cmd_publicar()
texto("/fila")
main.cmd_ciclo()
assert "Não publicados" in [e for e in ENVIADOS if e[0] == "sendMessage"][-1][1]["text"]
texto("/tentar 1")
main.cmd_ciclo()
assert st()["status"] == "agendado"
print("4) /fila lista os erros e /tentar funciona")

# 5) erro passageiro: tenta sozinho até 3 vezes antes de pedir ajuda
MODO["erro"] = "passageiro"
post()
main.cmd_publicar()
p = st()
assert p["status"] == "agendado" and p["tentativas"] == 1, p
for _ in range(2):
    pp = util.ler_estado("posts", {})
    pp["P1"]["publicar_em"] = util.agora().isoformat()
    util.salvar_estado("posts", pp)
    main.cmd_publicar()
assert st()["status"] == "erro_publicacao" and st()["tentativas"] == 3
print("5) Erro passageiro: 2 tentativas automáticas e depois botões")

# 6) botão "Vou postar à mão"
clique("m|P1")
main.cmd_ciclo()
assert st()["status"] == "pronto_para_postar_manual"
print("OK: todas as situações de falha funcionando.")
