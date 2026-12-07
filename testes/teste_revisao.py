"""Teste da apuração, da revisão e da checagem de formatação, sem internet.

Rode com:  python -m testes.teste_revisao
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from src import conteudo, ia, main, telegram, util

TMP = Path(tempfile.mkdtemp())
util.ESTADO_DIR = TMP / "estado"
main.SAIDA_DIR = TMP / "publicacoes"
main.RAIZ = TMP
os.environ.update(TELEGRAM_BOT_TOKEN="x", TELEGRAM_CHAT_ID="42", GEMINI_API_KEY="z")

APURACAO = "1. Portaria MTE nº 2.141/2026, publicada em 3/12/2026.\n2. Sete categorias, lista fechada."
ia.pesquisar = lambda sistema, pergunta: (APURACAO, [{"titulo": "gov.br", "url": "https://www.gov.br/x"}])

LONGO = "Texto que não cabe no slide de jeito nenhum. " * 30
POST_LONGO = {
    "quadro": "SEU_DIREITO",
    "slides": [
        {"tipo": "capa", "kicker": "", "titulo": "Nova portaria do trabalho", "destaque": "portaria",
         "subtitulo": "O que muda nas jornadas especiais."},
        {"tipo": "texto", "titulo": "O que diz a norma", "corpo": LONGO},
        {"tipo": "final", "titulo": "Fique atento", "itens": ["Confira a convenção coletiva da categoria."],
         "cta": "Salve este post."},
    ],
    "legenda": "Legenda. Conteúdo informativo. Não substitui consulta a um advogado.",
    "fontes": [], "pontos_a_verificar": [],
}
POST_CURTO = json.loads(json.dumps(POST_LONGO))
POST_CURTO["slides"][1]["corpo"] = "A portaria lista sete categorias que podem compensar a jornada por acordo coletivo."

CHAMADAS: list[str] = []
VIU_APURACAO: list[bool] = []


def falso_gerar(sistema, usuario, temperatura=None):
    if "AJUSTAR O TAMANHO" in sistema:
        CHAMADAS.append("enxugador")
        assert "problemas_por_slide" in usuario
        return json.dumps(dict(POST_CURTO, ajustes=["Slide 2: corpo encurtado."]), ensure_ascii=False), "simulado"
    if "REVISOR JURÍDICO" in sistema:
        CHAMADAS.append("revisor")
        VIU_APURACAO.append("apuracao_na_fonte_primaria" in usuario)
        if CHAMADAS.count("revisor") == 1:
            return "isto não é JSON", "simulado"  # força a segunda tentativa
        return json.dumps(dict(POST_LONGO, veredito="corrigido",
                               revisao=["Slide 3: trocado 'outros setores' pela lista completa."]),
                          ensure_ascii=False), "simulado"
    CHAMADAS.append("redator")
    VIU_APURACAO.append("apuracao_na_fonte_primaria" in usuario)
    return json.dumps(POST_LONGO, ensure_ascii=False), "simulado"


ia.gerar = falso_gerar
ENVIADOS: list = []


def falso_api(metodo, arquivos=None, **params):
    ENVIADOS.append((metodo, params))
    return [{"message_id": 1}] if metodo == "sendMediaGroup" else {"message_id": len(ENVIADOS)}


telegram._api = falso_api

util.salvar_estado("pautas", {"L1": {"pautas": [{"quadro": "SEU_DIREITO", "titulo": "Portaria do trabalho",
                                                 "angulo": "Jornadas especiais", "noticias": []}]}})
pid = main._gerar_post("L1", 0, aviso=False)
post = json.loads((main.SAIDA_DIR / pid / "post.json").read_text(encoding="utf-8"))

assert all(VIU_APURACAO), "redator e revisor precisam receber a apuração"
assert CHAMADAS.count("revisor") >= 2, "a revisão deveria ter tentado de novo depois do JSON inválido"
assert post["veredito"] == "corrigido" and post["revisao"]
assert "enxugador" in CHAMADAS, "o slide com texto vazando deveria ter sido encurtado"
assert post["formatacao_ajustada"] is True and post["formatacao"] == [], post["formatacao"]
assert post["apuracao"] == APURACAO and post["fontes_apuracao"][0]["titulo"] == "gov.br"
assert util.ler_estado("pautas", {})["L1"]["pautas"][0]["apuracao"]["texto"] == APURACAO, "apuração não foi guardada"
resumo = [p for m, p in ENVIADOS if m == "sendMessage"][-1]["text"]
assert "Revisão automática" in resumo and "Formatação" in resumo and "gov.br" in resumo
print("Resumo enviado ao Telegram:\n" + resumo)
print("\nOK: apuração, revisão com nova tentativa e ajuste de formatação funcionando.")
