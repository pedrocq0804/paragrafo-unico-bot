"""Pauteiro (escolhe os ganchos) e redator (escreve o carrossel)."""
from __future__ import annotations

import json

from . import ia
from .prompts import APURADOR_SISTEMA, ENXUGADOR_SISTEMA, PAUTEIRO_SISTEMA, REDATOR_SISTEMA, REVISOR_SISTEMA
from .util import config, ler_estado, log

QUADROS = {"PRAZO", "POLEMICA", "SEU_DIREITO", "FUNDAMENTAIS"}
TIPOS = {"capa", "lei", "lista", "texto", "final"}


def _temas_recentes() -> list[str]:
    posts = ler_estado("posts", {})
    publicados = [p for p in posts.values() if p.get("status") in ("publicado", "agendado", "aguardando_aprovacao")]
    publicados.sort(key=lambda p: p.get("criado_em", ""), reverse=True)
    return [p.get("pauta", {}).get("titulo", "") for p in publicados[:20]]


def _resumo_metricas() -> str:
    met = ler_estado("metricas_resumo", {})
    return met.get("texto", "Ainda sem métricas.")


def escolher_pautas(noticias: list[dict], eventos: list[dict]) -> list[dict]:
    """Prazos do calendário entram direto; a IA escolhe o restante entre as notícias."""
    n = config()["rotina"].get("pautas_por_rodada", 3)
    saida = [
        {"quadro": "PRAZO", "titulo": ev["tema"], "angulo": "Explicar o prazo e o que fazer se não for cumprido.",
         "por_que_agora": "Prazo do calendário", "noticias": [], "fatos": ev["fatos"]}
        for ev in eventos
    ]
    faltam = max(n - len(saida), 1)
    if not noticias:
        return saida
    entrada = {
        "quantidade_de_pautas": faltam,
        "temas_ja_cobertos_recentemente": _temas_recentes(),
        "desempenho_recente": _resumo_metricas(),
        "noticias": [{k: x[k] for k in ("id", "fonte", "titulo", "resumo")} for x in noticias[:120]],
    }
    dados, prov = ia.gerar_json(PAUTEIRO_SISTEMA, json.dumps(entrada, ensure_ascii=False), 0.5)
    pautas = dados.get("pautas", []) if isinstance(dados, dict) else dados
    por_id = {x["id"]: x for x in noticias}
    for p in pautas[:faltam]:
        p["quadro"] = p.get("quadro") if p.get("quadro") in QUADROS else "SEU_DIREITO"
        p["noticias"] = [por_id[i] for i in p.get("noticia_ids", []) if i in por_id]
        p["provedor"] = prov
        saida.append(p)
    return saida


def _validar(post: dict) -> dict:
    if post.get("quadro") not in QUADROS:
        post["quadro"] = "SEU_DIREITO"
    slides = [s for s in post.get("slides", []) if s.get("tipo") in TIPOS]
    if not slides or slides[0]["tipo"] != "capa":
        raise ValueError("O carrossel precisa começar por uma capa.")
    if slides[-1]["tipo"] != "final":
        slides.append({"tipo": "final", "titulo": "Guarde esta informação",
                       "itens": [], "cta": "Salve e mande para quem precisa saber disso."})
    capa = slides[0]
    if capa.get("destaque") and capa["destaque"] not in capa.get("titulo", ""):
        capa["destaque"] = ""
    post["slides"] = slides[:8]
    # Preferência do perfil: nada de travessão
    texto = json.dumps(post, ensure_ascii=False).replace(" — ", ", ").replace("—", ", ")
    post = json.loads(texto)
    aviso = config()["perfil"]["aviso_legal"]
    if aviso.split(".")[0] not in post.get("legenda", ""):
        post["legenda"] = post.get("legenda", "").rstrip() + "\n\n" + aviso
    post.setdefault("pontos_a_verificar", [])
    post.setdefault("fontes", [])
    return post


def apurar(pauta: dict) -> dict | None:
    """Procura a fonte primária na web antes de escrever. Devolve {"texto", "fontes"} ou None se não der."""
    if not config()["ia"].get("pesquisa", {}).get("ligada", True):
        return None
    linhas = [f"Assunto do post: {pauta.get('titulo', '')}",
              f"Ângulo jurídico pretendido: {pauta.get('angulo', '')}"]
    for f in pauta.get("fatos", []) or []:
        linhas.append(f"Fato já confirmado: {f}")
    for n in pauta.get("noticias", []) or []:
        linhas.append(f"Notícia ({n.get('fonte', '')}): {n.get('titulo', '')}. {n.get('resumo', '')} {n.get('link', '')}")
    linhas.append("Encontre a fonte primária e apure os fatos conforme as instruções.")
    try:
        texto, fontes = ia.pesquisar(APURADOR_SISTEMA, "\n".join(linhas))
        log(f"Apuração: {len(fontes)} fonte(s) encontradas")
        return {"texto": texto, "fontes": fontes}
    except Exception as e:  # noqa: BLE001  sem apuração, segue com as notícias e avisa o advogado
        log(f"Apuração na web falhou: {e}")
        return None


def _revisar(post: dict, entrada: dict) -> dict:
    """Segunda passada da IA, como revisor jurídico e editorial. Tenta duas vezes antes de desistir."""
    pedido = {"material": entrada, "carrossel": {k: post.get(k) for k in
              ("quadro", "slides", "legenda", "fontes", "pontos_a_verificar")}}
    ultimo_erro = None
    for temperatura in (0.2, 0.1):
        try:
            dados, _ = ia.gerar_json(REVISOR_SISTEMA, json.dumps(pedido, ensure_ascii=False), temperatura)
            if not isinstance(dados, dict):
                raise ValueError("o revisor não devolveu um carrossel")
            revisao = [str(x) for x in (dados.get("revisao") or [])]
            veredito = "corrigido" if revisao or dados.get("veredito") == "corrigido" else "ok"
            revisado = _validar(dados)
            revisado["revisao"], revisado["veredito"] = revisao, veredito
            return revisado
        except Exception as e:  # noqa: BLE001
            ultimo_erro = e
            log(f"Revisão jurídica automática falhou (tentativa com temperatura {temperatura}): {e}")
    post.setdefault("pontos_a_verificar", []).insert(
        0, f"A revisão jurídica automática não rodou ({str(ultimo_erro)[:80]}): confira tudo com atenção redobrada.")
    post["revisao"], post["veredito"] = [], "sem_revisao"
    return post


def encurtar(post: dict, problemas: dict[int, list[str]]) -> dict:
    """Pede à IA que reescreva só os slides com problema de formatação. Se falhar, devolve o post como estava."""
    pedido = {"problemas_por_slide": {str(k): v for k, v in problemas.items()},
              "carrossel": {k: post.get(k) for k in ("quadro", "slides", "legenda", "fontes", "pontos_a_verificar")}}
    try:
        dados, _ = ia.gerar_json(ENXUGADOR_SISTEMA, json.dumps(pedido, ensure_ascii=False), 0.2)
        ajustes = [str(x) for x in (dados.get("ajustes") or [])] if isinstance(dados, dict) else []
        novo = _validar(dados)
        for campo in ("revisao", "veredito", "provedor", "apuracao", "fontes_apuracao"):
            if campo in post:
                novo[campo] = post[campo]
        novo["ajustes_formatacao"] = ajustes
        return novo
    except Exception as e:  # noqa: BLE001
        log(f"Ajuste de formatação falhou: {e}")
        return post


def escrever_post(pauta: dict, instrucao_extra: str | None = None) -> dict:
    """Apura (se ainda não apurou), escreve e revisa. Guarda a apuração em pauta["apuracao"] para reaproveitar."""
    if not pauta.get("apuracao"):
        pauta["apuracao"] = apurar(pauta) or {}
    apuracao = pauta.get("apuracao") or {}
    entrada = {
        "pauta": {k: pauta.get(k) for k in ("quadro", "titulo", "angulo", "por_que_agora")},
        "fatos_confirmados": pauta.get("fatos", []),
        "noticias": pauta.get("noticias", []),
    }
    if apuracao.get("texto"):
        entrada["apuracao_na_fonte_primaria"] = apuracao["texto"]
    if instrucao_extra:
        entrada["ajuste_pedido_pelo_advogado"] = instrucao_extra
    dados, prov = ia.gerar_json(REDATOR_SISTEMA, json.dumps(entrada, ensure_ascii=False), 0.6)
    post = _validar(dados)
    post = _revisar(post, entrada)
    post["provedor"] = prov
    if apuracao.get("texto"):
        post["apuracao"] = apuracao["texto"]
        post["fontes_apuracao"] = apuracao.get("fontes", [])
    elif config()["ia"].get("pesquisa", {}).get("ligada", True):
        post["pontos_a_verificar"].insert(0, "A apuração na fonte primária não rodou: o texto se baseia só nas notícias.")
    if not post["fontes"]:
        post["fontes"] = [n["link"] for n in pauta.get("noticias", []) if n.get("link")]
    return post
