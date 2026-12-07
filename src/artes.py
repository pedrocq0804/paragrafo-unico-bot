"""Gera as imagens do carrossel (PNG 1080x1350) e do story (PNG 1080x1920) a partir do JSON do post."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markupsafe import escape
from playwright.sync_api import sync_playwright

from .util import RAIZ, config, env, log

ROTULOS = {
    "PRAZO": "Prazo",
    "POLEMICA": "Polêmica da semana",
    "SEU_DIREITO": "Seu direito",
    "FUNDAMENTAIS": "Direitos fundamentais",
}


def _grifar(texto: str, destaque: str | None) -> str:
    seguro = str(escape(texto or ""))
    if destaque:
        d = str(escape(destaque))
        if d in seguro:
            return seguro.replace(d, f'<span class="hl">{d}</span>', 1)
    return seguro


def _nome_marca() -> str:
    nome = config()["perfil"]["nome"]
    partes = nome.rsplit(" ", 1)
    if len(partes) == 2:
        return f'{escape(partes[0])} <span class="hl">{escape(partes[1])}</span>'
    return str(escape(nome))


def _abrir_navegador(p):
    try:
        return p.chromium.launch(executable_path=env("CHROME_PATH"))
    except Exception:  # noqa: BLE001  navegador ainda não instalado nesta máquina
        log("Artes: instalando o Chromium (só na primeira vez)…")
        subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=True)
        return p.chromium.launch()


def gerar_story(capa: Path, pasta: Path) -> Path:
    """Story vertical que divulga o post novo, usando a capa do carrossel."""
    cfg = config()["perfil"]
    jenv = Environment(loader=FileSystemLoader(RAIZ / "templates"), autoescape=True)
    html = jenv.get_template("story.html").render(
        capa=capa.resolve().as_uri(), arroba=cfg["arroba"], nome_marca=_nome_marca(),
        fonts=(RAIZ / "assets" / "fonts").as_uri(),
    )
    html_path = pasta / "_story.html"
    html_path.write_text(html, encoding="utf-8")
    destino = pasta / "story.png"
    with sync_playwright() as p:
        navegador = _abrir_navegador(p)
        pagina = navegador.new_page(viewport={"width": 1080, "height": 1920})
        pagina.goto(html_path.as_uri())
        pagina.wait_for_function("document.title === 'pronto'", timeout=15000)
        pagina.screenshot(path=str(destino), clip={"x": 0, "y": 0, "width": 1080, "height": 1920})
        navegador.close()
    html_path.unlink()
    log(f"Artes: story em {destino}")
    return destino


LIMITES = {
    "capa": {"titulo": 60, "subtitulo": 90},
    "lista": {"titulo": 40, "itens": 110},
    "texto": {"titulo": 40, "corpo": 280},
    "final": {"titulo": 40, "itens": 100, "cta": 90},
    "lei": {"citacao": 320, "referencia": 80},
}
TOLERANCIA = 1.25
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def checar_texto(post: dict) -> dict[int, list[str]]:
    """Checagens que não dependem da imagem: limites de caracteres, campos vazios, travessão e emojis."""
    problemas: dict[int, list[str]] = {}
    for i, s in enumerate(post.get("slides", []), start=1):
        lista = problemas.setdefault(i, [])
        for campo, limite in LIMITES.get(s.get("tipo"), {}).items():
            valores = s.get(campo) or []
            for v in (valores if isinstance(valores, list) else [valores]):
                # Só acusa estouro grande: pequenos excessos que cabem na arte são aceitáveis,
                # e o que não couber é pego na checagem da imagem.
                if len(str(v)) > limite * TOLERANCIA:
                    lista.append(f"o campo {campo} tem {len(str(v))} caracteres (limite {limite})")
        if s.get("tipo") in ("capa", "lista", "texto", "final") and not str(s.get("titulo", "")).strip():
            lista.append("o slide está sem título")
        if s.get("tipo") == "lista" and not (2 <= len(s.get("itens") or []) <= 4):
            lista.append(f"a lista tem {len(s.get('itens') or [])} itens (o ideal é de 2 a 4)")
        texto = json.dumps(s, ensure_ascii=False)
        if "—" in texto:
            lista.append("tem travessão")
        if _EMOJI.search(texto):
            lista.append("tem emoji no slide")
    return {k: v for k, v in problemas.items() if v}


def gerar_imagens(post: dict, pasta: Path, problemas: dict | None = None) -> list[Path]:
    """Gera os PNGs. Se receber o dicionário `problemas`, preenche com os defeitos de formatação de cada slide."""
    pasta.mkdir(parents=True, exist_ok=True)
    cfg = config()["perfil"]
    jenv = Environment(loader=FileSystemLoader(RAIZ / "templates"), autoescape=True)
    tpl = jenv.get_template("slide.html")
    fonts = (RAIZ / "assets" / "fonts").as_uri()
    slides = post["slides"]
    arquivos: list[Path] = []
    with sync_playwright() as p:
        navegador = _abrir_navegador(p)
        pagina = navegador.new_page(viewport={"width": 1080, "height": 1350})
        for i, s in enumerate(slides, start=1):
            s = dict(s)
            if s["tipo"] == "capa":
                s["titulo_html"] = _grifar(s.get("titulo", ""), s.get("destaque"))
            if s["tipo"] == "final":
                s["titulo_html"] = _grifar(s.get("titulo", ""), None)
            html = tpl.render(
                slide=s, indice=i, total=len(slides), quadro=post["quadro"],
                rotulo=ROTULOS.get(post["quadro"], "Seu direito"), arroba=cfg["arroba"],
                aviso=cfg["aviso_legal"], nome_marca=_nome_marca(), fonts=fonts,
            )
            html_path = pasta / f"_slide{i}.html"
            html_path.write_text(html, encoding="utf-8")
            pagina.goto(html_path.as_uri())
            pagina.wait_for_function("document.title === 'pronto'", timeout=15000)
            if problemas is not None:
                checagem = pagina.evaluate("window.__checagem || null") or {}
                if checagem.get("problemas"):
                    problemas.setdefault(i, []).extend(checagem["problemas"])
            destino = pasta / f"slide{i:02d}.png"
            pagina.screenshot(path=str(destino), clip={"x": 0, "y": 0, "width": 1080, "height": 1350})
            html_path.unlink()
            arquivos.append(destino)
        navegador.close()
    log(f"Artes: {len(arquivos)} imagens em {pasta}")
    return arquivos
