"""Teste: IA sobrecarregada (503). Rode com: python -m testes.teste_sobrecarga"""
from __future__ import annotations

import os
import tempfile
from datetime import timedelta
from pathlib import Path

from src import ia, main, telegram, util

TMP = Path(tempfile.mkdtemp())
util.ESTADO_DIR = TMP / "estado"
os.environ.update(TELEGRAM_BOT_TOKEN="x", TELEGRAM_CHAT_ID="42", GEMINI_API_KEY="g")
os.environ.pop("GROQ_API_KEY", None)
ia.time.sleep = lambda s: None

# 1) cliente de IA: 503 no modelo principal -> espera, tenta de novo, cai no modelo reserva
chamadas = []


def chamar(prov, modelo, chave, s, u, t):
    chamadas.append(modelo)
    if modelo == "gemini-flash-lite-latest":
        raise ia.ErroIA("503 high demand", 503)
    return "ok"


ia._chamar = chamar
assert ia.gerar("s", "u") == ("ok", "gemini")
assert chamadas == ["gemini-flash-lite-latest"] * 3 + ["gemini-flash-latest"], chamadas
print("1) 503: 3 tentativas no modelo principal e depois o modelo reserva")

# 2) chave inválida (403) não fica insistindo
chamadas.clear()
ia._chamar = lambda *a: chamadas.append(a[1]) or (_ for _ in ()).throw(ia.ErroIA("403", 403))
try:
    ia.gerar("s", "u")
except ia.SemProvedorDisponivel as e:
    assert not e.sobrecarga and len(chamadas) == 2
print("2) 403: não insiste, passa adiante")

# 3) fluxo no Telegram: sobrecarga agenda nova tentativa sozinho e depois publica a prévia
ENV = []
telegram._api = lambda metodo, arquivos=None, **p: ENV.append((metodo, p)) or ([] if metodo == "getUpdates" else {"message_id": 1})
lote = main._novo_lote([{"quadro": "SEU_DIREITO", "titulo": "Comprei e não recebi", "noticias": []}])
estado = {"falhar": True}
gerados = []


def gerar_post(l, i, *a, **k):
    main._ultima_pauta = f"p|{l}|{i}"
    if estado["falhar"]:
        e = ia.SemProvedorDisponivel("Todos os provedores falharam: 503")
        e.sobrecarga = True
        raise e
    gerados.append((l, i))
    return "P1"


main._gerar_post = gerar_post
try:
    main._gerar_post(lote, 0)
except Exception as e:  # noqa: BLE001
    main._avisar_erro({"callback_query": {"data": f"p|{lote}|0"}}, e)
aviso = [p for m, p in ENV if m == "sendMessage"][-1]
assert "sobrecarregada" in aviso["text"] and f"p|{lote}|0" in str(aviso["reply_markup"])
rep = util.ler_estado("repeticoes", [])
assert len(rep) == 1
print("3) Aviso amigável + nova tentativa agendada para", rep[0]["quando"][11:16])

main._processar_repeticoes()  # ainda não deu a hora
assert not gerados
rep[0]["quando"] = (util.agora() - timedelta(minutes=1)).isoformat()
util.salvar_estado("repeticoes", rep)
estado["falhar"] = False
main._processar_repeticoes()
assert gerados == [(lote, 0)] and util.ler_estado("repeticoes", []) == []
print("4) Na hora marcada, o robô refez a pauta sozinho")
print("OK: sobrecarga da IA tratada.")
