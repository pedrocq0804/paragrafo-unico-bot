"""Publicação no Instagram pela API oficial (Instagram API com login do Instagram).

Requisitos: conta Profissional, um app no Meta for Developers com a permissão
instagram_business_content_publish, e um token de acesso de longa duração.
As imagens precisam estar em URL pública: usamos o próprio repositório do
GitHub (por isso ele deve ser público).
"""
from __future__ import annotations

import time

import requests

from .util import env, log

VERSAO = "v23.0"


def _token_facebook() -> bool:
    """Token do login unificado (usuário do sistema, começa com EAA) usa a Graph API do Facebook;
    token do login do Instagram (começa com IG) usa graph.instagram.com."""
    return not (env("IG_ACCESS_TOKEN") or "").startswith("IG")


def _base() -> str:
    host = "graph.facebook.com" if _token_facebook() else "graph.instagram.com"
    return f"https://{host}/{VERSAO}"


def configurado() -> bool:
    return bool(env("IG_ACCESS_TOKEN") and env("IG_USER_ID"))


def _req(metodo: str, caminho: str, **params):
    params["access_token"] = env("IG_ACCESS_TOKEN")
    resp = requests.request(metodo, f"{_base()}/{caminho}", params=params, timeout=90)
    dados = resp.json()
    if resp.status_code >= 400 or "error" in dados:
        raise RuntimeError(f"Instagram {caminho}: {dados.get('error', dados)}")
    return dados


def _esperar_pronto(container_id: str, limite_s: int = 120) -> None:
    inicio = time.time()
    while time.time() - inicio < limite_s:
        st = _req("GET", container_id, fields="status_code").get("status_code")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Container {container_id} com status {st}")
        time.sleep(5)
    raise RuntimeError(f"Container {container_id} não ficou pronto a tempo")


def publicar_carrossel(urls: list[str], legenda: str) -> dict:
    uid = env("IG_USER_ID")
    filhos = []
    for url in urls[:10]:
        c = _req("POST", f"{uid}/media", image_url=url, is_carousel_item="true")
        filhos.append(c["id"])
    for f in filhos:
        _esperar_pronto(f)
    carrossel = _req("POST", f"{uid}/media", media_type="CAROUSEL", children=",".join(filhos), caption=legenda)
    _esperar_pronto(carrossel["id"])
    pub = _req("POST", f"{uid}/media_publish", creation_id=carrossel["id"])
    info = _req("GET", pub["id"], fields="permalink,timestamp")
    log(f"Instagram: publicado {info.get('permalink')}")
    return {"id": pub["id"], "permalink": info.get("permalink")}


def publicar_story(url: str) -> dict:
    """Publica uma imagem como story. A API não aceita stickers (link, enquete etc.)."""
    uid = env("IG_USER_ID")
    c = _req("POST", f"{uid}/media", image_url=url, media_type="STORIES")
    _esperar_pronto(c["id"])
    pub = _req("POST", f"{uid}/media_publish", creation_id=c["id"])
    log(f"Instagram: story publicado ({pub['id']})")
    return {"id": pub["id"]}


def metricas(media_id: str) -> dict:
    """Métricas de um post. Os nomes de métricas da Meta mudam às vezes; erros viram campos vazios."""
    saida = {}
    for metrica in ("reach", "views", "likes", "comments", "saved", "shares"):
        try:
            d = _req("GET", f"{media_id}/insights", metric=metrica)
            saida[metrica] = d["data"][0]["values"][0]["value"]
        except Exception:  # noqa: BLE001
            continue
    return saida


def renovar_token() -> str | None:
    """Devolve o token renovado, ou None se o token não expira (usuário do sistema)."""
    if _token_facebook():
        log("Instagram: token de usuário do sistema não expira; nada a renovar.")
        return None
    resp = requests.get(
        "https://graph.instagram.com/refresh_access_token",
        params={"grant_type": "ig_refresh_token", "access_token": env("IG_ACCESS_TOKEN")},
        timeout=60,
    )
    dados = resp.json()
    if "access_token" not in dados:
        raise RuntimeError(f"Não consegui renovar o token: {dados}")
    return dados["access_token"]


def quem_sou() -> dict:
    if _token_facebook():
        d = _req("GET", env("IG_USER_ID"), fields="id,username")
        return {"user_id": d.get("id"), "username": d.get("username")}
    return _req("GET", "me", fields="user_id,username")
