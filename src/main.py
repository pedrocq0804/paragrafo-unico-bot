"""Ponto de entrada. Uso: python -m src.main <comando>

Comandos:
  pautas          busca notícias e prazos, escolhe pautas e manda no Telegram
  ciclo           processa cliques e mensagens do Telegram (gera, refaz, aprova)
  publicar        publica no Instagram os posts aprovados cujo horário chegou
  metricas        coleta métricas dos posts e manda o resumo semanal
  renovar_token   renova o token do Instagram (e atualiza o Secret, se houver GH_PAT)
  descobrir_chat  mostra o ID do seu chat com o robô (para TELEGRAM_CHAT_ID)
  teste_ia        verifica se as chaves de IA estão funcionando
  exemplo         gera as artes do post de exemplo, sem usar IA
"""
from __future__ import annotations

import html
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

from . import artes, calendario, conteudo, ia, instagram, radar, telegram
from .util import (RAIZ, SAIDA_DIR, agora, config, env, fuso, ler_estado, log,
                   novo_id, salvar_estado)

ROTULO = {"PRAZO": "Prazo", "POLEMICA": "Polêmica", "SEU_DIREITO": "Seu direito", "FUNDAMENTAIS": "Fundamentais"}


# ---------------------------------------------------------------------
#  Utilidades de estado
# ---------------------------------------------------------------------
def _posts() -> dict:
    return ler_estado("posts", {})


def _salvar_posts(p: dict) -> None:
    salvar_estado("posts", p)


def _proximo_horario() -> datetime:
    agora_ = agora()
    horarios = config()["rotina"]["horarios_publicacao"]
    for dia in range(0, 3):
        base = (agora_ + timedelta(days=dia)).date()
        for h in horarios:
            hh, mm = (int(x) for x in h.split(":"))
            t = datetime(base.year, base.month, base.day, hh, mm, tzinfo=fuso())
            if t > agora_ + timedelta(minutes=5):
                return t
    return agora_ + timedelta(hours=1)


def _url_publica(caminho) -> str:
    repo = env("GITHUB_REPOSITORY")
    ramo = env("GITHUB_REF_NAME") or "main"
    if not repo:
        raise RuntimeError("GITHUB_REPOSITORY não definido: publicar só funciona dentro do GitHub Actions.")
    rel = caminho.relative_to(RAIZ).as_posix()
    return f"https://raw.githubusercontent.com/{repo}/{ramo}/{rel}"


def _resumo_post(post: dict) -> str:
    capa = post["slides"][0]
    linhas = [f"<b>Prévia pronta</b> · {ROTULO.get(post['quadro'], '')}",
              f"<b>{html.escape(capa.get('titulo', ''))}</b>", "",
              "<b>Legenda:</b>", html.escape(post.get("legenda", ""))[:1800]]
    if post.get("pontos_a_verificar"):
        linhas += ["", "⚠️ <b>Confira antes de aprovar:</b>"]
        linhas += [f"• {html.escape(x)}" for x in post["pontos_a_verificar"][:8]]
    if post.get("fontes"):
        linhas += ["", "<b>Fontes:</b>"] + [html.escape(f) for f in post["fontes"][:4]]
    linhas += ["", f"<i>Texto gerado por: {post.get('provedor', '?')}</i>"]
    return "\n".join(linhas)


def _botoes_post(pid: str):
    return [[("✅ Aprovar", f"a|{pid}"), ("⚡ Publicar agora", f"n|{pid}")],
            [("🔁 Refazer", f"r|{pid}"), ("🗑 Descartar", f"d|{pid}")]]


# ---------------------------------------------------------------------
#  Comandos
# ---------------------------------------------------------------------
def cmd_pautas() -> None:
    hoje = agora().date()
    eventos = calendario.eventos_do_dia(hoje)
    noticias = radar.coletar()
    pautas = conteudo.escolher_pautas(noticias, eventos)
    radar.marcar_vistas([n["id"] for n in noticias])
    if not pautas:
        log("Nenhuma pauta hoje.")
        return
    lotes = ler_estado("pautas", {})
    lote_id = novo_id("L")
    lotes[lote_id] = {"criado_em": agora().isoformat(), "pautas": pautas}
    # guarda só os 30 lotes mais recentes
    salvar_estado("pautas", dict(sorted(lotes.items())[-30:]))

    if not telegram.configurado():
        log("Telegram não configurado: gerando a primeira pauta direto (modo teste).")
        _gerar_post(lote_id, 0, aviso=False)
        return

    linhas = [f"📰 <b>Pautas de {agora():%d/%m %H:%M}</b>", ""]
    for i, p in enumerate(pautas, start=1):
        linhas.append(f"<b>{i}. [{ROTULO.get(p['quadro'], '')}] {html.escape(p.get('titulo', ''))}</b>")
        if p.get("angulo"):
            linhas.append(html.escape(p["angulo"]))
        for n in p.get("noticias", [])[:2]:
            linhas.append(f"↳ {html.escape(n['fonte'])}: {html.escape(n['link'])}")
        linhas.append("")
    linhas.append("Escolha uma para eu escrever o carrossel:")
    botoes = [[(str(i), f"p|{lote_id}|{i-1}") for i in range(1, len(pautas) + 1)], [("Nenhuma hoje", f"x|{lote_id}")]]
    telegram.enviar_texto("\n".join(linhas), botoes)


def _gerar_post(lote_id: str, indice: int, instrucao: str | None = None, pid: str | None = None, aviso=True) -> str:
    lotes = ler_estado("pautas", {})
    pauta = lotes[lote_id]["pautas"][indice]
    if aviso and telegram.configurado():
        telegram.enviar_texto(f"✍️ Escrevendo: <b>{html.escape(pauta.get('titulo', ''))}</b>…")
    post = conteudo.escrever_post(pauta, instrucao)
    pid = pid or novo_id("P")
    pasta = SAIDA_DIR / pid
    for antigo in pasta.glob("slide*.png") if pasta.exists() else []:
        antigo.unlink()
    imagens = artes.gerar_imagens(post, pasta)
    (pasta / "post.json").write_text(json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8")
    posts = _posts()
    posts[pid] = {
        "status": "aguardando_aprovacao", "criado_em": agora().isoformat(), "lote": lote_id, "indice": indice,
        "pauta": {k: pauta.get(k) for k in ("quadro", "titulo")}, "quadro": post["quadro"],
        "legenda": post["legenda"], "imagens": [str(i.relative_to(RAIZ)) for i in imagens],
    }
    if telegram.configurado():
        telegram.enviar_album(imagens)
        posts[pid]["msg_id"] = telegram.enviar_texto(_resumo_post(post), _botoes_post(pid))
    _salvar_posts(posts)
    return pid


def _tratar_botao(cb: dict) -> None:
    dados = cb.get("data", "")
    partes = dados.split("|")
    acao = partes[0]
    msg_id = cb.get("message", {}).get("message_id")
    posts = _posts()

    if acao == "p":
        telegram.responder_botao(cb["id"], "Escrevendo…")
        telegram.tirar_botoes(msg_id)
        _gerar_post(partes[1], int(partes[2]))
        return
    if acao == "x":
        telegram.responder_botao(cb["id"], "Ok, sem post desta rodada.")
        telegram.tirar_botoes(msg_id)
        return

    pid = partes[1]
    post = posts.get(pid)
    if not post:
        telegram.responder_botao(cb["id"], "Post não encontrado.")
        return
    if acao == "a":
        quando = _proximo_horario()
        post.update(status="agendado", publicar_em=quando.isoformat())
        telegram.responder_botao(cb["id"], "Aprovado!")
        telegram.tirar_botoes(msg_id)
        telegram.enviar_texto(f"✅ Aprovado. Vai ao ar em {quando:%d/%m às %H:%M}.", responder_a=msg_id)
    elif acao == "n":
        post.update(status="agendado", publicar_em=agora().isoformat())
        telegram.responder_botao(cb["id"], "Publicando…")
        telegram.tirar_botoes(msg_id)
        telegram.enviar_texto("⚡ Aprovado para publicar agora. Em alguns minutos estará no ar.", responder_a=msg_id)
    elif acao == "r":
        post["aguardando_instrucao"] = True
        telegram.responder_botao(cb["id"])
        telegram.enviar_texto("🔁 Me diga o que mudar (ex.: \"mais curto\", \"tire o slide da lei\"). "
                              "Ou mande só <b>refaz</b> para uma versão nova.", responder_a=msg_id)
    elif acao == "d":
        post["status"] = "descartado"
        telegram.responder_botao(cb["id"], "Descartado.")
        telegram.tirar_botoes(msg_id)
    _salvar_posts(posts)


def _tratar_texto(msg: dict) -> None:
    texto = (msg.get("text") or "").strip()
    if texto.startswith("/start") or texto.startswith("/ajuda"):
        telegram.enviar_texto(
            "Olá! Eu sou o robô do <b>Parágrafo Único</b>.\n\n"
            "/pautas: busco pautas agora\n/fila: mostra o que está agendado\n/ajuda: esta mensagem")
        return
    if texto.startswith("/pautas"):
        telegram.enviar_texto("🔎 Buscando pautas…")
        cmd_pautas()
        return
    if texto.startswith("/fila"):
        fila = [(pid, p) for pid, p in _posts().items() if p["status"] in ("agendado", "aguardando_aprovacao")]
        if not fila:
            telegram.enviar_texto("Fila vazia.")
            return
        linhas = [f"• {p['status'].replace('_', ' ')}: {html.escape(p['pauta'].get('titulo', ''))}"
                  + (f" ({datetime.fromisoformat(p['publicar_em']):%d/%m %H:%M})" if p.get("publicar_em") else "")
                  for _, p in fila]
        telegram.enviar_texto("\n".join(linhas))
        return
    # Instrução de "refazer"
    posts = _posts()
    pendente = [(pid, p) for pid, p in posts.items() if p.get("aguardando_instrucao")]
    if pendente:
        pid, p = sorted(pendente, key=lambda x: x[1]["criado_em"])[-1]
        p["aguardando_instrucao"] = False
        p["status"] = "descartado"
        if p.get("msg_id"):
            telegram.tirar_botoes(p["msg_id"])
        _salvar_posts(posts)
        instrucao = None if texto.lower() in ("refaz", "refazer") else texto
        _gerar_post(p["lote"], p["indice"], instrucao)
        return
    telegram.enviar_texto("Não entendi. Use /ajuda para ver os comandos.")


def cmd_ciclo() -> None:
    if not telegram.configurado():
        log("Telegram não configurado; nada a processar.")
        return
    offset = ler_estado("telegram", {}).get("offset", 0)
    novidades, proximo = telegram.novidades(offset)
    # salva o offset antes de processar, para não repetir ações se algo falhar no meio
    salvar_estado("telegram", {"offset": proximo})
    for u in novidades:
        try:
            if "callback_query" in u:
                _tratar_botao(u["callback_query"])
            elif "message" in u:
                _tratar_texto(u["message"])
        except Exception as e:  # noqa: BLE001
            log(f"Erro processando novidade: {e}")
            telegram.enviar_texto(f"❌ Deu erro: {html.escape(str(e))[:500]}")


def cmd_publicar() -> None:
    posts = _posts()
    devidos = [(pid, p) for pid, p in posts.items()
               if p["status"] == "agendado" and datetime.fromisoformat(p["publicar_em"]) <= agora()]
    for pid, p in devidos:
        try:
            if not instagram.configurado():
                p["status"] = "pronto_para_postar_manual"
                if telegram.configurado():
                    telegram.enviar_texto("📌 Instagram ainda não conectado: o post está pronto para você publicar "
                                          "manualmente (as imagens estão na prévia acima).")
                continue
            urls = [_url_publica(RAIZ / caminho) for caminho in p["imagens"]]
            res = instagram.publicar_carrossel(urls, p["legenda"])
            p.update(status="publicado", ig_id=res["id"], link=res.get("permalink"), publicado_em=agora().isoformat())
            if telegram.configurado():
                telegram.enviar_texto(f"🚀 Publicado! {res.get('permalink', '')}")
        except Exception as e:  # noqa: BLE001
            p["status"] = "erro_publicacao"
            p["erro"] = str(e)[:500]
            log(f"Falha ao publicar {pid}: {e}")
            if telegram.configurado():
                telegram.enviar_texto(f"❌ Não consegui publicar: {html.escape(str(e))[:400]}")
    _salvar_posts(posts)


def cmd_metricas() -> None:
    if not instagram.configurado():
        log("Instagram não configurado; sem métricas.")
        return
    posts = _posts()
    limite = agora() - timedelta(days=30)
    por_quadro: dict[str, list] = {}
    linhas = []
    for pid, p in posts.items():
        if p["status"] != "publicado" or datetime.fromisoformat(p["publicado_em"]) < limite:
            continue
        m = instagram.metricas(p["ig_id"])
        p["metricas"] = m
        alcance = m.get("reach") or m.get("views") or 0
        por_quadro.setdefault(p["quadro"], []).append((alcance, m.get("saved", 0), m.get("shares", 0)))
        linhas.append((alcance, p["pauta"].get("titulo", ""), m))
    _salvar_posts(posts)
    linhas.sort(reverse=True)
    medias = {q: round(sum(x[0] for x in v) / len(v)) for q, v in por_quadro.items() if v}
    resumo = "Alcance médio por quadro (30 dias): " + ", ".join(
        f"{ROTULO.get(q, q)} {v}" for q, v in sorted(medias.items(), key=lambda x: -x[1]))
    if linhas:
        resumo += ". Posts de melhor desempenho: " + "; ".join(t for _, t, _ in linhas[:3])
    salvar_estado("metricas_resumo", {"texto": resumo, "em": agora().isoformat()})
    if telegram.configurado():
        msg = ["📊 <b>Resumo da semana</b>", html.escape(resumo), ""]
        for alcance, titulo, m in linhas[:5]:
            msg.append(f"• {html.escape(titulo)}: alcance {alcance}, salvos {m.get('saved', 0)}, "
                       f"compart. {m.get('shares', 0)}")
        telegram.enviar_texto("\n".join(msg))


def cmd_renovar_token() -> None:
    novo = instagram.renovar_token()
    if novo is None:
        return
    if env("GH_PAT") and env("GITHUB_REPOSITORY"):
        subprocess.run(["gh", "secret", "set", "IG_ACCESS_TOKEN", "--body", novo, "--repo", env("GITHUB_REPOSITORY")],
                       check=True, env={**os.environ, "GH_TOKEN": env("GH_PAT")})
        log("Token renovado e Secret atualizado.")
        if telegram.configurado():
            telegram.enviar_texto("🔑 Token do Instagram renovado automaticamente.")
    elif telegram.configurado():
        telegram.enviar_texto("🔑 Renovei o token do Instagram, mas não tenho GH_PAT para salvar no GitHub. "
                              "Atualize o Secret IG_ACCESS_TOKEN manualmente (veja o guia).")


def cmd_descobrir_chat() -> None:
    chats = telegram.descobrir_chats()
    if not chats:
        print("Nenhuma mensagem encontrada. Mande /start para o seu robô no Telegram e rode de novo.")
    for c in chats:
        print(f"TELEGRAM_CHAT_ID = {c['id']}   ({c['nome']} @{c['usuario']})")


def cmd_teste_ia() -> None:
    texto, prov = ia.gerar("Responda em português, em uma frase.", "Diga olá e o nome do modelo que você é.")
    print(f"OK via {prov}: {texto}")
    if env("IG_ACCESS_TOKEN"):
        eu = instagram.quem_sou()
        print(f"Instagram conectado: @{eu.get('username')}  ->  IG_USER_ID = {eu.get('user_id')}")


def cmd_exemplo() -> None:
    post = json.loads((RAIZ / "exemplos" / "post_13o.json").read_text(encoding="utf-8"))
    imagens = artes.gerar_imagens(post, SAIDA_DIR / "exemplo")
    print("\n".join(str(i) for i in imagens))


COMANDOS = {n[4:]: f for n, f in globals().items() if n.startswith("cmd_")}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMANDOS:
        print(__doc__)
        sys.exit(1)
    COMANDOS[sys.argv[1]]()
