"""Pauteiro (escolhe os ganchos) e redator (escreve o carrossel)."""
from __future__ import annotations

import json

from . import ia
from .prompts import PAUTEIRO_SISTEMA, REDATOR_SISTEMA, REVISOR_SISTEMA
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


def _revisar(post: dict, entrada: dict) -> dict:
    """Segunda passada da IA, como revisor jurídico. Se falhar, mantém o texto e avisa nos pontos a verificar."""
    pedido = {"material": entrada, "carrossel": {k: post.get(k) for k in
              ("quadro", "slides", "legenda", "fontes", "pontos_a_verificar")}}
    try:
        dados, _ = ia.gerar_json(REVISOR_SISTEMA, json.dumps(pedido, ensure_ascii=False), 0.2)
        revisao = [str(x) for x in (dados.get("revisao") or [])] if isinstance(dados, dict) else []
        revisado = _validar(dados)
        revisado["revisao"] = revisao
        return revisado
    except Exception as e:  # noqa: BLE001  sem revisão automática, o advogado confere com mais atenção
        log(f"Revisão jurídica automática falhou: {e}")
        post.setdefault("pontos_a_verificar", []).insert(0, "A revisão jurídica automática não rodou: confira tudo com atenção redobrada.")
        post["revisao"] = []
        return post


def escrever_post(pauta: dict, instrucao_extra: str | None = None) -> dict:
    entrada = {
        "pauta": {k: pauta.get(k) for k in ("quadro", "titulo", "angulo", "por_que_agora")},
        "fatos_confirmados": pauta.get("fatos", []),
        "noticias": pauta.get("noticias", []),
    }
    if instrucao_extra:
        entrada["ajuste_pedido_pelo_advogado"] = instrucao_extra
    dados, prov = ia.gerar_json(REDATOR_SISTEMA, json.dumps(entrada, ensure_ascii=False), 0.6)
    post = _validar(dados)
    post = _revisar(post, entrada)
    post["provedor"] = prov
    if not post["fontes"]:
        post["fontes"] = [n["link"] for n in pauta.get("noticias", []) if n.get("link")]
    return post
