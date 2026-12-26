"""Teste: Instagram publica mas responde erro (anti-spam). Rode com: python -m testes.teste_duplicata"""
from __future__ import annotations

import os
import tempfile
from datetime import timedelta
from pathlib import Path

from src import instagram, main, telegram, util

TMP = Path(tempfile.mkdtemp())
util.ESTADO_DIR = TMP / "estado"
main.RAIZ = TMP
os.environ.update(TELEGRAM_BOT_TOKEN="x", TELEGRAM_CHAT_ID="42", IG_ACCESS_TOKEN="EAAy", IG_USER_ID="1",
                  GITHUB_REPOSITORY="pedro/repo")
main.time.sleep = lambda s: None
ENV = []
telegram._api = lambda metodo, arquivos=None, **p: ENV.append((metodo, p)) or ([] if metodo == "getUpdates" else {"message_id": 1})
NO_AR: list = []   # posts que "existem" no perfil
PUBLICACOES = []


def publicar(urls, legenda):
    PUBLICACOES.append(legenda)
    NO_AR.append({"id": f"ig{len(NO_AR)}", "caption": legenda, "permalink": "https://instagram.com/p/x",
                  "timestamp": "2026-12-26T12:00:00+0000"})
    e = instagram.ErroInstagram("1/media_publish", {"message": "Application request limit reached", "code": 4,
                                                    "error_subcode": 2207051, "is_transient": False,
                                                    "error_user_msg": "Restringimos determinadas atividades"})
    e.apos_publicar = True
    e.passageiro = False
    raise e


instagram.publicar_carrossel = publicar
instagram._req = lambda m, c, **p: {"data": list(NO_AR)}


def novo(pid, legenda, quando):
    posts = util.ler_estado("posts", {})
    posts[pid] = {"status": "agendado", "criado_em": util.agora().isoformat(), "publicar_em": quando.isoformat(),
                  "pauta": {"titulo": pid}, "quadro": "SEU_DIREITO", "legenda": legenda,
                  "imagens": ["publicacoes/x/slide01.png"], "msg_id": 5}
    util.salvar_estado("posts", posts)


agora = util.agora()
novo("A", "Um ministro pode decidir sozinho no STF?", agora - timedelta(minutes=1))
main.cmd_publicar()
posts = util.ler_estado("posts", {})
assert len(PUBLICACOES) == 1 and posts["A"]["status"] == "publicado", posts["A"]
assert main._pausa_ativa(), "deveria pausar após bloqueio anti-spam"
print("1) Publicou com erro: robô conferiu o perfil, marcou como publicado e pausou 24h")

main.cmd_publicar()
main.cmd_publicar()
assert len(PUBLICACOES) == 1
print("2) Nas rodadas seguintes não publicou de novo (zero duplicatas)")

# Fim da pausa com 3 posts atrasados: reencaixa e publica só um por rodada
util.salvar_estado("pausa_publicacao", {"ate": (agora - timedelta(minutes=1)).isoformat()})
for i, pid in enumerate(["B", "C", "D"]):
    novo(pid, f"legenda {pid}", agora - timedelta(hours=5 - i))
novo("E", "legenda E", agora - timedelta(minutes=2))
instagram.publicar_carrossel = lambda urls, legenda: PUBLICACOES.append(legenda) or {"id": "ok", "permalink": "p"}
main.cmd_publicar()
posts = util.ler_estado("posts", {})
assert PUBLICACOES[-1] == "legenda E" and len(PUBLICACOES) == 2, PUBLICACOES
assert all(posts[k]["status"] == "agendado" and util.agora() < __import__("datetime").datetime.fromisoformat(posts[k]["publicar_em"]) for k in "BCD")
print("3) Depois da pausa: 1 post por rodada e os atrasados foram para os próximos horários")

# Botão "Tentar de novo" num post que, na verdade, já está no ar
posts["F"] = {**posts["E"], "status": "erro_publicacao", "legenda": "Um ministro pode decidir sozinho no STF?",
              "pauta": {"titulo": "F"}}
util.salvar_estado("posts", posts)
msg = main._retomar("F", posts["F"], agora_mesmo=True)
util.salvar_estado("posts", posts)
main.cmd_publicar()
assert util.ler_estado("posts", {})["F"]["status"] == "publicado" and len(PUBLICACOES) == 2
print("4) 'Tentar de novo' confere o perfil antes e não duplica")
print("OK: proteção contra duplicatas funcionando.")
