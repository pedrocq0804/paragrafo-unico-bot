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


class ErroInstagram(RuntimeError):
    """Erro devolvido pela API. `passageiro` indica se vale tentar de novo sozinho mais tarde."""

    def __init__(self, caminho: str, erro: dict):
        self.erro = erro if isinstance(erro, dict) else {"message": str(erro)}
        self.codigo = self.erro.get("code")
        self.subcodigo = self.erro.get("error_subcode")
        self.passageiro = bool(self.erro.get("is_transient")) or self.codigo in (1, 2, 4, 17, 32, 341, 613) \
            or self.subcodigo in (2207001, 2207003, 2207020, 2207032)
        super().__init__(f"Instagram {caminho}: {self.erro}")


# Explicações em português para os erros mais comuns da Meta
_DICAS = [
    (lambda e: "API access blocked" in str(e.erro.get("message", "")),
     "A Meta bloqueou o acesso do app à API. Costuma ser: app em modo de desenvolvimento sem a conta como "
     "testadora (ou convite não aceito), app ou portfólio empresarial com restrição, ou conta nova demais. "
     "Veja os alertas no painel do app em developers.facebook.com."),
    (lambda e: e.codigo == 190, "O token de acesso expirou ou foi invalidado. Gere um novo e atualize o Secret IG_ACCESS_TOKEN."),
    (lambda e: e.codigo in (10, 200) or e.subcodigo == 2207051,
     "Falta permissão no token (instagram_business_content_publish ou equivalente). Gere o token de novo marcando as permissões."),
    (lambda e: e.subcodigo == 2207052 or e.codigo == 9004,
     "O Instagram não conseguiu baixar as imagens. Confira se o repositório do GitHub continua público."),
    (lambda e: e.codigo in (4, 17, 32, 613) or e.subcodigo == 2207042,
     "Limite de chamadas ou de posts atingido. É passageiro: tento de novo mais tarde."),
]


def explicar(erro: Exception) -> str:
    if isinstance(erro, ErroInstagram):
        for teste, dica in _DICAS:
            try:
                if teste(erro):
                    return dica
            except Exception:  # noqa: BLE001
                continue
    return ""


def _req(metodo: str, caminho: str, **params):
    params["access_token"] = env("IG_ACCESS_TOKEN")
    try:
        resp = requests.request(metodo, f"{_base()}/{caminho}", params=params, timeout=90)
        dados = resp.json()
    except (requests.RequestException, ValueError) as e:
        err = ErroInstagram(caminho, {"message": f"falha de rede: {e}"})
        err.passageiro = True
        raise err from e
    if resp.status_code >= 400 or "error" in dados:
        raise ErroInstagram(caminho, dados.get("error", dados))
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


METRICAS = ("reach", "views", "likes", "comments", "saved", "shares")
ultimo_erro_metricas: str | None = None


def _ler_valores(dados: dict) -> dict:
    saida = {}
    for item in dados.get("data", []):
        valores = item.get("values") or [{}]
        valor = item.get("total_value", {}).get("value", valores[0].get("value"))
        if valor is not None:
            saida[item.get("name")] = valor
    return saida


def metricas(media_id: str) -> dict:
    """Métricas de um post. Tenta numa chamada só; se falhar, usa a rota alternativa (?ids=), que contorna
    uma instabilidade conhecida da Meta; por fim, métrica por métrica. Dicionário vazio = não deu para ler."""
    global ultimo_erro_metricas
    tentativas = [
        lambda: _ler_valores(_req("GET", f"{media_id}/insights", metric=",".join(METRICAS))),
        lambda: _ler_valores(_req("GET", "", ids=media_id,
                                  fields=f"insights.metric({','.join(METRICAS)})").get(media_id, {}).get("insights", {})),
    ]
    for tentativa in tentativas:
        try:
            m = tentativa()
            if m:
                return m
        except Exception as e:  # noqa: BLE001
            ultimo_erro_metricas = str(e)
    saida = {}
    for metrica in METRICAS:  # algumas métricas podem não existir para o tipo de post
        try:
            saida.update(_ler_valores(_req("GET", f"{media_id}/insights", metric=metrica)))
        except Exception as e:  # noqa: BLE001
            ultimo_erro_metricas = str(e)
    return saida


def explicar_texto(erro: str) -> str:
    if "190" in erro:
        return "O token expirou ou foi invalidado. Gere um novo e atualize o Secret IG_ACCESS_TOKEN."
    if "(#10)" in erro or "'code': 10" in erro or "permission" in erro.lower() or "'code': 200" in erro:
        return ("Falta a permissão de métricas no token (instagram_manage_insights ou "
                "instagram_business_manage_insights). Gere o token de novo marcando essa permissão.")
    return "Pode ser instabilidade passageira da Meta; na próxima semana tento de novo."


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
