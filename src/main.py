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
import time
from pathlib import Path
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


def _agendados() -> list[tuple[str, dict]]:
    """Posts aprovados que ainda vão ao ar, do mais próximo ao mais distante."""
    fila = [(pid, p) for pid, p in _posts().items() if p.get("status") == "agendado" and p.get("publicar_em")]
    return sorted(fila, key=lambda x: datetime.fromisoformat(x[1]["publicar_em"]))


def _proximo_horario(ocupados: set | None = None) -> datetime:
    """Próximo horário de publicação que ainda não tem post agendado (nunca dois no mesmo horário)."""
    agora_ = agora()
    if ocupados is None:
        ocupados = {datetime.fromisoformat(p["publicar_em"]) for _, p in _agendados()}
    horarios = config()["rotina"]["horarios_publicacao"]
    for dia in range(0, 120):
        base = (agora_ + timedelta(days=dia)).date()
        for h in horarios:
            hh, mm = (int(x) for x in h.split(":"))
            t = datetime(base.year, base.month, base.day, hh, mm, tzinfo=fuso())
            if t > agora_ + timedelta(minutes=5) and t not in ocupados:
                return t
    return agora_ + timedelta(hours=1)


def _resolver_conflitos() -> None:
    """Rede de segurança: se dois posts caírem no mesmo horário (por qualquer motivo),
    o aprovado por último vai para o próximo horário livre e você é avisado."""
    posts = _posts()
    limite = agora() + timedelta(minutes=5)
    fila = sorted(((pid, p) for pid, p in posts.items() if p.get("status") == "agendado" and p.get("publicar_em")),
                  key=lambda x: (datetime.fromisoformat(x[1]["publicar_em"]), x[1].get("aprovado_em") or x[1].get("criado_em") or "", x[0]))
    ocupados: set = set()
    avisos = []
    for pid, p in fila:
        t = datetime.fromisoformat(p["publicar_em"])
        if t in ocupados and t > limite:
            novo = _proximo_horario(ocupados)
            p["publicar_em"] = novo.isoformat()
            t = novo
            avisos.append(f"⏰ <b>{html.escape(p.get('pauta', {}).get('titulo', ''))}</b> estava no mesmo horário de outro post. "
                          f"Passei para {novo:%d/%m às %H:%M}.")
        ocupados.add(t)
    if avisos:
        _salvar_posts(posts)
        for a in avisos:
            log(a)
            if telegram.configurado():
                telegram.enviar_texto(a)


def _cancelar_agendamento(pid: str, post: dict) -> str:
    quando = datetime.fromisoformat(post["publicar_em"]) if post.get("publicar_em") else None
    post["status"] = "descartado"
    post.pop("publicar_em", None)
    titulo = html.escape(post.get("pauta", {}).get("titulo", ""))
    livre = f" O horário de {quando:%d/%m às %H:%M} ficou livre." if quando else ""
    return f"🗑 Agendamento cancelado: <b>{titulo}</b>.{livre}"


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
    linhas += ["", "🧾 <b>Revisão automática</b>"]
    veredito = post.get("veredito")
    if veredito == "ok":
        linhas.append("⚖️ Jurídico: nenhuma correção necessária.")
    elif veredito == "sem_revisao":
        linhas.append("⚖️ Jurídico: a revisão não rodou (veja abaixo).")
    if post.get("revisao"):
        linhas.append("⚖️ Jurídico: corrigi o seguinte:")
        linhas += [f"• {html.escape(x)}" for x in post["revisao"][:6]]
    if post.get("formatacao"):
        linhas.append("🎨 Formatação: ainda há problemas, ajuste com 🔁 Refazer:")
        linhas += [f"• {html.escape(x)}" for x in post["formatacao"][:6]]
    elif post.get("formatacao_ajustada"):
        linhas.append("🎨 Formatação: havia texto vazando ou letra pequena; encurtei os slides e agora está ok.")
        linhas += [f"• {html.escape(x)}" for x in post.get("ajustes_formatacao", [])[:4]]
    else:
        linhas.append("🎨 Formatação: tudo dentro dos quadros e legível.")
    if post.get("fontes_apuracao"):
        nomes = []
        for f in post["fontes_apuracao"][:5]:
            nome = html.escape(f.get("titulo") or "fonte")
            nomes.append(f'<a href="{html.escape(f.get("url", ""), quote=True)}">{nome}</a>' if f.get("url") else nome)
        linhas.append("🔍 Apurado em: " + ", ".join(nomes))
    if post.get("pontos_a_verificar"):
        linhas += ["", "⚠️ <b>Confira antes de aprovar:</b>"]
        linhas += [f"• {html.escape(x)}" for x in post["pontos_a_verificar"][:8]]
    if post.get("fontes"):
        linhas += ["", "<b>Fontes:</b>"] + [html.escape(f) for f in post["fontes"][:4]]
    if config()["rotina"].get("story_apos_post", False):
        linhas += ["", "📲 A última imagem é o story que sai logo depois do post."]
    linhas += ["", f"<i>Texto gerado por: {post.get('provedor', '?')}</i>"]
    return "\n".join(linhas)


def _botoes_post(pid: str):
    return [[("✅ Aprovar", f"a|{pid}"), ("⚡ Publicar agora", f"n|{pid}")],
            [("🔁 Refazer", f"r|{pid}"), ("🗑 Descartar", f"d|{pid}")]]


# ---------------------------------------------------------------------
#  Temas sugeridos por você (/tema) e banco de ideias (/ideia)
# ---------------------------------------------------------------------
_PALAVRA_QUADRO = {"prazo": "PRAZO", "polemica": "POLEMICA", "polêmica": "POLEMICA",
                   "direito": "SEU_DIREITO", "seu direito": "SEU_DIREITO",
                   "fundamentais": "FUNDAMENTAIS", "fundamental": "FUNDAMENTAIS"}


def _separar_quadro(texto: str) -> tuple[str, str]:
    """Aceita um prefixo opcional, como "prazo: 2ª parcela do 13º". Sem prefixo, vira Seu direito."""
    if ":" in texto:
        prefixo, resto = texto.split(":", 1)
        quadro = _PALAVRA_QUADRO.get(prefixo.strip().lower())
        if quadro and resto.strip():
            return quadro, resto.strip()
    return "SEU_DIREITO", texto.strip()


def _pauta_do_autor(texto: str, quadro: str, origem: str) -> dict:
    return {"quadro": quadro, "titulo": texto,
            "angulo": "Tema sugerido pelo autor do perfil. Explique de forma simples e prática, "
                      "com a base legal e o que a pessoa pode fazer.",
            "por_que_agora": origem, "noticias": []}


def _novo_lote(pautas: list[dict]) -> str:
    lotes = ler_estado("pautas", {})
    lote_id = novo_id("L")
    lotes[lote_id] = {"criado_em": agora().isoformat(), "pautas": pautas}
    # guarda só os 30 lotes mais recentes
    salvar_estado("pautas", dict(sorted(lotes.items())[-30:]))
    return lote_id


def _ideias() -> list[dict]:
    return ler_estado("ideias", [])


def _remover_ideia(ideia_id: str) -> None:
    salvar_estado("ideias", [i for i in _ideias() if i.get("id") != ideia_id])


def _listar_ideias() -> str:
    ideias = _ideias()
    if not ideias:
        return "O banco de ideias está vazio. Mande <b>/ideia</b> e o assunto para guardar uma."
    linhas = ["💡 <b>Banco de ideias</b>", ""]
    linhas += [f"{n}. [{ROTULO.get(i['quadro'], '')}] {html.escape(i['texto'])}" for n, i in enumerate(ideias, start=1)]
    linhas += ["", "Use <b>/usar N</b> para escrever agora ou <b>/apagar N</b> para tirar da lista."]
    return "\n".join(linhas)


def _ideia_pelo_numero(texto: str) -> dict | None:
    partes = texto.split(maxsplit=1)
    ideias = _ideias()
    if len(partes) < 2 or not partes[1].strip().isdigit():
        return None
    n = int(partes[1])
    return ideias[n - 1] if 1 <= n <= len(ideias) else None


# ---------------------------------------------------------------------
#  Comandos
# ---------------------------------------------------------------------
def cmd_pautas() -> None:
    hoje = agora().date()
    eventos = calendario.eventos_do_dia(hoje)
    noticias = radar.coletar()
    pautas = conteudo.escolher_pautas(noticias, eventos)
    radar.marcar_vistas([n["id"] for n in noticias])
    # Dia de notícia fraca: completa com a ideia mais antiga do banco de reserva
    ideias = _ideias()
    if ideias and len(pautas) < config()["rotina"].get("pautas_por_rodada", 3):
        ideia = ideias[0]
        pauta = _pauta_do_autor(ideia["texto"], ideia["quadro"], "Ideia do banco de reserva")
        pauta["ideia_id"] = ideia["id"]
        pautas.append(pauta)
    if not pautas:
        log("Nenhuma pauta hoje.")
        return
    lote_id = _novo_lote(pautas)

    if not telegram.configurado():
        log("Telegram não configurado: gerando a primeira pauta direto (modo teste).")
        _gerar_post(lote_id, 0, aviso=False)
        return

    linhas = [f"📰 <b>Pautas de {agora():%d/%m %H:%M}</b>", ""]
    for i, p in enumerate(pautas, start=1):
        marca = " 💡" if p.get("ideia_id") else ""
        linhas.append(f"<b>{i}. [{ROTULO.get(p['quadro'], '')}] {html.escape(p.get('titulo', ''))}</b>{marca}")
        if p.get("angulo"):
            linhas.append(html.escape(p["angulo"]))
        for n in p.get("noticias", [])[:2]:
            linhas.append(f"↳ {html.escape(n['fonte'])}: {html.escape(n['link'])}")
        linhas.append("")
    linhas.append("Escolha uma para eu escrever o carrossel:")
    botoes = [[(str(i), f"p|{lote_id}|{i-1}") for i in range(1, len(pautas) + 1)], [("Nenhuma hoje", f"x|{lote_id}")]]
    telegram.enviar_texto("\n".join(linhas), botoes)


def _juntar(*dicts: dict) -> dict[int, list[str]]:
    saida: dict[int, list[str]] = {}
    for d in dicts:
        for k, v in d.items():
            saida.setdefault(int(k), [])
            saida[int(k)] += [x for x in v if x not in saida[int(k)]]
    return {k: v for k, v in sorted(saida.items()) if v}


def _renderizar(post: dict, pasta: Path) -> tuple[list[Path], dict[int, list[str]]]:
    for antigo in pasta.glob("slide*.png") if pasta.exists() else []:
        antigo.unlink()
    da_imagem: dict = {}
    imagens = artes.gerar_imagens(post, pasta, da_imagem)
    return imagens, _juntar(artes.checar_texto(post), da_imagem)


def _gerar_artes_checadas(post: dict, pasta: Path) -> tuple[dict, list[Path]]:
    """Gera as artes e confere a formatação. Se algo vazar ou ficar ilegível, pede à IA para encurtar
    os slides com problema e gera de novo (uma vez). O que sobrar vai para o resumo do Telegram."""
    imagens, problemas = _renderizar(post, pasta)
    post["formatacao_ajustada"] = False
    if problemas:
        log(f"Formatação: problemas em {sorted(problemas)}; pedindo ajuste")
        ajustado = conteudo.encurtar(post, problemas)
        if ajustado is not post:
            post = ajustado
            post["formatacao_ajustada"] = True
            imagens, problemas = _renderizar(post, pasta)
    post["formatacao"] = [f"Slide {n}: {x}" for n, lista in problemas.items() for x in lista]
    return post, imagens


_ultima_pauta: str | None = None
MAX_REPETICOES = 3
INTERVALO_REPETICAO_MIN = 10


def _gerar_post(lote_id: str, indice: int, instrucao: str | None = None, pid: str | None = None, aviso=True) -> str:
    global _ultima_pauta
    _ultima_pauta = f"p|{lote_id}|{indice}"
    lotes = ler_estado("pautas", {})
    pauta = lotes[lote_id]["pautas"][indice]
    if aviso and telegram.configurado():
        telegram.enviar_texto(f"✍️ Escrevendo: <b>{html.escape(pauta.get('titulo', ''))}</b>…")
    post = conteudo.escrever_post(pauta, instrucao)
    if pauta.get("apuracao") is not None:  # guarda a apuração para o "Refazer" não pesquisar de novo
        lotes = ler_estado("pautas", {})
        if lote_id in lotes:
            lotes[lote_id]["pautas"][indice]["apuracao"] = pauta["apuracao"]
            salvar_estado("pautas", lotes)
    pid = pid or novo_id("P")
    pasta = SAIDA_DIR / pid
    post, imagens = _gerar_artes_checadas(post, pasta)
    story = None
    if config()["rotina"].get("story_apos_post", False) and imagens:
        try:
            story = artes.gerar_story(imagens[0], pasta)
        except Exception as e:  # noqa: BLE001  sem story, o post segue normal
            log(f"Artes: não consegui gerar o story: {e}")
    (pasta / "post.json").write_text(json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8")
    posts = _posts()
    posts[pid] = {
        "status": "aguardando_aprovacao", "criado_em": agora().isoformat(), "lote": lote_id, "indice": indice,
        "pauta": {k: pauta.get(k) for k in ("quadro", "titulo")}, "quadro": post["quadro"],
        "legenda": post["legenda"], "imagens": [str(i.relative_to(RAIZ)) for i in imagens],
    }
    if story:
        posts[pid]["story"] = str(story.relative_to(RAIZ))
    if telegram.configurado():
        telegram.enviar_album(imagens + ([story] if story else []))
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
        _cancelar_repeticao(dados)
        telegram.responder_botao(cb["id"], "Escrevendo…")
        telegram.tirar_botoes(msg_id)
        pauta = ler_estado("pautas", {}).get(partes[1], {}).get("pautas", [])[int(partes[2])]
        if pauta.get("ideia_id"):
            _remover_ideia(pauta["ideia_id"])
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
        post.update(status="agendado", publicar_em=quando.isoformat(), aprovado_em=agora().isoformat())
        telegram.responder_botao(cb["id"], "Aprovado!")
        telegram.tirar_botoes(msg_id)
        telegram.enviar_texto(f"✅ Aprovado. Vai ao ar em {quando:%d/%m às %H:%M}.", [[("🗑 Cancelar agendamento", f"c|{pid}")]],
                              responder_a=msg_id)
    elif acao == "n":
        post.update(status="agendado", publicar_em=agora().isoformat())
        telegram.responder_botao(cb["id"], "Publicando…")
        telegram.tirar_botoes(msg_id)
        telegram.enviar_texto("⚡ Aprovado para publicar agora. Em alguns minutos estará no ar.", responder_a=msg_id)
    elif acao == "c":
        if post.get("status") != "agendado":
            telegram.responder_botao(cb["id"], "Este post não está mais agendado.")
            telegram.tirar_botoes(msg_id)
            return
        telegram.responder_botao(cb["id"], "Agendamento cancelado.")
        telegram.tirar_botoes(msg_id)
        telegram.enviar_texto(_cancelar_agendamento(pid, post), responder_a=msg_id)
    elif acao in ("t", "g"):
        if post.get("status") not in ("erro_publicacao", "pronto_para_postar_manual", "agendado"):
            telegram.responder_botao(cb["id"], "Este post não está mais na fila de publicação.")
            telegram.tirar_botoes(msg_id)
            return
        telegram.responder_botao(cb["id"], "Ok!")
        telegram.tirar_botoes(msg_id)
        telegram.enviar_texto(_retomar(pid, post, agora_mesmo=(acao == "t")),
                              [[("🗑 Cancelar agendamento", f"c|{pid}")]], responder_a=msg_id)
    elif acao == "m":
        post["status"] = "pronto_para_postar_manual"
        post.pop("publicar_em", None)
        telegram.responder_botao(cb["id"], "Combinado.")
        telegram.tirar_botoes(msg_id)
        telegram.enviar_texto("📌 Ok, este fica para você postar à mão. As imagens e a legenda estão na prévia acima.",
                              responder_a=msg_id)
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
            "/pautas: busco pautas agora\n"
            "/tema <i>assunto</i>: escrevo um carrossel sobre o assunto que você mandar\n"
            "/ideia <i>assunto</i>: guardo o assunto no banco de ideias\n"
            "/ideias: mostro o banco de ideias\n"
            "/usar <i>N</i>: escrevo agora a ideia número N\n"
            "/apagar <i>N</i>: tiro a ideia número N do banco\n"
            "/fila: mostra o que está agendado\n"
            "/cancelar <i>N</i>: cancela o agendamento número N da /fila\n"
            "/tentar <i>N</i>: tenta publicar de novo, agora, o post N que deu erro\n"
            "/reagendar <i>N</i>: manda o post N que deu erro para o próximo horário livre\n"
            "/ajuda: esta mensagem\n\n"
            "Dica: comece o assunto com <i>prazo:</i>, <i>polêmica:</i> ou <i>fundamentais:</i> para escolher o quadro. "
            "Sem isso, vai para <i>Seu direito</i>.")
        return
    if texto.startswith("/tema"):
        assunto = texto[len("/tema"):].strip()
        if not assunto:
            telegram.enviar_texto("Mande o assunto junto, por exemplo: <b>/tema direito de arrependimento em compras online</b>")
            return
        quadro, assunto = _separar_quadro(assunto)
        _gerar_post(_novo_lote([_pauta_do_autor(assunto, quadro, "Sugestão do autor")]), 0)
        return
    if texto.startswith("/ideias"):
        telegram.enviar_texto(_listar_ideias())
        return
    if texto.startswith("/ideia"):
        assunto = texto[len("/ideia"):].strip()
        if not assunto:
            telegram.enviar_texto("Mande o assunto junto, por exemplo: <b>/ideia troca de presente de Natal</b>")
            return
        quadro, assunto = _separar_quadro(assunto)
        ideias = _ideias()
        ideias.append({"id": novo_id("I"), "texto": assunto, "quadro": quadro, "criado_em": agora().isoformat()})
        salvar_estado("ideias", ideias)
        telegram.enviar_texto(f"💡 Guardei no banco ({ROTULO.get(quadro, '')}). Agora são {len(ideias)} ideia(s). "
                              "Veja com /ideias.")
        return
    if texto.startswith("/usar") or texto.startswith("/apagar"):
        ideia = _ideia_pelo_numero(texto)
        if not ideia:
            telegram.enviar_texto("Não achei essa ideia. Veja os números com /ideias.")
            return
        _remover_ideia(ideia["id"])
        if texto.startswith("/apagar"):
            telegram.enviar_texto(f"🗑 Tirei do banco: {html.escape(ideia['texto'])}")
            return
        _gerar_post(_novo_lote([_pauta_do_autor(ideia["texto"], ideia["quadro"], "Ideia do banco de reserva")]), 0)
        return
    if texto.startswith("/pautas"):
        telegram.enviar_texto("🔎 Buscando pautas…")
        cmd_pautas()
        return
    if texto.startswith("/fila"):
        agendados = _agendados()
        pendentes = [p for p in _posts().values() if p.get("status") == "aguardando_aprovacao"]
        erros = _com_erro()
        if not agendados and not pendentes and not erros:
            telegram.enviar_texto("Fila vazia.")
            return
        linhas = []
        pausa = _pausa_ativa()
        if pausa:
            linhas += [f"⏸ <b>Publicações pausadas até {pausa:%d/%m às %H:%M}</b> (proteção anti-spam do Instagram). "
                       "Os horários abaixo já consideram a pausa.", ""]
        if agendados:
            linhas += ["📅 <b>Agendados</b>"]
            linhas += [f"{n}. {datetime.fromisoformat(p['publicar_em']):%d/%m às %H:%M}: "
                       f"{html.escape(p['pauta'].get('titulo', ''))}" for n, (_, p) in enumerate(agendados, start=1)]
            linhas += ["", "Para cancelar um, mande <b>/cancelar N</b> (o número da lista)."]
        if erros:
            linhas += ["", "❌ <b>Não publicados (deu erro)</b>"]
            linhas += [f"{n}. {html.escape(p['pauta'].get('titulo', ''))}" for n, (_, p) in enumerate(erros, start=1)]
            linhas += ["", "Mande <b>/tentar N</b> para tentar agora ou <b>/reagendar N</b> para o próximo horário livre."]
        if pendentes:
            linhas += ["", f"⏳ Aguardando sua aprovação: {len(pendentes)}"]
        telegram.enviar_texto("\n".join(linhas).strip())
        return
    if texto.startswith("/tentar") or texto.startswith("/reagendar"):
        partes = texto.split(maxsplit=1)
        erros = _com_erro()
        if not erros:
            telegram.enviar_texto("Não há posts com erro de publicação. 🙂")
            return
        if len(partes) < 2 and len(erros) == 1:
            partes = [partes[0], "1"]
        if len(partes) < 2 or not partes[1].strip().isdigit() or not 1 <= int(partes[1]) <= len(erros):
            telegram.enviar_texto("Não achei esse post. Veja os números na /fila.")
            return
        pid, _ = erros[int(partes[1]) - 1]
        posts = _posts()
        msg = _retomar(pid, posts[pid], agora_mesmo=texto.startswith("/tentar"))
        _salvar_posts(posts)
        telegram.enviar_texto(msg, [[("🗑 Cancelar agendamento", f"c|{pid}")]])
        return
    if texto.startswith("/cancelar"):
        partes = texto.split(maxsplit=1)
        agendados = _agendados()
        if len(partes) < 2 or not partes[1].strip().isdigit() or not 1 <= int(partes[1]) <= len(agendados):
            telegram.enviar_texto("Não achei esse agendamento. Veja os números com /fila.")
            return
        pid, _ = agendados[int(partes[1]) - 1]
        posts = _posts()
        msg = _cancelar_agendamento(pid, posts[pid])
        _salvar_posts(posts)
        telegram.enviar_texto(msg)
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


def cmd_ciclo(espera: int = 0) -> int:
    """Processa as novidades do Telegram. Devolve quantas foram recebidas."""
    if not telegram.configurado():
        log("Telegram não configurado; nada a processar.")
        return 0
    offset = ler_estado("telegram", {}).get("offset", 0)
    global _ultima_pauta
    novidades, proximo = telegram.novidades(offset, espera)
    # salva o offset antes de processar, para não repetir ações se algo falhar no meio
    salvar_estado("telegram", {"offset": proximo})
    for u in novidades:
        _ultima_pauta = None
        try:
            if "callback_query" in u:
                _tratar_botao(u["callback_query"])
            elif "message" in u:
                _tratar_texto(u["message"])
        except Exception as e:  # noqa: BLE001
            log(f"Erro processando novidade: {e}")
            _avisar_erro(u, e, _ultima_pauta)
    try:
        _processar_repeticoes()
    except Exception as e:  # noqa: BLE001
        log(f"Erro nas repetições automáticas: {e}")
    return len(novidades)


def _avisar_erro(update: dict, e: Exception, pauta: str | None = None) -> None:
    """Explica o erro em português. Se a IA estiver sobrecarregada, agenda novas tentativas sozinho;
    nos outros casos, oferece um botão para tentar de novo a mesma pauta."""
    bruto = str(e)
    dados = (update.get("callback_query") or {}).get("data", "")
    if not dados.startswith("p|"):
        dados = pauta or ""
    if getattr(e, "sobrecarga", False) and dados:
        _agendar_repeticao(dados)
        texto = ("⏳ A inteligência artificial está sobrecarregada agora (problema passageiro do lado do Google, "
                 f"não do seu post). Vou tentar de novo sozinho daqui a {INTERVALO_REPETICAO_MIN} minutos, "
                 f"até {MAX_REPETICOES} vezes. Se preferir, toque abaixo para tentar já.")
        botoes = [[("🔁 Tentar agora", dados)]]
    else:
        rede = any(x in bruto for x in ("Connection", "Timeout", "timed out", "Sem conexão", "reset by peer"))
        texto = ("❌ A conexão caiu no meio do caminho (falha de rede passageira, não é erro seu nem do conteúdo)."
                 if rede else f"❌ Deu erro: {html.escape(bruto)[:500]}")
        botoes = None
        if dados:
            texto += "\n\nNada foi perdido: é só tocar abaixo para eu escrever esta pauta de novo."
            botoes = [[("🔁 Tentar de novo", dados)]]
        elif "message" in update and (update["message"].get("text") or "").startswith(("/pautas",)):
            texto += "\n\nMande o mesmo comando de novo para tentar outra vez."
    try:
        telegram.enviar_texto(texto, botoes)
    except Exception as e2:  # noqa: BLE001
        log(f"Não consegui nem avisar o erro no Telegram: {e2}")


def _agendar_repeticao(dados: str) -> None:
    fila = ler_estado("repeticoes", [])
    item = next((r for r in fila if r["dados"] == dados), None)
    if item is None:
        item = {"dados": dados, "tentativas": 0}
        fila.append(item)
    item["quando"] = (agora() + timedelta(minutes=INTERVALO_REPETICAO_MIN)).isoformat()
    salvar_estado("repeticoes", fila)


def _processar_repeticoes() -> None:
    """Refaz sozinho as pautas que falharam por sobrecarga da IA, quando chega a hora."""
    fila = ler_estado("repeticoes", [])
    if not fila:
        return
    devidas = [r for r in fila if datetime.fromisoformat(r["quando"]) <= agora()]
    if not devidas:
        return
    restantes = [r for r in fila if r not in devidas]
    salvar_estado("repeticoes", restantes)
    for r in devidas:
        _, lote, indice = r["dados"].split("|")
        try:
            _gerar_post(lote, int(indice))
        except Exception as e:  # noqa: BLE001
            r["tentativas"] += 1
            log(f"Repetição automática falhou ({r['tentativas']}/{MAX_REPETICOES}): {e}")
            if getattr(e, "sobrecarga", False) and r["tentativas"] < MAX_REPETICOES:
                r["quando"] = (agora() + timedelta(minutes=INTERVALO_REPETICAO_MIN)).isoformat()
                salvar_estado("repeticoes", ler_estado("repeticoes", []) + [r])
            elif telegram.configurado():
                telegram.enviar_texto("❌ A IA continua indisponível depois de várias tentativas. "
                                      "Toque abaixo para tentar mais tarde.", [[("🔁 Tentar de novo", r["dados"])]])


def _cancelar_repeticao(dados: str) -> None:
    fila = ler_estado("repeticoes", [])
    if any(r["dados"] == dados for r in fila):
        salvar_estado("repeticoes", [r for r in fila if r["dados"] != dados])


def _git(*args: str) -> bool:
    return subprocess.run(["git", *args], cwd=RAIZ).returncode == 0


def _sincronizar_git(salvar: bool = True) -> None:
    """Dentro do GitHub Actions: grava o estado no repositório e traz o que outras rotinas gravaram."""
    if not env("GITHUB_ACTIONS"):
        return
    if salvar:
        for pasta in ("estado", "publicacoes"):
            if (RAIZ / pasta).exists():
                _git("add", pasta)
        if not _git("diff", "--cached", "--quiet"):
            _git("commit", "-q", "-m", "robô: atualiza estado [skip ci]")
    ramo = env("GITHUB_REF_NAME") or "main"
    for _ in range(3):
        if (_git("pull", "-q", "--rebase", "--autostash", "-X", "theirs", "origin", ramo)
                and (not salvar or _git("push", "-q", "origin", f"HEAD:{ramo}"))):
            return
        time.sleep(5)
    log("Git: não consegui sincronizar o estado nesta volta; tento de novo na próxima.")


def _versao_codigo() -> str:
    """Identifica a versão do programa (pasta src, templates e config.yaml) no repositório local."""
    r = subprocess.run(["git", "rev-parse", "HEAD:src", "HEAD:templates", "HEAD:config.yaml"],
                       cwd=RAIZ, capture_output=True, text=True)
    return r.stdout


def cmd_escutar() -> None:
    """Fica escutando o Telegram por alguns minutos e responde na hora (long polling).
    A cada volta também publica os posts cujo horário chegou."""
    minutos = float(env("ESCUTAR_MINUTOS") or 9)
    fim = time.time() + minutos * 60
    log(f"Escutando o Telegram por {minutos:g} minutos…")
    versao = _versao_codigo()
    while True:
        _sincronizar_git(salvar=False)
        restante = fim - time.time()
        if restante <= 0:
            break
        if _versao_codigo() != versao:
            # o programa foi atualizado no repositório: reinicia já com o código novo,
            # para nunca responder com a versão antiga
            log("Código atualizado no repositório; reiniciando com a versão nova…")
            os.environ["ESCUTAR_MINUTOS"] = f"{restante / 60:.2f}"
            os.execv(sys.executable, [sys.executable, "-m", "src.main", "escutar"])
        _resolver_conflitos()
        try:
            if cmd_ciclo(espera=int(min(25, max(1, restante)))):
                _sincronizar_git()
        except Exception as e:  # noqa: BLE001  falha de rede passageira: espera um pouco e segue
            log(f"Erro ao escutar o Telegram: {e}")
            time.sleep(10)
        cmd_publicar()
        _sincronizar_git()


def _pausa_ativa() -> datetime | None:
    ate = ler_estado("pausa_publicacao", {}).get("ate")
    if ate and datetime.fromisoformat(ate) > agora():
        return datetime.fromisoformat(ate)
    return None


def _pausar_publicacoes(horas: int, motivo: str) -> datetime:
    ate = agora() + timedelta(hours=horas)
    salvar_estado("pausa_publicacao", {"ate": ate.isoformat(), "motivo": motivo})
    posts = _posts()
    if _empurrar_fila(posts, ate):
        _salvar_posts(posts)
    return ate


def _empurrar_fila(posts: dict, a_partir_de: datetime) -> list[str]:
    """Empurra a fila para depois de `a_partir_de`, mantendo a ordem: cada post vai para o primeiro
    horário livre que não seja antes do seu horário original. Nenhum post é antecipado."""
    fila = sorted(((pid, p) for pid, p in posts.items() if p.get("status") == "agendado" and p.get("publicar_em")),
                  key=lambda x: x[1]["publicar_em"])
    horarios = config()["rotina"]["horarios_publicacao"]
    cursor = a_partir_de
    movidos = []
    for pid, p in fila:
        original = datetime.fromisoformat(p["publicar_em"])
        minimo = max(original, cursor)
        novo = None
        for dia in range(0, 400):
            base = (minimo + timedelta(days=dia)).date()
            for h in horarios:
                hh, mm = (int(x) for x in h.split(":"))
                t = datetime(base.year, base.month, base.day, hh, mm, tzinfo=fuso())
                if t >= minimo:
                    novo = t
                    break
            if novo:
                break
        if novo != original:
            p["publicar_em"] = novo.isoformat()
            movidos.append(pid)
        cursor = novo + timedelta(minutes=1)
    return movidos


def _reencaixar_atrasados(posts: dict) -> list[str]:
    """Posts que ficaram para trás (pausa, robô parado) vão para os próximos horários livres,
    em vez de saírem todos de uma vez, o que o Instagram trata como spam."""
    limite = agora() - timedelta(hours=1)
    atrasados = sorted((pid for pid, p in posts.items() if p.get("status") == "agendado" and p.get("publicar_em")
                        and datetime.fromisoformat(p["publicar_em"]) < limite),
                       key=lambda k: posts[k]["publicar_em"])
    if not atrasados:
        return []
    ocupados = {datetime.fromisoformat(p["publicar_em"]) for k, p in posts.items()
                if p.get("status") == "agendado" and p.get("publicar_em") and k not in atrasados}
    for pid in atrasados:
        novo = _proximo_horario(ocupados)
        ocupados.add(novo)
        posts[pid]["publicar_em"] = novo.isoformat()
    return atrasados


def cmd_publicar() -> None:
    posts = _posts()
    pausa = _pausa_ativa()
    if pausa:
        log(f"Publicações pausadas até {pausa:%d/%m %H:%M}.")
        return
    mudados = _reencaixar_atrasados(posts)
    if mudados and telegram.configurado():
        telegram.enviar_texto(f"🗓 {len(mudados)} post(s) atrasado(s) foram para os próximos horários livres, "
                              "para não saírem todos de uma vez. Veja na /fila.")
    devidos = sorted(((pid, p) for pid, p in posts.items()
                      if p["status"] == "agendado" and datetime.fromisoformat(p["publicar_em"]) <= agora()),
                     key=lambda x: x[1]["publicar_em"])[:1]  # no máximo um post por rodada
    for pid, p in devidos:
        try:
            if not instagram.configurado():
                p["status"] = "pronto_para_postar_manual"
                if telegram.configurado():
                    telegram.enviar_texto("📌 Instagram ainda não conectado: o post está pronto para você publicar "
                                          "manualmente (as imagens estão na prévia acima).")
                continue
            if p.get("tentativas") or p.get("erro") or p.get("conferir_antes"):
                ja = instagram.procurar_publicado(p["legenda"])
                if ja:
                    p.update(status="publicado", ig_id=ja["id"], link=ja.get("permalink"),
                             publicado_em=agora().isoformat(), tentativas=0)
                    p.pop("erro", None)
                    p.pop("conferir_antes", None)
                    if telegram.configurado():
                        telegram.enviar_texto(f"✅ Este post já estava no ar, não publiquei de novo: {ja.get('permalink', '')}")
                    continue
            urls = [_url_publica(RAIZ / caminho) for caminho in p["imagens"]]
            res = instagram.publicar_carrossel(urls, p["legenda"])
            p.update(status="publicado", ig_id=res["id"], link=res.get("permalink"), publicado_em=agora().isoformat())
            p.pop("conferir_antes", None)
            if telegram.configurado():
                telegram.enviar_texto(f"🚀 Publicado! {res.get('permalink', '')}")
            if p.get("story") and config()["rotina"].get("story_apos_post", False):
                try:
                    st = instagram.publicar_story(_url_publica(RAIZ / p["story"]))
                    p["story_id"] = st["id"]
                    if telegram.configurado():
                        telegram.enviar_texto("📲 Story de divulgação publicado.")
                except Exception as e:  # noqa: BLE001  o post já está no ar; só avisa
                    log(f"Falha no story de {pid}: {e}")
                    if telegram.configurado():
                        telegram.enviar_texto(f"⚠️ O post foi publicado, mas o story falhou: {html.escape(str(e))[:300]}")
        except Exception as e:  # noqa: BLE001
            _registrar_falha(pid, p, e)
    _salvar_posts(posts)


MAX_TENTATIVAS_AUTOMATICAS = 3


def _botoes_falha(pid: str):
    return [[("🔁 Tentar de novo agora", f"t|{pid}")],
            [("⏰ Reagendar p/ próximo horário", f"g|{pid}")],
            [("📌 Vou postar à mão", f"m|{pid}"), ("🗑 Descartar", f"d|{pid}")]]


def _registrar_falha(pid: str, p: dict, e: Exception) -> None:
    """Erro passageiro: tenta de novo sozinho (até 3 vezes, com intervalo). Erro de configuração:
    marca o post como erro e manda no Telegram os botões para tentar de novo ou reagendar."""
    log(f"Falha ao publicar {pid}: {e}")
    p["erro"] = str(e)[:500]
    p["tentativas"] = p.get("tentativas", 0) + 1
    titulo = html.escape(p.get("pauta", {}).get("titulo", ""))
    # O Instagram às vezes publica e mesmo assim responde com erro: confere antes de qualquer coisa.
    if getattr(e, "apos_publicar", False):
        time.sleep(15)
        ja = instagram.procurar_publicado(p.get("legenda", ""))
        if ja:
            p.update(status="publicado", ig_id=ja["id"], link=ja.get("permalink"), publicado_em=agora().isoformat())
            p.pop("erro", None)
            if getattr(e, "bloqueio_antispam", False):
                ate = _pausar_publicacoes(24, "bloqueio anti-spam do Instagram")
                extra = f"\n\n⏸ O Instagram reclamou de excesso de atividade: pausei as publicações até {ate:%d/%m às %H:%M}."
            else:
                extra = ""
            if telegram.configurado():
                telegram.enviar_texto(f"✅ Publicado: <b>{titulo}</b> {ja.get('permalink', '')}{extra}")
            return
    if getattr(e, "bloqueio_antispam", False):
        _pausar_publicacoes(24, "bloqueio anti-spam do Instagram")
    if getattr(e, "passageiro", False) and p["tentativas"] < MAX_TENTATIVAS_AUTOMATICAS:
        p["publicar_em"] = (agora() + timedelta(minutes=10 * p["tentativas"])).isoformat()
        log(f"Erro passageiro; nova tentativa automática às {datetime.fromisoformat(p['publicar_em']):%H:%M}.")
        return
    p["status"] = "erro_publicacao"
    if telegram.configurado():
        dica = instagram.explicar(e)
        texto = (f"❌ Não consegui publicar <b>{titulo}</b>.\n\n"
                 + (f"💡 {html.escape(dica)}\n\n" if dica else "")
                 + f"<i>Detalhe técnico: {html.escape(str(e))[:350]}</i>\n\n"
                 "Depois de corrigir, use um dos botões. O post fica guardado, não precisa gerar de novo.")
        telegram.enviar_texto(texto, _botoes_falha(pid), responder_a=p.get("msg_id"))


def _com_erro() -> list[tuple[str, dict]]:
    fila = [(pid, p) for pid, p in _posts().items() if p.get("status") == "erro_publicacao"]
    return sorted(fila, key=lambda x: x[1].get("publicar_em") or x[1].get("criado_em", ""))


def _retomar(pid: str, post: dict, agora_mesmo: bool) -> str:
    quando = agora() if agora_mesmo else _proximo_horario()
    pausa = _pausa_ativa()
    if pausa and quando < pausa:
        quando = max(quando, pausa)
    post.update(status="agendado", publicar_em=quando.isoformat(), tentativas=0, conferir_antes=True)
    post.pop("erro", None)
    titulo = html.escape(post.get("pauta", {}).get("titulo", ""))
    if pausa:
        return (f"⏸ As publicações estão pausadas até {pausa:%d/%m às %H:%M} (bloqueio anti-spam do Instagram). "
                f"<b>{titulo}</b> vai ao ar no primeiro horário depois disso.")
    if agora_mesmo:
        return f"🔁 Tentando publicar de novo: <b>{titulo}</b>. Em alguns minutos te aviso."
    return f"⏰ Reagendado: <b>{titulo}</b> vai ao ar em {quando:%d/%m às %H:%M}."


def cmd_metricas() -> None:
    if not instagram.configurado():
        log("Instagram não configurado; sem métricas.")
        return
    posts = _posts()
    limite = agora() - timedelta(days=30)
    por_quadro: dict[str, list] = {}
    linhas = []
    falhas = 0
    for pid, p in posts.items():
        if p["status"] != "publicado" or not p.get("ig_id") or datetime.fromisoformat(p["publicado_em"]) < limite:
            continue
        m = instagram.metricas(p["ig_id"])
        if not m:
            falhas += 1
            continue
        p["metricas"] = m
        alcance = m.get("reach") or m.get("views") or 0
        por_quadro.setdefault(p["quadro"], []).append((alcance, m.get("saved", 0), m.get("shares", 0)))
        linhas.append((alcance, p["pauta"].get("titulo", ""), m))
    _salvar_posts(posts)
    if falhas and not linhas:
        erro = instagram.ultimo_erro_metricas or "motivo desconhecido"
        log(f"Métricas: nenhuma leitura funcionou ({erro})")
        if telegram.configurado():
            telegram.enviar_texto("📊 Não consegui ler as métricas desta semana: a Meta recusou a consulta.\n\n"
                                  f"💡 {html.escape(instagram.explicar_texto(erro))}\n\n"
                                  f"<i>Detalhe técnico: {html.escape(erro)[:300]}</i>")
        return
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
    problemas: dict = {}
    imagens = artes.gerar_imagens(post, SAIDA_DIR / "exemplo", problemas)
    print("\n".join(str(i) for i in imagens))
    for n, lista in _juntar(artes.checar_texto(post), problemas).items():
        print(f"Slide {n}: " + "; ".join(lista))


COMANDOS = {n[4:]: f for n, f in globals().items() if n.startswith("cmd_")}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMANDOS:
        print(__doc__)
        sys.exit(1)
    COMANDOS[sys.argv[1]]()
