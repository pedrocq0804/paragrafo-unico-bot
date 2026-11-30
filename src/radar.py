"""Radar de notícias: lê os feeds RSS e devolve as manchetes recentes."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from html import unescape

import feedparser
import requests

from .util import config, ler_estado, log, salvar_estado

USER_AGENT = "Mozilla/5.0 (compatible; ParagrafoUnicoBot/1.0)"


def _limpar(texto: str, limite: int = 400) -> str:
    texto = re.sub(r"<[^>]+>", " ", unescape(texto or ""))
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto[:limite]


def _data(entry) -> datetime | None:
    for campo in ("published_parsed", "updated_parsed"):
        valor = entry.get(campo)
        if valor:
            return datetime(*valor[:6], tzinfo=timezone.utc)
    return None


def coletar() -> list[dict]:
    cfg = config()["radar"]
    limite = datetime.now(timezone.utc) - timedelta(hours=cfg.get("horas_para_tras", 30))
    vistos = set(ler_estado("noticias_vistas", []))
    noticias: list[dict] = []
    for feed in cfg["feeds"]:
        try:
            resp = requests.get(feed["url"], headers={"User-Agent": USER_AGENT}, timeout=20)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
        except Exception as e:  # noqa: BLE001
            log(f"Radar: feed {feed['nome']} indisponível ({e})")
            continue
        n = 0
        for entry in parsed.entries:
            if n >= cfg.get("max_noticias_por_feed", 15):
                break
            data = _data(entry)
            if data and data < limite:
                continue
            link = entry.get("link", "")
            chave = hashlib.sha1((link or entry.get("title", "")).encode()).hexdigest()[:16]
            if chave in vistos:
                continue
            noticias.append(
                {
                    "id": chave,
                    "fonte": feed["nome"],
                    "titulo": _limpar(entry.get("title", ""), 200),
                    "resumo": _limpar(entry.get("summary", "")),
                    "link": link,
                    "data": data.isoformat() if data else None,
                }
            )
            n += 1
    log(f"Radar: {len(noticias)} notícias novas")
    return noticias


def marcar_vistas(ids: list[str]) -> None:
    vistos = ler_estado("noticias_vistas", [])
    vistos.extend(ids)
    salvar_estado("noticias_vistas", vistos[-3000:])
