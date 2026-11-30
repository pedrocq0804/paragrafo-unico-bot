"""Funções comuns: configuração, estado persistido, datas e log."""
from __future__ import annotations

import json
import secrets
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

RAIZ = Path(__file__).resolve().parent.parent
ESTADO_DIR = RAIZ / "estado"
SAIDA_DIR = RAIZ / "publicacoes"


def config() -> dict:
    with open(RAIZ / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def fuso() -> ZoneInfo:
    return ZoneInfo(config().get("fuso", "America/Sao_Paulo"))


def agora() -> datetime:
    return datetime.now(fuso())


def log(*partes) -> None:
    print(f"[{agora():%H:%M:%S}]", *partes, file=sys.stderr, flush=True)


def env(nome: str) -> str | None:
    valor = os.environ.get(nome, "").strip()
    return valor or None


# ---------------------------------------------------------------------
#  Estado: arquivos JSON dentro de /estado, versionados pelo próprio
#  GitHub Actions (cada execução faz commit das mudanças).
# ---------------------------------------------------------------------
def ler_estado(nome: str, padrao):
    caminho = ESTADO_DIR / f"{nome}.json"
    if not caminho.exists():
        return padrao
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def salvar_estado(nome: str, dados) -> None:
    ESTADO_DIR.mkdir(parents=True, exist_ok=True)
    caminho = ESTADO_DIR / f"{nome}.json"
    tmp = caminho.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2, default=str)
    tmp.replace(caminho)


def novo_id(prefixo: str) -> str:
    return f"{prefixo}{agora():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
