"""Cliente de IA independente de fornecedor.

Fala o formato "chat completions" compatível com OpenAI, que Gemini, Groq,
xAI (Grok), Anthropic e OpenRouter aceitam. A ordem de preferência fica em
config.yaml; o primeiro provedor com chave configurada é usado, e se ele
falhar o próximo é tentado.
"""
from __future__ import annotations

import json
import re
import time

import requests

from .util import config, env, log


class SemProvedorDisponivel(RuntimeError):
    sobrecarga = False


class ErroIA(RuntimeError):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status

    @property
    def sobrecarga(self) -> bool:
        """503 (modelo sobrecarregado), 429 (limite) ou 500/502/504: problema passageiro do provedor."""
        return self.status in (429, 500, 502, 503, 504) or self.status is None


def _chamar(prov: dict, modelo: str, chave: str, sistema: str, usuario: str, temperatura: float) -> str:
    url = prov["base_url"].rstrip("/") + "/chat/completions"
    corpo = {
        "model": modelo,
        "temperature": temperatura,
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": usuario},
        ],
    }
    try:
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {chave}", "Content-Type": "application/json"},
            json=corpo,
            timeout=120,
        )
    except requests.RequestException as e:
        raise ErroIA(f"{prov['nome']} ({modelo}): falha de rede ({e.__class__.__name__})") from e
    if resp.status_code >= 400:
        raise ErroIA(f"{prov['nome']} ({modelo}) respondeu {resp.status_code}: {resp.text[:200]}", resp.status_code)
    dados = resp.json()
    return dados["choices"][0]["message"]["content"]


ESPERAS_SOBRECARGA = (5, 20)  # segundos entre as tentativas no mesmo modelo quando ele está sobrecarregado


def gerar(sistema: str, usuario: str, temperatura: float | None = None) -> tuple[str, str]:
    """Devolve (texto, nome_do_provedor).

    Ordem: cada provedor com chave cadastrada; dentro dele, o modelo principal e depois os
    "modelos_reserva". Se um modelo estiver sobrecarregado (503/429), espera um pouco e tenta de novo
    antes de passar ao próximo. Erros de chave ou de pedido (400/401/403) pulam direto para o próximo."""
    cfg = config()["ia"]
    temp = cfg.get("temperatura", 0.6) if temperatura is None else temperatura
    erros = []
    for prov in cfg["provedores"]:
        chave = env(prov["chave_env"])
        if not chave:
            continue
        for modelo in [prov["modelo"], *prov.get("modelos_reserva", [])]:
            for tentativa in range(len(ESPERAS_SOBRECARGA) + 1):
                try:
                    log(f"IA: usando {prov['nome']} ({modelo})")
                    return _chamar(prov, modelo, chave, sistema, usuario, temp), prov["nome"]
                except ErroIA as e:
                    erros.append(e)
                    log(f"IA: falha em {prov['nome']} ({modelo}): {e}")
                    if not e.sobrecarga or tentativa == len(ESPERAS_SOBRECARGA):
                        break
                    time.sleep(ESPERAS_SOBRECARGA[tentativa])
    if not erros:
        raise SemProvedorDisponivel(
            "Nenhuma chave de IA configurada. Cadastre ao menos GEMINI_API_KEY ou GROQ_API_KEY nos Secrets."
        )
    exc = SemProvedorDisponivel("Todos os provedores falharam:\n" + "\n".join(str(e) for e in erros))
    exc.sobrecarga = all(e.sobrecarga for e in erros)
    raise exc


def pesquisar(sistema: str, pergunta: str) -> tuple[str, list[dict]]:
    """Pesquisa na web com o Google Search do Gemini (grounding).

    Devolve (texto, fontes), em que fontes é uma lista de {"titulo", "url"}.
    Usa a API nativa do Gemini, porque a busca não existe no formato OpenAI-compatível.
    Levanta RuntimeError se não houver GEMINI_API_KEY ou se a busca falhar.
    """
    cfg = config()["ia"].get("pesquisa", {})
    chave = env(cfg.get("chave_env", "GEMINI_API_KEY"))
    if not chave:
        raise RuntimeError("Sem GEMINI_API_KEY: a apuração na web precisa do Gemini.")
    erros = []
    for modelo in cfg.get("modelos", ["gemini-flash-latest", "gemini-flash-lite-latest"]):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
        corpo = {
            "systemInstruction": {"parts": [{"text": sistema}]},
            "contents": [{"role": "user", "parts": [{"text": pergunta}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.2},
        }
        try:
            log(f"IA: pesquisando na web com {modelo}")
            resp = requests.post(url, headers={"x-goog-api-key": chave, "Content-Type": "application/json"},
                                 json=corpo, timeout=180)
            if resp.status_code >= 400:
                raise RuntimeError(f"{modelo} respondeu {resp.status_code}: {resp.text[:300]}")
            cand = (resp.json().get("candidates") or [{}])[0]
            texto = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", [])).strip()
            if not texto:
                raise RuntimeError(f"{modelo} devolveu resposta vazia")
            fontes, vistos = [], set()
            for ch in cand.get("groundingMetadata", {}).get("groundingChunks", []):
                web = ch.get("web") or {}
                if web.get("uri") and web["uri"] not in vistos:
                    vistos.add(web["uri"])
                    fontes.append({"titulo": web.get("title", ""), "url": web["uri"]})
            return texto, fontes
        except Exception as e:  # noqa: BLE001
            erros.append(str(e))
            log(f"IA: pesquisa falhou em {modelo}: {e}")
    raise RuntimeError("A pesquisa na web falhou:\n" + "\n".join(erros))


def extrair_json(texto: str):
    """Extrai o primeiro objeto JSON de uma resposta (tolerando ```json ... ```)."""
    texto = texto.strip()
    bloco = re.search(r"```(?:json)?\s*(.*?)```", texto, re.S)
    if bloco:
        texto = bloco.group(1).strip()
    inicio = min([i for i in (texto.find("{"), texto.find("[")) if i >= 0], default=-1)
    if inicio < 0:
        raise ValueError("A resposta da IA não contém JSON.")
    abre = texto[inicio]
    fecha = "}" if abre == "{" else "]"
    nivel, em_string, escape = 0, False, False
    for i in range(inicio, len(texto)):
        c = texto[i]
        if em_string:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                em_string = False
            continue
        if c == '"':
            em_string = True
        elif c == abre:
            nivel += 1
        elif c == fecha:
            nivel -= 1
            if nivel == 0:
                return json.loads(texto[inicio : i + 1])
    raise ValueError("JSON incompleto na resposta da IA.")


def gerar_json(sistema: str, usuario: str, temperatura: float | None = None):
    """Gera e faz o parse do JSON; se vier quebrado, pede uma correção uma vez."""
    texto, prov = gerar(sistema, usuario, temperatura)
    try:
        return extrair_json(texto), prov
    except Exception as e:  # noqa: BLE001
        log(f"IA: JSON inválido ({e}); pedindo correção")
        texto2, prov = gerar(
            sistema,
            usuario + "\n\nSua resposta anterior não era um JSON válido. Responda APENAS com o JSON, sem comentários.",
            0.2,
        )
        return extrair_json(texto2), prov
