"""Teste do fluxo completo sem internet: IA, Telegram, Instagram e feeds simulados.

Rode com:  python -m testes.teste_fluxo
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

from src import ia, instagram, main, radar, telegram, util

# --- ambiente isolado -------------------------------------------------
TMP = Path(tempfile.mkdtemp())
util.ESTADO_DIR = TMP / "estado"
main.SAIDA_DIR = TMP / "publicacoes"
os.environ.update(TELEGRAM_BOT_TOKEN="x", TELEGRAM_CHAT_ID="42", IG_ACCESS_TOKEN="y", IG_USER_ID="1",
                  GITHUB_REPOSITORY="pedro/paragrafo-unico-bot", GEMINI_API_KEY="z")
main.RAIZ = TMP  # URLs públicas relativas ao diretório temporário
(TMP / "publicacoes").mkdir(parents=True)

# --- simulações ---------------------------------------------------------
NOTICIAS = [{"id": "n1", "fonte": "g1", "titulo": "Cinema impede cliente de entrar com pipoca comprada fora",
             "resumo": "Caso viralizou nas redes.", "link": "https://g1.globo.com/exemplo", "data": None}]
radar.coletar = lambda: NOTICIAS

POST_IA = {
    "quadro": "SEU_DIREITO",
    "slides": [
        {"tipo": "capa", "kicker": "", "titulo": "Cinema pode proibir sua pipoca?", "destaque": "pipoca",
         "subtitulo": "O que diz o Código de Defesa do Consumidor sobre levar comida de fora."},
        {"tipo": "texto", "titulo": "Venda casada", "corpo": "Condicionar a entrada à compra de produtos da "
         "própria lanchonete é venda casada, prática proibida pelo CDC — e isso vale para cinemas."},
        {"tipo": "lista", "titulo": "Na prática", "itens": ["Você pode entrar com alimentos comprados fora.",
         "O cinema pode limitar itens por segurança, como garrafas de vidro."]},
        {"tipo": "final", "titulo": "Barraram você?", "itens": ["Peça para falar com o gerente.",
         "Registre reclamação no Procon ou no consumidor.gov.br."], "cta": "Salve para a próxima sessão."},
    ],
    "legenda": "Pode levar pipoca para o cinema? Pode. #direitodoconsumidor",
    "fontes": [],
    "pontos_a_verificar": ["Confirmar o artigo do CDC sobre venda casada (art. 39, I)."],
}


def falso_gerar(sistema, usuario, temperatura=None):
    if "PAUTEIRO" in sistema:
        return json.dumps({"pautas": [{"quadro": "SEU_DIREITO", "titulo": "Pipoca no cinema",
                                       "angulo": "Venda casada no CDC", "por_que_agora": "Viralizou",
                                       "noticia_ids": ["n1"]}]}), "simulado"
    return "```json\n" + json.dumps(POST_IA, ensure_ascii=False) + "\n```", "simulado"


ia.gerar = falso_gerar

ENVIADOS: list = []
FILA_UPDATES: list = []


def falso_api(metodo, arquivos=None, **params):
    ENVIADOS.append((metodo, params))
    if metodo == "getUpdates":
        res = list(FILA_UPDATES)
        FILA_UPDATES.clear()
        return res
    if metodo == "sendMediaGroup":
        return [{"message_id": 100}]
    return {"message_id": len(ENVIADOS)}


telegram._api = falso_api
instagram.publicar_carrossel = lambda urls, legenda: (ENVIADOS.append(("IG", {"urls": urls, "legenda": legenda}))
                                                       or {"id": "ig1", "permalink": "https://instagram.com/p/x"})


def clique(dados):
    FILA_UPDATES.append({"update_id": len(ENVIADOS) + 1000,
                         "callback_query": {"id": "cb", "data": dados,
                                            "message": {"message_id": 5, "chat": {"id": 42}}}})


def texto(t):
    FILA_UPDATES.append({"update_id": len(ENVIADOS) + 2000, "message": {"text": t, "chat": {"id": 42}}})


# --- roteiro ------------------------------------------------------------
main.cmd_pautas()
lotes = util.ler_estado("pautas", {})
lote_id = list(lotes)[-1]
print("1) Pautas enviadas:", [p["titulo"] for p in lotes[lote_id]["pautas"]])

clique(f"p|{lote_id}|0")
main.cmd_ciclo()
posts = util.ler_estado("posts", {})
pid = list(posts)[-1]
print("2) Post gerado:", posts[pid]["status"], len(posts[pid]["imagens"]), "imagens")
assert "—" not in json.dumps(posts[pid], ensure_ascii=False), "travessão não foi removido"

clique(f"r|{pid}")
main.cmd_ciclo()
texto("deixe mais curto")
main.cmd_ciclo()
posts = util.ler_estado("posts", {})
pid2 = sorted(posts, key=lambda k: posts[k]["criado_em"])[-1]
print("3) Refeito:", posts[pid]["status"], "->", posts[pid2]["status"])

clique(f"n|{pid2}")
main.cmd_ciclo()
main.cmd_publicar()
posts = util.ler_estado("posts", {})
print("4) Publicação:", posts[pid2]["status"], posts[pid2].get("link"))
ig = [e for e in ENVIADOS if e[0] == "IG"][0][1]
print("   URLs:", ig["urls"][0])
assert posts[pid2]["status"] == "publicado"
assert ig["urls"][0].startswith("https://raw.githubusercontent.com/pedro/paragrafo-unico-bot/main/publicacoes/")
assert "Não substitui consulta" in ig["legenda"]

amostra = Path("/tmp/amostra_pipoca")
shutil.rmtree(amostra, ignore_errors=True)
shutil.copytree(TMP / "publicacoes" / pid2, amostra)
print("OK: fluxo completo funcionando. Artes de amostra em", amostra)
